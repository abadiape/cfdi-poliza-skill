import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parent.parent
XML_DIR = ROOT / "examples" / "xml"
PARSER = ROOT / "scripts" / "parse_cfdi_xml.py"
MAPPER = ROOT / "scripts" / "mapper.py"
SCHEMA = json.loads(
    (ROOT / "schemas" / "invoice-extraction-1.0.0.schema.json").read_text(
        encoding="utf-8"
    )
)


def run_parser(path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(PARSER), str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def run_mapper(document: dict[str, object]) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "invoice.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(MAPPER), str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )


def run_parser_bytes(data: bytes) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "temporary.xml"
        path.write_bytes(data)
        return run_parser(path)


def replace_last(data: bytes, old: bytes, new: bytes) -> bytes:
    index = data.rfind(old)
    if index < 0:
        raise AssertionError("Expected attribute was not found in synthetic fixture")
    return data[:index] + new + data[index + len(old):]


class XmlParserTests(unittest.TestCase):
    def test_valid_fixtures_validate_and_round_trip_to_mapper(self):
        mapped = {"02": True, "10": True}
        for number in range(1, 14):
            name = next(XML_DIR.glob(f"{number:02d}_*.xml")).name
            path = XML_DIR / name
            with self.subTest(fixture=name):
                result = run_parser(path)
                self.assertEqual(result.returncode, 0, result.stderr)
                document = json.loads(result.stdout)
                Draft202012Validator(
                    SCHEMA, format_checker=FormatChecker()
                ).validate(document)
                source_bytes = path.read_bytes()
                self.assertEqual(document["source"]["document_id"], name)
                self.assertEqual(
                    document["source"]["sha256"],
                    hashlib.sha256(source_bytes).hexdigest(),
                )
                if number in (11, 12, 13):
                    self.assertEqual(
                        document["invoice"]["cfdi"]["document_type"],
                        {11: "T", 12: "P", 13: "N"}[number],
                    )

                mapped_result = run_mapper(document)
                if mapped.get(f"{number:02d}", False):
                    self.assertEqual(mapped_result.returncode, 0, mapped_result.stderr)
                    self.assertNotEqual(mapped_result.stdout, "")
                else:
                    self.assertNotEqual(mapped_result.returncode, 0)
                    self.assertEqual(mapped_result.stdout, "")
                    if number == 4:
                        self.assertTrue(document["invoice"]["tax_withholdings"])

    def test_required_fixture_error_codes(self):
        expected = {
            90: (3, "does not equal Total"),
            91: (2, "only 4.0"),
            92: (3, "Missing TimbreFiscalDigital"),
            93: (2, "DOCTYPE and ENTITY"),
        }
        for number, (status, message) in expected.items():
            path = next(XML_DIR.glob(f"{number:02d}_*.xml"))
            with self.subTest(fixture=path.name):
                result = run_parser(path)
                self.assertEqual(result.returncode, status)
                self.assertEqual(result.stdout, "")
                self.assertIn(message, result.stderr)

    def test_subtotal_and_document_tax_summary_mismatches(self):
        cases = (
            (
                "concept amounts",
                next(XML_DIR.glob("01_*.xml")).read_bytes().replace(
                    b'Importe="10000.00"', b'Importe="9999.99"', 1
                ),
                "Conceptos Importe sum",
            ),
            (
                "transfer summary",
                replace_last(
                    next(XML_DIR.glob("01_*.xml")).read_bytes(),
                    b'Importe="1600.00"',
                    b'Importe="1599.99"',
                ),
                "Traslados Importe sum",
            ),
            (
                "withholding summary",
                replace_last(
                    next(XML_DIR.glob("04_*.xml")).read_bytes(),
                    b'Importe="1000.00"',
                    b'Importe="999.99"',
                ),
                "Retenciones Importe sum",
            ),
        )
        for label, data, message in cases:
            with self.subTest(case=label):
                result = run_parser_bytes(data)
                self.assertEqual(result.returncode, 3)
                self.assertEqual(result.stdout, "")
                self.assertIn(message, result.stderr)

    def test_absent_discount_is_null_but_arithmetic_uses_zero(self):
        path = next(XML_DIR.glob("01_*.xml"))
        result = run_parser(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        self.assertIsNone(document["invoice"]["amounts"]["discount"])
        self.assertIsNone(document["invoice"]["line_items"][0]["discount"])

        incorrect = run_parser(next(XML_DIR.glob("90_*.xml")))
        self.assertEqual(incorrect.returncode, 3)
        self.assertEqual(incorrect.stdout, "")

    def test_document_and_concept_discount_consistency(self):
        source = next(XML_DIR.glob("02_*.xml")).read_bytes()
        cases = {
            "fixture 10 mixed concept discounts": (
                next(XML_DIR.glob("10_*.xml")).read_bytes(),
                0,
            ),
            "no discounts": (next(XML_DIR.glob("01_*.xml")).read_bytes(), 0),
            "global discount without concept discounts": (
                source.replace(b' Descuento="1000.00"', b"", 1),
                3,
            ),
            "concept discounts without global discount": (
                source.replace(
                    b' Importe="10000.00" Descuento="1000.00"',
                    b' Importe="10000.00"',
                    1,
                ),
                3,
            ),
            "discount sums differ": (
                source.replace(
                    b' Importe="10000.00" Descuento="1000.00"',
                    b' Importe="10000.00" Descuento="900.00"',
                    1,
                ),
                3,
            ),
        }
        for label, (data, expected_status) in cases.items():
            with self.subTest(case=label):
                result = run_parser_bytes(data)
                self.assertEqual(result.returncode, expected_status)
                if expected_status:
                    self.assertEqual(result.stdout, "")
                    self.assertIn("Conceptos Descuento sum", result.stderr)

    def test_doctype_and_entity_declarations_are_rejected(self):
        fixture = next(XML_DIR.glob("93_*.xml")).read_bytes()
        for declaration in (
            fixture,
            fixture.replace(b"<!DOCTYPE x [", b"<!ENTITY x ", 1),
            fixture.decode("utf-8").replace(
                'encoding="UTF-8"', 'encoding="UTF-16"'
            ).encode("utf-16"),
        ):
            with self.subTest(declaration=declaration[:30]):
                result = run_parser_bytes(declaration)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("DOCTYPE and ENTITY", result.stderr)

    def test_datetime_amounts_and_tax_arrays_are_faithfully_mapped(self):
        result = run_parser(next(XML_DIR.glob("04_*.xml")))
        document = json.loads(result.stdout)
        invoice = document["invoice"]
        self.assertEqual(invoice["issue_date"], "2026-03-10")
        self.assertEqual(invoice["issue_datetime"], "2026-03-10T09:30:00")
        self.assertEqual(invoice["amounts"]["total"], "9533.33")
        self.assertEqual(
            [tax["code"] for tax in invoice["tax_withholdings"]], ["002", "001"]
        )
        self.assertEqual(invoice["tax_transfers"][0]["rate"], "0.160000")

        exempt = json.loads(run_parser(next(XML_DIR.glob("09_*.xml"))).stdout)
        exempt_tax = exempt["invoice"]["tax_transfers"][0]
        self.assertEqual(exempt_tax["factor"], "Exento")
        self.assertIsNone(exempt_tax["amount"])

        no_document_taxes = json.loads(
            run_parser(next(XML_DIR.glob("11_*.xml"))).stdout
        )["invoice"]
        self.assertIsNone(no_document_taxes["tax_transfers"])
        self.assertIsNone(no_document_taxes["tax_withholdings"])


if __name__ == "__main__":
    unittest.main()
