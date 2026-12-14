"""Extrae datos CFDI 4.0 al JSON del contrato 1.0.0.

No se verifica la firma XML (Sello/Certificado) ni se establece autenticidad.
En un CFDI timbrado, la ausencia de descuento global respalda que no existe y
se emite "0.00"; en un concepto se conserva null y aporta cero a la aritmética.
En PDF, la ausencia es incertidumbre real y la extracción conserva null.
Un traslado Exento sin Importe aporta cero a las comprobaciones y conserva
null en su importe extraído.
"""

import argparse
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import UUID

CFDI_NS = "http://www.sat.gob.mx/cfd/4"
TFD_NS = "http://www.sat.gob.mx/TimbreFiscalDigital"
DECLARATION_PATTERN = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


class ParseError(ValueError):
    """The input is not a supported, parseable CFDI XML document."""


class InconsistentDataError(ValueError):
    """The CFDI contains missing or inconsistent data needed for checks."""


def tag(namespace: str, name: str) -> str:
    return f"{{{namespace}}}{name}"


def child(parent: ET.Element, namespace: str, name: str) -> ET.Element | None:
    return parent.find(tag(namespace, name))


def attribute(element: ET.Element | None, name: str) -> str | None:
    value = element.get(name) if element is not None else None
    return value if value else None


def decimal_value(value: str | None, field: str) -> Decimal | None:
    if value is None:
        return None
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise InconsistentDataError(f"Invalid decimal in {field}") from exc
    if not number.is_finite() or number < 0:
        raise InconsistentDataError(f"Invalid nonnegative decimal in {field}")
    exponent = number.as_tuple().exponent
    if exponent < -6 or number.adjusted() >= 18:
        raise InconsistentDataError(f"Decimal out of contract range in {field}")
    return number


def decimal_string(value: str | None, field: str) -> str | None:
    number = decimal_value(value, field)
    if number is None:
        return None
    if number == 0:
        number = abs(number)
    return format(number, "f")


def party(element: ET.Element | None, *, receiver: bool) -> dict[str, str | None]:
    return {
        "name": attribute(element, "Nombre"),
        "rfc": attribute(element, "Rfc"),
        "tax_regime": attribute(
            element, "RegimenFiscalReceptor" if receiver else "RegimenFiscal"
        ),
        **({"postal_code": attribute(element, "DomicilioFiscalReceptor")} if receiver else {}),
    }


def line_items(concepts: ET.Element | None) -> list[dict[str, str | None]] | None:
    if concepts is None:
        return None
    result = []
    for index, concept in enumerate(concepts.findall(tag(CFDI_NS, "Concepto")), 1):
        prefix = f"Conceptos.Concepto[{index}]"
        result.append({
            "description": attribute(concept, "Descripcion"),
            "quantity": decimal_string(attribute(concept, "Cantidad"), f"{prefix}.Cantidad"),
            "unit_price": decimal_string(
                attribute(concept, "ValorUnitario"), f"{prefix}.ValorUnitario"
            ),
            "amount": decimal_string(attribute(concept, "Importe"), f"{prefix}.Importe"),
            "discount": decimal_string(
                attribute(concept, "Descuento"), f"{prefix}.Descuento"
            ),
            "product_service_code": attribute(concept, "ClaveProdServ"),
            "unit_code": attribute(concept, "ClaveUnidad"),
        })
    return result


def taxes(
    impuestos: ET.Element | None, list_name: str, item_name: str
) -> list[dict[str, str | None]] | None:
    if impuestos is None:
        return None
    container = child(impuestos, CFDI_NS, list_name)
    if container is None:
        return []
    result = []
    for index, item in enumerate(container.findall(tag(CFDI_NS, item_name)), 1):
        prefix = f"Impuestos.{list_name}.{item_name}[{index}]"
        result.append({
            "code": attribute(item, "Impuesto"),
            "amount": decimal_string(attribute(item, "Importe"), f"{prefix}.Importe"),
            "base": decimal_string(attribute(item, "Base"), f"{prefix}.Base"),
            "factor": attribute(item, "TipoFactor"),
            "rate": decimal_string(attribute(item, "TasaOCuota"), f"{prefix}.TasaOCuota"),
        })
    return result


def required_amount(number: str | None, field: str) -> Decimal:
    value = decimal_value(number, field)
    if value is None:
        raise InconsistentDataError(f"Missing amount needed for consistency check: {field}")
    return value


def check_consistency(
    comprobante: ET.Element,
    conceptos: ET.Element | None,
    impuestos: ET.Element | None,
    transfers: list[dict[str, str | None]] | None,
    withholdings: list[dict[str, str | None]] | None,
) -> None:
    subtotal_text = attribute(comprobante, "SubTotal")
    subtotal = decimal_value(subtotal_text, "Comprobante.SubTotal")

    if conceptos is not None and subtotal is not None:
        amounts = [
            decimal_value(attribute(concept, "Importe"), f"Conceptos.Concepto[{index}].Importe")
            for index, concept in enumerate(conceptos.findall(tag(CFDI_NS, "Concepto")), 1)
        ]
        if all(amount is not None for amount in amounts):
            if sum(amounts, Decimal(0)) != subtotal:
                raise InconsistentDataError("Conceptos Importe sum does not equal SubTotal")

    concept_discounts = Decimal(0)
    if conceptos is not None:
        for index, concept in enumerate(conceptos.findall(tag(CFDI_NS, "Concepto")), 1):
            value = decimal_value(
                attribute(concept, "Descuento"), f"Conceptos.Concepto[{index}].Descuento"
            )
            concept_discounts += value if value is not None else Decimal(0)
    document_discount = decimal_value(comprobante.get("Descuento"), "Comprobante.Descuento")
    effective_discount = document_discount if document_discount is not None else Decimal(0)
    if concept_discounts != effective_discount:
        raise InconsistentDataError(
            "Conceptos Descuento sum "
            f"{concept_discounts} does not equal Comprobante Descuento {effective_discount}"
        )

    if impuestos is None:
        tax_nodes = {tag(CFDI_NS, name) for name in ("Impuestos", "Traslados", "Retenciones")}
        if conceptos is not None and any(
            concept.get("ObjetoImp") == "02"
            or any(node.tag in tax_nodes for node in concept.iter())
            for concept in conceptos.findall(tag(CFDI_NS, "Concepto"))
        ):
            raise InconsistentDataError("Conceptos declaran impuestos pero falta Impuestos global")

    def tax_sum(
        entries: list[dict[str, str | None]] | None, field: str
    ) -> Decimal:
        total = Decimal(0)
        for index, entry in enumerate(entries or [], 1):
            amount = decimal_value(entry["amount"], f"{field}[{index}].Importe")
            if amount is None:
                if field == "Traslados" and entry["factor"] == "Exento":
                    continue
                raise InconsistentDataError(f"Missing amount in document-level {field}")
            total += amount
        return total

    transfer_total = tax_sum(transfers, "Traslados")
    withholding_total = tax_sum(withholdings, "Retenciones")
    stated_transfers = decimal_value(
        attribute(impuestos, "TotalImpuestosTrasladados"),
        "Impuestos.TotalImpuestosTrasladados",
    )
    stated_withholdings = decimal_value(
        attribute(impuestos, "TotalImpuestosRetenidos"),
        "Impuestos.TotalImpuestosRetenidos",
    )
    if stated_transfers is not None and transfer_total != stated_transfers:
        raise InconsistentDataError(
            "Traslados Importe sum does not equal TotalImpuestosTrasladados"
        )
    if stated_withholdings is not None and withholding_total != stated_withholdings:
        raise InconsistentDataError(
            "Retenciones Importe sum does not equal TotalImpuestosRetenidos"
        )

    total = decimal_value(attribute(comprobante, "Total"), "Comprobante.Total")
    if impuestos is None:
        subtotal = required_amount(subtotal_text, "Comprobante.SubTotal")
        total = required_amount(attribute(comprobante, "Total"), "Comprobante.Total")
        if subtotal - effective_discount != total:
            raise InconsistentDataError(
                f"SubTotal {subtotal} - Descuento {effective_discount} "
                f"does not equal Total {total}"
            )
    if subtotal is not None and total is not None:
        if subtotal - effective_discount + transfer_total - withholding_total != total:
            raise InconsistentDataError(
                "SubTotal - Descuento + Traslados - Retenciones does not equal Total"
            )


def extract(data: bytes, filename: str) -> dict[str, object]:
    if DECLARATION_PATTERN.search(data.replace(b"\x00", b"")):
        raise ParseError("DOCTYPE and ENTITY declarations are not supported")
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, UnicodeError, LookupError, ValueError, RecursionError) as exc:
        raise ParseError("Malformed XML") from exc
    if root.tag != tag(CFDI_NS, "Comprobante"):
        raise ParseError("Expected CFDI 4.0 Comprobante in the SAT namespace")
    version = attribute(root, "Version")
    if version != "4.0":
        raise ParseError(f"Unsupported CFDI version {version or '(missing)'}; only 4.0 is supported")

    issuer = child(root, CFDI_NS, "Emisor")
    receiver = child(root, CFDI_NS, "Receptor")
    conceptos = child(root, CFDI_NS, "Conceptos")
    impuestos = child(root, CFDI_NS, "Impuestos")
    complement = child(root, CFDI_NS, "Complemento")
    timbre = child(complement, TFD_NS, "TimbreFiscalDigital") if complement is not None else None
    if timbre is None or attribute(timbre, "Version") != "1.1":
        raise InconsistentDataError("Missing TimbreFiscalDigital 1.1 UUID")
    uuid = attribute(timbre, "UUID")
    try:
        if uuid is None:
            raise ValueError
        UUID(uuid)
    except ValueError as exc:
        raise InconsistentDataError("Missing or invalid TimbreFiscalDigital 1.1 UUID") from exc

    fecha = attribute(root, "Fecha")
    issue_date = None
    if fecha is not None:
        date_part = fecha.split("T", 1)[0]
        try:
            issue_date = date.fromisoformat(date_part).isoformat()
        except ValueError as exc:
            raise InconsistentDataError("Invalid Comprobante.Fecha") from exc
    currency = attribute(root, "Moneda")
    if currency is not None and not re.fullmatch(r"[A-Z]{3}", currency):
        raise InconsistentDataError("Invalid Comprobante.Moneda")

    transfer_entries = taxes(impuestos, "Traslados", "Traslado")
    withholding_entries = taxes(impuestos, "Retenciones", "Retencion")
    check_consistency(
        root, conceptos, impuestos, transfer_entries, withholding_entries
    )

    related_groups = root.findall(tag(CFDI_NS, "CfdiRelacionados"))
    related_cfdi = [
        {"relation_type": attribute(group, "TipoRelacion"), "uuid": attribute(item, "UUID")}
        for group in related_groups
        for item in group.findall(tag(CFDI_NS, "CfdiRelacionado"))
    ]
    xml_extension = {}
    if related_groups:
        xml_extension["related_cfdi"] = related_cfdi
    if "TipoCambio" in root.attrib:
        xml_extension["exchange_rate"] = root.attrib["TipoCambio"]

    return {
        "schema_version": "1.0.0",
        "document_type": "invoice",
        **({"extensions": {"parse_cfdi_xml": xml_extension}} if xml_extension else {}),
        "source": {
            "document_id": filename,
            "sha256": hashlib.sha256(data).hexdigest(),
            "extractor": "parse_cfdi_xml 0.1",
        },
        "invoice": {
            "folio": attribute(root, "Folio"),
            "series": attribute(root, "Serie"),
            "issue_date": issue_date,
            "issue_datetime": fecha,
            "issuer": party(issuer, receiver=False),
            "receiver": party(receiver, receiver=True),
            "cfdi": {
                "version": version,
                "uuid": uuid,
                "document_type": attribute(root, "TipoDeComprobante"),
                "payment_method": attribute(root, "MetodoPago"),
                "payment_form": attribute(root, "FormaPago"),
                "usage": attribute(receiver, "UsoCFDI"),
            },
            "currency": currency,
            "exchange_rate": decimal_string(
                attribute(root, "TipoCambio"), "Comprobante.TipoCambio"
            ),
            "amounts": {
                "subtotal": decimal_string(
                    attribute(root, "SubTotal"), "Comprobante.SubTotal"
                ),
                "discount": (
                    "0.00" if root.get("Descuento") is None
                    else decimal_string(root.get("Descuento"), "Comprobante.Descuento")
                ),
                "total": decimal_string(attribute(root, "Total"), "Comprobante.Total"),
            },
            "tax_transfers": transfer_entries,
            "tax_withholdings": withholding_entries,
            "line_items": line_items(conceptos),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xml", type=Path, help="CFDI 4.0 XML file")
    args = parser.parse_args(argv)
    try:
        data = args.xml.read_bytes()
        document = extract(data, args.xml.name)
    except OSError as exc:
        print(f"Error: unable to read XML file ({exc.strerror or 'I/O error'})", file=sys.stderr)
        return 2
    except ParseError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except InconsistentDataError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 3
    print(json.dumps(document, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
