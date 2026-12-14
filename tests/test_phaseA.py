import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
PYTHON = sys.executable
sys.path.insert(0, str(SCRIPTS))
from mapper import map_one

LINES = [
    "FACTURA CFDI 4.0 - DOCUMENTO SINTETICO PARA DEMO SIN VALOR FISCAL",
    "Folio: FAC-2025-1841 Fecha: 2025-11-02",
    "UUID: 100CFECA-3B37-5DEF-AFB9-D6E464956891 Moneda: MXN",
    "RFC Emisor: CNO150420JK1 RFC Receptor: AIM180315KT8",
    "Forma pago: 03 Metodo: PUE Uso CFDI: G03",
    "Tipo de comprobante: I",
    "Subtotal: $13,550.00",
    "Descuento: $0.00",
    "IVA 16%: $2,168.00",
    "Total impuestos trasladados: $2,168.00",
    "Total impuestos retenidos: $0.00",
    "TOTAL MXN: $15,718.00",
    "Esta factura es un ejemplo ficticio para probar la extraccion conservadora.",
]


def create_pdf(path, lines):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    if lines:
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})
        })
        stream = DecodedStreamObject()
        commands = ["BT /F1 10 Tf 14 TL 36 750 Td"]
        for line in lines:
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            commands.append(f"({escaped}) Tj T*")
        stream.set_data(("\n".join(commands) + "\nET").encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    with path.open("wb") as file:
        writer.write(file)


def run(script, *args, cwd=None):
    return subprocess.run(
        [PYTHON, str(SCRIPTS / script), *map(str, args)],
        capture_output=True, text=True, encoding="utf-8", cwd=cwd,
    )


class PhaseATests(unittest.TestCase):
    def test_text_pdf_contract_and_mapper(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / "01_FAC-2025-1841.pdf"
            create_pdf(pdf, LINES)
            result = run("extract_simple.py", pdf)
            self.assertEqual(result.returncode, 0, result.stderr)
            doc = json.loads(result.stdout)
            schema = json.loads((ROOT / "schemas" / "invoice-extraction-1.0.0.schema.json").read_text(encoding="utf-8"))
            Draft202012Validator(schema, format_checker=FormatChecker()).validate(doc)
            self.assertEqual(doc["source"]["document_id"], pdf.name)
            self.assertEqual(doc["evidence"]["/invoice/folio"][0]["page"], 1)
            json_path = Path(directory) / "invoice.json"
            json_path.write_text(result.stdout, encoding="utf-8")
            mapped = run("mapper.py", json_path)
            self.assertEqual(mapped.returncode, 0, mapped.stderr)
            self.assertIn("haber=15718.00", mapped.stderr)

    def test_blank_pdf_exit_two(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / "blank.pdf"
            create_pdf(pdf, [])
            result = run("extract_simple.py", pdf)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("likely scanned/image PDF. Use references/ocr-path.md, do not guess.", result.stderr)

    def test_text_threshold_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / "threshold.pdf"
            for length, expected in ((299, 2), (300, 0)):
                with self.subTest(length=length):
                    create_pdf(pdf, ["X" * length])
                    result = run("extract_simple.py", pdf)
                    self.assertEqual(result.returncode, expected, result.stderr)
                    if expected == 2:
                        self.assertEqual(result.stdout, "")
                    else:
                        self.assertEqual(json.loads(result.stdout)["document_type"], "invoice")

    def test_missing_and_conflicting_facts_stay_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / "incomplete.pdf"
            lines = [line for line in LINES if not line.startswith(("Descuento:", "Total impuestos retenidos:", "Total impuestos trasladados:"))]
            create_pdf(pdf, lines)
            result = run("extract_simple.py", pdf)
            self.assertEqual(result.returncode, 0, result.stderr)
            invoice = json.loads(result.stdout)["invoice"]
            self.assertIsNone(invoice["amounts"]["discount"])
            self.assertIsNone(invoice["tax_withholdings"])
            self.assertIsNone(invoice["tax_transfers"])
            create_pdf(pdf, LINES + ["Retencion ISR: $112.50"])
            result = run("extract_simple.py", pdf)
            self.assertIsNone(json.loads(result.stdout)["invoice"]["tax_withholdings"])

    def test_withheld_invoice_cannot_map(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / "retained.pdf"
            lines = [line.replace("Total impuestos retenidos: $0.00", "Total impuestos retenidos: $1,072.50") for line in LINES]
            create_pdf(pdf, lines)
            extracted = run("extract_simple.py", pdf)
            path = Path(directory) / "invoice.json"
            path.write_text(extracted.stdout, encoding="utf-8")
            mapped = run("mapper.py", path)
            self.assertNotEqual(mapped.returncode, 0)
            self.assertEqual(mapped.stdout, "")
            self.assertIn("withholdings", mapped.stderr)

    def test_xml_example_withholdings_are_mapped(self):
        document = json.loads((ROOT / "examples" / "ex01_estandar.json").read_text(encoding="utf-8"))
        invoice = document["invoice"]
        invoice["amounts"] = {"subtotal": "10000.00", "discount": "1000.00", "total": "9367.50"}
        invoice["tax_transfers"] = [{"code": "002", "amount": "1440.00"}]
        invoice["tax_withholdings"] = [
            {"code": "001", "amount": "112.50"},
            {"code": "002", "amount": "960.00"},
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "withholding.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            mapped = run("mapper.py", path)
            self.assertEqual(mapped.returncode, 0, mapped.stderr)
            rows = list(csv.DictReader(io.StringIO(mapped.stdout)))
            self.assertEqual({row["Cuenta"] for row in rows},
                             {"6000-001", "1190-001", "2140-001", "2145-001", "2010-001"})

    def test_contract_fixture_maps_withholdings(self):
        path = ROOT / "examples" / "contract" / "ex04_retenciones_negative.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        invoice = document["invoice"]
        self.assertEqual(invoice["amounts"]["total"], "9367.50")
        self.assertEqual(
            Decimal(invoice["amounts"]["subtotal"]) - Decimal(invoice["amounts"]["discount"])
            + sum(Decimal(tax["amount"]) for tax in invoice["tax_transfers"])
            - sum(Decimal(tax["amount"]) for tax in invoice["tax_withholdings"]),
            Decimal(invoice["amounts"]["total"]),
        )
        rows, report = map_one(document)
        self.assertEqual(report["debe"], Decimal("10440.00"))
        self.assertEqual(report["haber"], Decimal("10440.00"))
        self.assertEqual({row[4] for row in rows},
                         {"6000-001", "1190-001", "2140-001", "2145-001", "2010-001"})

    def test_clean_contract_fixture_maps_balanced(self):
        path = ROOT / "examples" / "contract" / "ex05_clean.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        rows, report = map_one(document)
        self.assertEqual(report["tipo"], "Diario")
        self.assertEqual(report["debe"], Decimal("10440.00"))
        self.assertEqual(report["haber"], Decimal("10440.00"))
        self.assertEqual(rows[0][6], Decimal("9000.00"))

    def test_conflicting_currency_is_not_mapped(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / "currency.pdf"
            create_pdf(pdf, [line.replace("TOTAL MXN:", "TOTAL USD:") for line in LINES])
            extracted = run("extract_simple.py", pdf)
            self.assertEqual(extracted.returncode, 0, extracted.stderr)
            self.assertIsNone(json.loads(extracted.stdout)["invoice"]["currency"])
            path = Path(directory) / "invoice.json"
            path.write_text(extracted.stdout, encoding="utf-8")
            mapped = run("mapper.py", path)
            self.assertNotEqual(mapped.returncode, 0)
            self.assertEqual(mapped.stdout, "")

    def test_batch_and_duplicate(self):
        with tempfile.TemporaryDirectory() as directory:
            inputs = Path(directory) / "inputs"
            inputs.mkdir()
            for path in (ROOT / "examples").glob("*.json"):
                (inputs / path.name).write_bytes(path.read_bytes())
            (inputs / "z_duplicate.json").write_bytes((inputs / "ex01_estandar.json").read_bytes())
            result = run("batch.py", inputs, cwd=directory)
            self.assertEqual(result.returncode, 1, result.stderr)
            report = json.loads((Path(directory) / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["ok_count"], 3)
            self.assertEqual(len(report["review"]), 1)
            self.assertEqual(len(report["duplicate_uuids"]), 1)
            with (Path(directory) / "polizas.csv").open(encoding="utf-8", newline="") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual({row["NumPoliza"] for row in rows}, {"0001", "0002", "0003"})
            self.assertEqual(sum(row["Folio"] == "FAC-2025-1841" for row in rows), 3)

    def test_batch_examples(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run("batch.py", ROOT / "examples", cwd=directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((Path(directory) / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report, {"ok_count": 3, "review": [], "duplicate_uuids": []})

    def test_chart_cli_and_reject_bad_chart(self):
        with tempfile.TemporaryDirectory() as directory:
            chart = Path(directory) / "accounts.csv"
            chart.write_text("key,account\ngasto,A1\niva,A2\nieps,A3\nprov,A4\n", encoding="utf-8")
            invoice = ROOT / "examples" / "ex01_estandar.json"
            result = run("mapper.py", invoice, "--chart", chart)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual({row["Cuenta"] for row in csv.DictReader(io.StringIO(result.stdout))}, {"A1", "A2", "A4"})
            chart.write_text("key,account\ngasto,A1\n", encoding="utf-8")
            result = run("mapper.py", invoice, "--chart", chart)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")

    def test_repository_chart_matches_default(self):
        invoice = ROOT / "examples" / "contract" / "ex05_clean.json"
        default = run("mapper.py", invoice)
        charted = run("mapper.py", invoice, "--chart", ROOT / "accounts.csv")
        self.assertEqual(default.returncode, 0, default.stderr)
        self.assertEqual(charted.returncode, 0, charted.stderr)
        self.assertEqual(charted.stdout, default.stdout)


if __name__ == "__main__":
    unittest.main()
