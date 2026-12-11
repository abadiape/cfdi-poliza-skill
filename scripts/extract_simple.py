"""Extract a conservative invoice contract from a text-based PDF."""

import argparse
import hashlib
import io
import json
import re
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

UUID_PATTERN = r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}"
RFC_PATTERN = r"[A-ZÑ&]{3,4}[0-9]{6}[A-Z0-9]{3}"
MONEY = r"(?:\$[ \t]*)?((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\.[0-9]{2,6})(?![0-9.,])"


def extract(pages, filename, digest):
    lines = [(page, line) for page, text in enumerate(pages, 1) for line in text.splitlines()]

    def find(pattern, normalize=lambda value: value):
        hits = []
        for page, line in lines:
            for match in re.finditer(pattern, line, re.IGNORECASE):
                hits.append((normalize(match.group(1)), {"page": page, "text": match.group(0)}))
        values = {value for value, _ in hits}
        if len(values) != 1 or None in values:
            return None, []
        return hits[0][0], [evidence for _, evidence in hits]

    def text(pattern):
        return find(pattern)[0]

    def normalize_money(value):
        number = Decimal(value.replace(",", ""))
        return format(number, "f") if number.adjusted() < 18 else None

    def money(label):
        return find(r"(?:" + label + r")[ \t]*:[ \t]*" + MONEY, normalize_money)[0]

    folio, folio_evidence = find(r"\bFolio[ \t]*:[ \t]*([A-Z0-9][A-Z0-9-]*)")
    uuid, uuid_evidence = find(r"\bUUID[ \t]*:[ \t]*(" + UUID_PATTERN + r")\b", str.upper)
    total, total_evidence = find(
        r"(?<![A-Z])TOTAL(?:[ \t]+(?:MXN|USD))?[ \t]*:[ \t]*" + MONEY,
        normalize_money,
    )
    issue_date = text(r"\bFecha[ \t]*:[ \t]*(\d{4}-\d{2}-\d{2})\b")
    if issue_date:
        try:
            date.fromisoformat(issue_date)
        except ValueError:
            issue_date = None

    issuer_rfc = find(r"\bRFC[ \t]+(?:del[ \t]+)?Emisor[ \t]*:[ \t]*(" + RFC_PATTERN + r")\b", str.upper)[0]
    receiver_rfc = find(r"\bRFC[ \t]+(?:del[ \t]+)?Receptor[ \t]*:[ \t]*(" + RFC_PATTERN + r")\b", str.upper)[0]
    payment_form = text(r"\bForma(?:[ \t]+de)?[ \t]+pago[ \t]*:[ \t]*([0-9]{2})\b")
    payment_method = find(r"\bM[eé]todo(?:[ \t]+de)?(?:[ \t]+pago)?[ \t]*:[ \t]*(PUE|PPD)\b", str.upper)[0]
    usage = find(r"\bUso(?:[ \t]+CFDI)?[ \t]*:[ \t]*([A-Z][0-9]{2})\b", str.upper)[0]
    currency = find(r"(?:\bMoneda[ \t]*:[ \t]*|\bTOTAL[ \t]+)([A-Z]{3})\b", str.upper)[0]
    kind = find(r"\bTipo(?:[ \t]+de)?[ \t]+comprobante[ \t]*:[ \t]*([A-Z])\b", str.upper)[0]
    version = text(r"\bCFDI[ \t]+([0-9]+\.[0-9]+)\b")
    subtotal = money(r"\bSubtotal")
    discount = money(r"\bDescuento")
    iva = money(r"\bIVA(?:[ \t]+[0-9.]+%)?")
    ieps = money(r"\bIEPS(?:[ \t]+[0-9.]+%)?")
    transferred = money(r"\bTotal[ \t]+(?:de[ \t]+)?impuestos[ \t]+trasladados")
    retained = money(r"\bTotal[ \t]+(?:de[ \t]+)?(?:impuestos[ \t]+)?retenidos|\bRetenciones")

    # REVIEW: Only a stated transfer total can establish that recognized tax lines are complete.
    transfers = None
    if transferred is not None and (iva is not None or ieps is not None or Decimal(transferred) == 0):
        recognized = [("002", iva), ("003", ieps)]
        if sum((Decimal(amount) for _, amount in recognized if amount is not None), Decimal(0)) == Decimal(transferred):
            transfers = [{"code": code, "amount": amount} for code, amount in recognized if amount is not None]

    # REVIEW: An omitted retention summary is unknown, not evidence of zero.
    withholdings = None
    retention_details = any(
        re.search(r"\b(?:ISR|IVA|IEPS)\b", line, re.IGNORECASE)
        and re.search(r"\bretenci[oó]n(?:es)?\b|\bretenid[oa]s?\b", line, re.IGNORECASE)
        for _, line in lines
    )
    if retained is not None and not (Decimal(retained) == 0 and retention_details):
        withholdings = [] if Decimal(retained) == 0 else [{"code": None, "amount": retained}]
    evidence = {}
    for pointer, items in (
        ("/invoice/folio", folio_evidence),
        ("/invoice/cfdi/uuid", uuid_evidence),
        ("/invoice/amounts/total", total_evidence),
    ):
        if items:
            evidence[pointer] = items
    return {
        "schema_version": "1.0.0",
        "document_type": "invoice",
        "source": {"document_id": filename, "sha256": digest, "extractor": "extract_simple 1.0.0 (pypdf)"},
        "invoice": {
            "folio": folio,
            "issue_date": issue_date,
            "issuer": {"name": None, "rfc": issuer_rfc},
            "receiver": {"name": None, "rfc": receiver_rfc},
            "cfdi": {
                "version": version, "uuid": uuid, "document_type": kind,
                "payment_method": payment_method, "payment_form": payment_form, "usage": usage,
            },
            "currency": currency,
            "amounts": {"subtotal": subtotal, "discount": discount, "total": total},
            "tax_transfers": transfers,
            "tax_withholdings": withholdings,
            "line_items": None,
        },
        "evidence": evidence,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    args = parser.parse_args(argv)
    try:
        data = args.pdf.read_bytes()
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("Encrypted PDFs are not supported")
        pages = [page.extract_text() or "" for page in reader.pages]
        if len("".join(pages).strip()) < 300:
            print("likely scanned/image PDF. Use references/ocr-path.md, do not guess.", file=sys.stderr)
            return 2
        document = extract(pages, args.pdf.name, hashlib.sha256(data).hexdigest())
    except (OSError, ValueError, PdfReadError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(document, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
