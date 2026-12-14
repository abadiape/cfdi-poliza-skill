import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from test_xml_parser import ROOT, SCHEMA, XML_DIR, run_mapper, run_parser, run_parser_bytes


class UsdTests(unittest.TestCase):
    def fixture(self, number):
        result = run_parser(next(XML_DIR.glob(f"{number:02d}_*.xml")))
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        Draft202012Validator(SCHEMA, format_checker=FormatChecker()).validate(document)
        return document

    def mapped_rows(self, document, *args):
        result = run_mapper(document, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = list(csv.DictReader(io.StringIO(result.stdout)))
        debit = sum((Decimal(row["Debe"]) for row in rows if row["Debe"]), Decimal(0))
        credit = sum((Decimal(row["Haber"]) for row in rows if row["Haber"]), Decimal(0))
        self.assertEqual(debit, credit)
        return rows

    def test_usd_basic_columns_and_components(self):
        document = self.fixture(14)
        self.assertEqual(document["invoice"]["exchange_rate"], "17.2500")
        self.assertEqual(document["extensions"]["parse_cfdi_xml"]["exchange_rate"], "17.2500")
        rows = self.mapped_rows(document)
        self.assertEqual(
            [(row["Cuenta"], row["Debe"], row["Haber"], row["ImporteOriginal"]) for row in rows],
            [("6000-001", "17250.00", "", "1000.00"),
             ("1190-001", "2760.00", "", "160.00"),
             ("2010-001", "", "20010.00", "1160.00")],
        )
        self.assertTrue(all(row["Moneda"] == "USD" and row["TipoCambio"] == "17.2500"
                            for row in rows))
        self.assertIn("USD @ 17.2500 (cfdi)", rows[-1]["Nota"])

    def test_rounding_difference_uses_individual_components(self):
        rows = self.mapped_rows(self.fixture(15))
        rate = Decimal("17.3333")
        cent = Decimal("0.01")
        convert = lambda value: (Decimal(value) * rate).quantize(cent, rounding=ROUND_HALF_UP)
        expense = convert("0.04")
        iva = convert("0.01")
        direct = convert("0.05")
        self.assertEqual((expense, iva, direct), (Decimal("0.69"), Decimal("0.17"), Decimal("0.87")))
        self.assertEqual(expense + iva - direct, Decimal("-0.01"))
        self.assertEqual(rows[-1]["Haber"], "0.86")
        self.assertIn("Redondeo vs total×TC: -0.01", rows[-1]["Nota"])

    def test_missing_manual_override_and_rate_sources(self):
        document = self.fixture(16)
        self.assertNotIn("extensions", document)
        rejected = run_mapper(document)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("USD requiere TipoCambio (CFDI 4.0) o --fx-rate", rejected.stderr)
        self.assertEqual(rejected.stdout, "")
        rows = self.mapped_rows(document, "--fx-rate", "17.25")
        self.assertEqual(rows[-1]["Haber"], "20010.00")
        self.assertIn("USD @ 17.2500 (manual)", rows[-1]["Nota"])

        rows = self.mapped_rows(self.fixture(14), "--fx-rate", "18.5")
        self.assertEqual(rows[-1]["Haber"], "21460.00")
        self.assertIn("USD @ 18.5000 (manual)", rows[-1]["Nota"])
        rows = self.mapped_rows(self.fixture(14), "--fx-rate", "1")
        self.assertEqual(rows[-1]["Haber"], "1160.00")
        self.assertIn("USD @ 1.0000 (manual)", rows[-1]["Nota"])
        rows = self.mapped_rows(self.fixture(14), "--fx-rate", "17.123456")
        self.assertTrue(all(row["TipoCambio"] == "17.123456" for row in rows))

    def test_invalid_rates_and_mxn_policy(self):
        for value in ("0", "-1", "1", "17.1234567", "abc"):
            document = self.fixture(16)
            document["invoice"]["exchange_rate"] = value
            result = run_mapper(document)
            with self.subTest(cfdi_rate=value):
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertTrue("exchange_rate" in result.stderr or "TipoCambio" in result.stderr)

        for value in ("0", "-1", "17.1234567", "abc"):
            result = run_mapper(self.fixture(16), "--fx-rate", value)
            with self.subTest(manual_rate=value):
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("TipoCambio", result.stderr)
                self.assertEqual(result.stdout, "")

        for value, expected in (("1", 0), ("18", 1)):
            document = self.fixture(1)
            document["invoice"]["exchange_rate"] = value
            result = run_mapper(document)
            self.assertEqual(result.returncode, expected, result.stderr)
            if expected:
                self.assertIn("incoherente para MXN", result.stderr)
        result = run_mapper(self.fixture(1), "--fx-rate", "17.25")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--fx-rate no aplica a facturas en MXN", result.stderr)

    def test_rate_conflicts_and_single_field_fallback(self):
        document = self.fixture(14)
        document["extensions"]["parse_cfdi_xml"]["exchange_rate"] = "18.0000"
        for args in ((), ("--fx-rate", "19")):
            result = run_mapper(document, *args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("contradictorios", result.stderr)
        document["invoice"]["exchange_rate"] = None
        self.assertEqual(self.mapped_rows(document)[-1]["Haber"], "20880.00")
        document["extensions"]["parse_cfdi_xml"].pop("exchange_rate")
        document["invoice"]["exchange_rate"] = "17.2500"
        self.assertEqual(self.mapped_rows(document)[-1]["Haber"], "20010.00")

        document = self.fixture(14)
        document["invoice"]["exchange_rate"] = "0"
        document["extensions"]["parse_cfdi_xml"]["exchange_rate"] = "0"
        self.assertEqual(self.mapped_rows(document, "--fx-rate", "1")[-1]["Haber"], "1160.00")

    def test_unsupported_currencies_and_parser(self):
        for currency in ("EUR", "XXX"):
            xml = next(XML_DIR.glob("14_*.xml")).read_bytes().replace(
                b'Moneda="USD"', f'Moneda="{currency}"'.encode("ascii")
            )
            result = run_parser_bytes(xml)
            self.assertEqual(result.returncode, 0, result.stderr)
            document = json.loads(result.stdout)
            self.assertEqual(document["invoice"]["currency"], currency)
            mapped = run_mapper(document)
            self.assertNotEqual(mapped.returncode, 0)
            self.assertIn(f"Moneda no soportada: {currency}. Solo se soportan MXN y USD", mapped.stderr)

    def test_usd_egreso_and_related_metadata(self):
        document = self.fixture(17)
        extension = document["extensions"]["parse_cfdi_xml"]
        self.assertEqual(extension["exchange_rate"], "17.2500")
        self.assertEqual(extension["related_cfdi"][0]["uuid"],
                         "A1B2C3D4-0000-4000-8000-000000000014")
        rows = self.mapped_rows(document)
        self.assertEqual(
            [(row["Cuenta"], row["Debe"], row["Haber"], row["ImporteOriginal"]) for row in rows],
            [("2010-001", "4002.00", "", "232.00"),
             ("6000-001", "", "3450.00", "200.00"),
             ("1190-001", "", "552.00", "32.00")],
        )
        self.assertIn("000000000014", rows[0]["Nota"])
        self.assertIn("USD @ 17.2500 (cfdi)", rows[0]["Nota"])

    def test_usd_withholdings_and_original_currency_validation(self):
        document = self.fixture(18)
        rows = self.mapped_rows(document)
        self.assertEqual(
            [(row["Cuenta"], row["Debe"], row["Haber"], row["ImporteOriginal"]) for row in rows],
            [("6000-001", "17250.00", "", "1000.00"),
             ("1190-001", "2760.00", "", "160.00"),
             ("2145-001", "", "1840.06", "106.67"),
             ("2140-001", "", "1725.00", "100.00"),
             ("2010-001", "", "16444.94", "953.33")],
        )
        self.assertIn("Retenciones: verificar entero al SAT; USD @ 17.2500 (cfdi)", rows[-1]["Nota"])
        document["invoice"]["amounts"]["total"] = "953.34"
        invalid = run_mapper(document)
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("Total mismatch", invalid.stderr)

        document = self.fixture(18)
        document["invoice"]["tax_withholdings"][0]["amount"] = "106.671"
        invalid = run_mapper(document)
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("representable in USD cents", invalid.stderr)

    def test_usd_egreso_with_withholdings_reverses_all_components(self):
        document = self.fixture(18)
        document["invoice"]["cfdi"]["document_type"] = "E"
        rows = self.mapped_rows(document)
        self.assertEqual(
            [(row["Cuenta"], row["Debe"], row["Haber"]) for row in rows],
            [("2010-001", "16444.94", ""),
             ("2145-001", "1840.06", ""),
             ("2140-001", "1725.00", ""),
             ("6000-001", "", "17250.00"),
             ("1190-001", "", "2760.00")],
        )

    def test_batch_mixed_currencies_with_and_without_override(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = root / "inputs"
            inputs.mkdir()
            for number in (1, 7, 14, 16):
                (inputs / f"{number:02d}.json").write_text(
                    json.dumps(self.fixture(number)), encoding="utf-8"
                )
            for manual in (False, True):
                with self.subTest(manual=manual):
                    output = root / ("manual" if manual else "cfdi")
                    output.mkdir()
                    command = [sys.executable, str(ROOT / "scripts" / "batch.py"), str(inputs)]
                    if manual:
                        command += ["--fx-rate", "18"]
                    result = subprocess.run(
                        command, cwd=output, capture_output=True, text=True, encoding="utf-8"
                    )
                    self.assertNotEqual(result.returncode, 0)
                    report = json.loads((output / "report.json").read_text(encoding="utf-8"))
                    self.assertEqual(report["ok_count"], 3 if manual else 2)
                    self.assertIn("Moneda no soportada: EUR", report["review"][0]["error"])
                    if not manual:
                        self.assertIn("USD requiere TipoCambio", report["review"][1]["error"])
                    self.assertEqual(
                        report["usd"],
                        [{"file": "14.json", "exchange_rate": "18.0000" if manual else "17.2500",
                          "exchange_rate_source": "manual" if manual else "cfdi"}]
                        + ([{"file": "16.json", "exchange_rate": "18.0000",
                             "exchange_rate_source": "manual"}] if manual else []),
                    )
                    with (output / "polizas.csv").open(encoding="utf-8", newline="") as file:
                        rows = list(csv.DictReader(file))
                    self.assertEqual({row["Folio"] for row in rows},
                                     {"101", "114", "116"} if manual else {"101", "114"})
                    self.assertTrue(all(not row["Moneda"] and not row["TipoCambio"]
                                        and not row["ImporteOriginal"]
                                        for row in rows if row["Folio"] == "101"))


if __name__ == "__main__":
    unittest.main()
