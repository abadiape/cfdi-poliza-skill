"""Map a supported normalized invoice to illustrative journal rows."""

import argparse
import csv
import json
import re
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / "invoice-extraction-1.0.0.schema.json"
DEFAULTS = {"gasto": "6000-001", "iva": "1190-001", "ieps": "1185-001", "prov": "2010-001"}
HEADER = ["TipoPoliza", "NumPoliza", "Fecha", "ConceptoGeneral", "Cuenta",
          "ConceptoMov", "Debe", "Haber", "UUID", "Folio", "RFC", "Nota"]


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
            if None in row or not row["key"] or not row["account"]:
                raise MappingError("Chart rows must contain a key and account")
            key, account = row["key"].strip(), row["account"].strip()
            if key not in DEFAULTS or not account or key in chart:
                raise MappingError(f"Invalid or duplicate chart key/account: {key}")
            chart[key] = account
    if set(chart) != set(DEFAULTS):
        raise MappingError("Chart must define gasto, iva, ieps and prov exactly once")
    return chart


def map_one(document, num="0001", chart=None):
    validate_contract(document)
    if chart is None:
        chart = DEFAULTS
    elif set(chart) != set(DEFAULTS) or any(
        not isinstance(value, str) or not value.strip() for value in chart.values()
    ):
        raise MappingError("Chart must define nonempty gasto, iva, ieps and prov accounts")
    invoice = document["invoice"]
    cfdi = invoice["cfdi"]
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
    if cfdi["document_type"] != "I":
        raise MappingError("Only CFDI ingreso (I) invoices are supported")
    if cfdi["payment_method"] not in ("PUE", "PPD"):
        raise MappingError("Only PUE and PPD payment methods are supported")
    if invoice["currency"] != "MXN":
        raise MappingError("Only MXN invoices are supported; currency conversion is not implemented")
    if invoice["tax_withholdings"]:
        raise MappingError("Tax withholdings are not supported")

    def money(value, name):
        if value is None:
            raise MappingError(f"{name} is unknown")
        amount = Decimal(value)
        if amount != amount.quantize(Decimal("0.01")):
            raise MappingError(f"{name} must be representable in MXN cents")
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
    expense = subtotal - discount
    calculated = expense + sum(taxes.values())
    if calculated != total:
        raise MappingError(f"Total mismatch: calculated {calculated} vs {total}")

    folio = invoice["folio"]
    rfc = issuer["rfc"]
    uuid = cfdi["uuid"] or ""
    method = cfdi["payment_method"]
    tipo = "Diario" if method == "PUE" else "Diario-Provision-PPD"
    cg = f"FAC {folio} {(issuer['name'] or '')[:40]} {cfdi['payment_form'] or ''}".strip()
    common = [tipo, num, invoice["issue_date"], cg]
    trace = [uuid, folio, rfc]

    def row(account, description, debit, credit, note=""):
        return common + [account, description, debit, credit] + trace + [note]

    rows = [row(chart["gasto"], f"Compra {folio}", expense, "")]
    for code, account, label in (("002", "iva", "IVA"), ("003", "ieps", "IEPS")):
        if taxes[code] > 0:
            rows.append(row(chart[account], f"{label} {folio}", taxes[code], ""))
    note = ("PUE: verificar pago y cuenta" if method == "PUE"
            else "PPD provision, pendiente complemento")
    rows.append(row(chart["prov"], f"Proveedor {rfc}", "", total, note))
    return rows, {"ok": True, "debe": calculated, "haber": total, "tipo": tipo}


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("invoice", help="Invoice contract JSON file")
    parser.add_argument("--chart", help="CSV file with key,account columns")
    args = parser.parse_args(argv[1:])
    try:
        chart = load_chart(args.chart) if args.chart else None
        with open(args.invoice, encoding="utf-8") as file:
            document = json.load(file)
        rows, report = map_one(document, chart=chart)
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
    sys.exit(main(sys.argv))
