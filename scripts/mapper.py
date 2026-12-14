"""Map a supported normalized invoice to illustrative journal rows."""

import argparse
import csv
import json
import re
import sys
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from pathlib import Path
from uuid import UUID

from jsonschema import Draft202012Validator, FormatChecker

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / "invoice-extraction-1.0.0.schema.json"
DEFAULTS = {"gasto": "6000-001", "iva": "1190-001", "ieps": "1185-001", "prov": "2010-001"}
DEFAULTS_OPTIONAL = {"ret_isr": "2140-001", "ret_iva": "2145-001"}
HEADER = ["TipoPoliza", "NumPoliza", "Fecha", "ConceptoGeneral", "Cuenta",
          "ConceptoMov", "Debe", "Haber", "UUID", "Folio", "RFC", "Nota",
          "Moneda", "TipoCambio", "ImporteOriginal"]


class MappingError(ValueError):
    """The extraction is invalid or cannot be mapped safely."""


def validate_contract(document):
    with SCHEMA_PATH.open(encoding="utf-8") as file:
        schema = json.load(file)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(document), key=lambda error: list(map(str, error.absolute_path)))
    if errors:
        details = "; ".join(
            f"{'/'.join(map(str, error.absolute_path)) or '$'}: {error.message}"
            for error in errors
        )
        raise MappingError(f"Invalid extraction contract: {details}")


def load_chart(path):
    with open(path, encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != ["key", "account"]:
            raise MappingError("Chart must have exactly the headers key,account")
        chart = {}
        for row in reader:
            line = f"línea {reader.line_num}"
            key = (row["key"] or "").strip()
            if not key:
                raise MappingError(f"{line}: clave vacía")
            if None in row:
                raise MappingError(f"{line}: columnas adicionales para la clave {key}")
            if key not in DEFAULTS and key not in DEFAULTS_OPTIONAL:
                raise MappingError(f"{line}: clave desconocida: {key}")
            if key in chart:
                raise MappingError(f"{line}: clave duplicada: {key}")
            account = (row["account"] or "").strip()
            if not account:
                raise MappingError(f"{line}: cuenta vacía para la clave {key}")
            chart[key] = account
    return complete_chart(chart)


def complete_chart(chart):
    keys = set(chart)
    for key, value in chart.items():
        if key not in DEFAULTS and key not in DEFAULTS_OPTIONAL:
            raise MappingError(f"clave desconocida: {key}")
        if not isinstance(value, str) or not value.strip():
            raise MappingError(f"cuenta vacía o inválida para la clave {key}")
    missing = [key for key in DEFAULTS if key not in keys]
    if missing:
        raise MappingError("Falta la cuenta obligatoria: " + ", ".join(missing))
    missing_optional = set(DEFAULTS_OPTIONAL) - keys
    if len(missing_optional) == 1:
        key = missing_optional.pop()
        raise MappingError(
            f"Falta la cuenta opcional {key} "
            "(deben proporcionarse ret_isr y ret_iva juntas)"
        )
    return {**DEFAULTS_OPTIONAL, **chart}


def related_uuids(document):
    namespace = document.get("extensions", {}).get("parse_cfdi_xml", {})
    if "related_cfdi" not in namespace:
        return []
    related = namespace["related_cfdi"]
    if not isinstance(related, list):
        raise MappingError("Invalid extensions.parse_cfdi_xml.related_cfdi")
    result = []
    for item in related:
        if not isinstance(item, dict) or not isinstance(item.get("uuid"), str):
            raise MappingError("Invalid UUID in extensions.parse_cfdi_xml.related_cfdi")
        try:
            UUID(item["uuid"])
        except ValueError as exc:
            raise MappingError("Invalid UUID in extensions.parse_cfdi_xml.related_cfdi") from exc
        result.append(item["uuid"])
    return result


def parse_fx_rate(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,6})?", value):
        raise MappingError("TipoCambio inválido: debe ser numérico con hasta 6 decimales")
    rate = Decimal(value)
    if rate <= 0:
        raise MappingError("TipoCambio debe ser mayor que cero")
    return rate


def exchange_rate(document, manual_rate):
    invoice = document["invoice"]
    currency = invoice["currency"]
    if currency not in ("MXN", "USD"):
        raise MappingError(f"Moneda no soportada: {currency}. Solo se soportan MXN y USD")
    invoice_rate = invoice.get("exchange_rate")
    xml_namespace = document.get("extensions", {}).get("parse_cfdi_xml", {})
    xml_rate = xml_namespace.get("exchange_rate")
    if invoice_rate is not None and xml_rate is not None:
        try:
            if not isinstance(xml_rate, str):
                raise InvalidOperation
            matches = Decimal(invoice_rate) == Decimal(xml_rate)
        except InvalidOperation as exc:
            raise MappingError("TipoCambio inválido en extensions.parse_cfdi_xml") from exc
        if not matches:
            raise MappingError("Tipos de cambio contradictorios entre invoice y extensions")
    cfdi_rate = xml_rate if xml_rate is not None else invoice_rate
    if currency == "MXN":
        if manual_rate is not None:
            raise MappingError("--fx-rate no aplica a facturas en MXN")
        if cfdi_rate is not None and parse_fx_rate(cfdi_rate) != 1:
            raise MappingError("TipoCambio distinto de 1 es incoherente para MXN")
        return None, None, None
    if manual_rate is not None:
        rate = parse_fx_rate(manual_rate)
        source = "manual"
    else:
        if cfdi_rate is None:
            raise MappingError("USD requiere TipoCambio (CFDI 4.0) o --fx-rate")
        rate = parse_fx_rate(cfdi_rate)
        if rate == 1:
            raise MappingError("TipoCambio 1 es sospechoso para USD; use --fx-rate si es correcto")
        source = "cfdi"
    rate_text = format(rate, "f")
    if "." in rate_text:
        rate_text = rate_text.rstrip("0").rstrip(".")
    integer, _, fraction = rate_text.partition(".")
    rate_text = integer + "." + fraction.ljust(4, "0")
    return rate, rate_text, source


def map_one(document, num="0001", chart=None, fx_rate=None):
    validate_contract(document)
    chart = complete_chart(DEFAULTS if chart is None else chart)
    invoice = document["invoice"]
    cfdi = invoice["cfdi"]
    document_type = cfdi["document_type"]
    if document_type not in ("I", "E"):
        reasons = {"T": "traslado", "P": "pago/REP", "N": "nómina"}
        reason = f" ({reasons[document_type]})" if document_type in reasons else ""
        raise MappingError(
            f"Tipo de comprobante no soportado: {document_type}{reason}. "
            "Solo se soportan I (ingreso) y E (egreso)"
        )
    issuer = invoice["issuer"]
    amounts = invoice["amounts"]
    missing = []
    for name, value in (
        ("folio", invoice["folio"]),
        ("issue_date", invoice["issue_date"]),
        ("issuer.rfc", issuer["rfc"]),
        ("cfdi.document_type", cfdi["document_type"]),
        ("cfdi.payment_method", cfdi["payment_method"]),
        ("currency", invoice["currency"]),
        ("subtotal", amounts["subtotal"]),
        ("discount", amounts["discount"]),
        ("total", amounts["total"]),
        ("tax_transfers", invoice["tax_transfers"]),
        ("tax_withholdings", invoice["tax_withholdings"]),
    ):
        if value is None or value == "":
            missing.append(name)
    if missing:
        raise MappingError("Missing or unknown accounting fields: " + ", ".join(missing))

    try:
        date.fromisoformat(invoice["issue_date"])
    except ValueError as exc:
        raise MappingError("issue_date must be a valid YYYY-MM-DD date") from exc
    if not re.fullmatch(r"[A-ZÑ&]{3,4}[0-9]{6}[A-Z0-9]{3}", issuer["rfc"]):
        raise MappingError("issuer.rfc has an invalid RFC structure")
    if cfdi["payment_method"] not in ("PUE", "PPD"):
        raise MappingError("Only PUE and PPD payment methods are supported")
    rate, rate_text, rate_source = exchange_rate(document, fx_rate)

    def money(value, name):
        if value is None:
            raise MappingError(f"{name} is unknown")
        amount = Decimal(value)
        if amount != amount.quantize(Decimal("0.01")):
            raise MappingError(f"{name} must be representable in {invoice['currency']} cents")
        return amount

    subtotal = money(amounts["subtotal"], "subtotal")
    discount = money(amounts["discount"], "discount")
    total = money(amounts["total"], "total")
    if total <= 0 or discount > subtotal:
        raise MappingError("Total must be positive and discount cannot exceed subtotal")
    taxes = {"002": Decimal("0"), "003": Decimal("0")}
    for tax in invoice["tax_transfers"]:
        if tax["code"] not in taxes:
            raise MappingError(f"Unsupported transferred tax code: {tax['code']}")
        taxes[tax["code"]] += money(tax["amount"], f"tax {tax['code']} amount")
    withholdings = {"001": Decimal("0"), "002": Decimal("0")}
    for tax in invoice["tax_withholdings"]:
        if tax["code"] not in withholdings:
            raise MappingError(f"Unsupported tax withholdings code: {tax['code']}")
        withholdings[tax["code"]] += money(tax["amount"], f"withholding {tax['code']} amount")
    expense = subtotal - discount
    gross = expense + sum(taxes.values())
    calculated = gross - sum(withholdings.values())
    if calculated != total:
        raise MappingError(f"Total mismatch: calculated {calculated} vs {total}")

    original_expense = expense
    original_taxes = taxes.copy()
    original_withholdings = withholdings.copy()
    original_total = total
    difference = Decimal("0")
    if rate is not None:
        with localcontext() as context:
            context.prec = max(80, len(rate.as_tuple().digits) + 60)

            def convert(value):
                return (value * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

            expense = convert(expense)
            taxes = {code: convert(value) for code, value in taxes.items()}
            withholdings = {code: convert(value) for code, value in withholdings.items()}
            gross = expense + sum(taxes.values())
            total = gross - sum(withholdings.values())
            difference = total - convert(original_total)
            components = [original_expense, *original_taxes.values(), *original_withholdings.values()]
            count = sum(value != 0 for value in components)
            if abs(difference) > Decimal("0.02") * count:
                raise MappingError("Diferencia de redondeo excesiva")

    folio = invoice["folio"]
    rfc = issuer["rfc"]
    uuid = cfdi["uuid"] or ""
    method = cfdi["payment_method"]
    tipo = ("Diario-Egreso" if document_type == "E" else
            "Diario" if method == "PUE" else "Diario-Provision-PPD")
    prefix = "EGR" if document_type == "E" else "FAC"
    cg = f"{prefix} {folio} {(issuer['name'] or '')[:40]} {cfdi['payment_form'] or ''}".strip()
    common = [tipo, num, invoice["issue_date"], cg]
    trace = [uuid, folio, rfc]

    def row(account, description, debit, credit, note="", original=None):
        extra = (["USD", rate_text, format(original.quantize(Decimal("0.01")), ".2f")]
                 if rate is not None else ["", "", ""])
        return common + [account, description, debit, credit] + trace + [note] + extra

    retention_note = "; Retenciones: verificar entero al SAT" if any(original_withholdings.values()) else ""
    fx_note = ""
    if rate is not None:
        if difference:
            fx_note += f"; Redondeo vs total×TC: {difference:+.2f}"
        fx_note += f"; USD @ {rate_text} ({rate_source})"
    is_egreso = document_type == "E"
    if is_egreso:
        note = "Egreso: revisar aplicación contra CFDI relacionado"
        related = related_uuids(document)
        if related:
            note += ": " + ";".join(related)
        note += retention_note + fx_note
        rows = [row(chart["prov"], f"Proveedor {rfc}", total, "", note, original_total)]
    else:
        rows = [row(chart["gasto"], f"Compra {folio}", expense, "", original=original_expense)]

    if is_egreso:
        for code, account, label in (("002", "ret_iva", "IVA"), ("001", "ret_isr", "ISR")):
            if original_withholdings[code] > 0:
                rows.append(row(chart[account], f"{label} retenido {folio}", withholdings[code], "",
                                original=original_withholdings[code]))
        rows.append(row(chart["gasto"], f"Devolución/descuento {folio}", "", expense,
                        original=original_expense))

    for code, account, label in (("002", "iva", "IVA"), ("003", "ieps", "IEPS")):
        if original_taxes[code] > 0:
            rows.append(row(chart[account], f"{label} {folio}",
                            "" if is_egreso else taxes[code], taxes[code] if is_egreso else "",
                            original=original_taxes[code]))
    if not is_egreso:
        for code, account, label in (("002", "ret_iva", "IVA"), ("001", "ret_isr", "ISR")):
            if original_withholdings[code] > 0:
                rows.append(row(chart[account], f"{label} retenido {folio}", "", withholdings[code],
                                original=original_withholdings[code]))
        note = ("PUE: verificar pago y cuenta" if method == "PUE"
                else "PPD provision, pendiente complemento")
        note += retention_note + fx_note
        rows.append(row(chart["prov"], f"Proveedor {rfc}", "", total, note, original_total))
    report = {"ok": True, "debe": gross, "haber": gross, "tipo": tipo}
    if rate is not None:
        report.update(exchange_rate=rate_text, exchange_rate_source=rate_source)
    return rows, report


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("invoice", help="Invoice contract JSON file")
    parser.add_argument("--chart", help="CSV file with key,account columns")
    parser.add_argument("--fx-rate", help="Manual USD to MXN exchange rate")
    args = parser.parse_args(argv[1:])
    try:
        chart = load_chart(args.chart) if args.chart else None
        with open(args.invoice, encoding="utf-8") as file:
            document = json.load(file)
        rows, report = map_one(document, chart=chart, fx_rate=args.fx_rate)
    except (OSError, UnicodeError, csv.Error, json.JSONDecodeError, MappingError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(HEADER)
    writer.writerows(rows)
    print(f"# Balance debe={report['debe']} haber={report['haber']} ok=True; "
          "review accounts and payment status", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv))
