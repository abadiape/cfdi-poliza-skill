import contextlib
import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from mapper import MappingError, SCHEMA_PATH, load_chart, main, map_one


def example(name="ex01_estandar.json"):
    with (ROOT / "examples" / name).open(encoding="utf-8") as file:
        return json.load(file)


class MapperTests(unittest.TestCase):
    def test_chart_optional_withholdings_and_invalid_keys(self):
        base = "key,account\ngasto,A1\niva,A2\nieps,A3\nprov,A4\n"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chart.csv"
            path.write_text(base, encoding="utf-8")
            chart = load_chart(path)
            self.assertEqual((chart["ret_isr"], chart["ret_iva"]), ("2140-001", "2145-001"))
            path.write_text(base + "ret_isr,R1\nret_iva,R2\n", encoding="utf-8")
            chart = load_chart(path)
            doc = example()
            doc["invoice"]["tax_withholdings"] = [
                {"code": "001", "amount": "0.40"},
                {"code": "001", "amount": "0.60"},
                {"code": "002", "amount": "2.00"},
            ]
            doc["invoice"]["amounts"]["total"] = "15715.00"
            rows, report = map_one(doc, chart=chart)
            self.assertEqual([(row[4], row[7]) for row in rows if row[4] in ("R1", "R2")],
                             [("R2", Decimal("2.00")), ("R1", Decimal("1.00"))])
            self.assertEqual(report["debe"], report["haber"])
            for extra in ("otro,X\n", "ret_isr,R1\n", "gasto,X\n", "ret_isr,\nret_iva,R2\n"):
                with self.subTest(extra=extra):
                    path.write_text(base + extra, encoding="utf-8")
                    with self.assertRaises(MappingError):
                        load_chart(path)

    def test_chart_errors_identify_key_and_csv_line(self):
        base = "key,account\ngasto,A1\niva,A2\nieps,A3\nprov,A4\n"
        cases = (
            (base + "ret_isr,R1\n", ("ret_iva", "juntas")),
            (base + "ret_iva,R2\n", ("ret_isr", "juntas")),
            (base + "gasto,X\n", ("gasto", "duplicada", "línea 6")),
            (base + "otro,X\n", ("otro", "desconocida", "línea 6")),
            (base.replace("iva,A2\n", ""), ("iva", "obligatoria")),
            (base.replace("iva,A2\n", "iva, \n"), ("iva", "vacía", "línea 3")),
            (base + ",X\n", ("clave", "vacía", "línea 6")),
            (base + "ret_isr\n", ("ret_isr", "vacía", "línea 6")),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chart.csv"
            for content, expected in cases:
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    with self.assertRaises(MappingError) as error:
                        load_chart(path)
                    for part in expected:
                        self.assertIn(part, str(error.exception))
                    if content == base + "ret_isr,R1\n":
                        self.assertEqual(
                            str(error.exception),
                            "Falta la cuenta opcional ret_iva "
                            "(deben proporcionarse ret_isr y ret_iva juntas)",
                        )

    def test_map_one_chart_errors_identify_key(self):
        cases = (
            ({"gasto": "A1", "iva": "A2", "ieps": "A3"}, ("prov", "obligatoria")),
            ({"gasto": "A1", "iva": "", "ieps": "A3", "prov": "A4"}, ("iva", "vacía")),
            ({"gasto": "A1", "iva": "A2", "ieps": "A3", "prov": "A4",
              "ret_isr": "R1"}, ("ret_iva", "juntas")),
            ({"gasto": "A1", "iva": "A2", "ieps": "A3", "prov": "A4",
              "otro": "X"}, ("otro", "desconocida")),
        )
        for chart, expected in cases:
            with self.subTest(chart=chart):
                with self.assertRaises(MappingError) as error:
                    map_one(example(), chart=chart)
                for part in expected:
                    self.assertIn(part, str(error.exception))

    def test_schema_and_examples(self):
        with SCHEMA_PATH.open(encoding="utf-8") as file:
            Draft202012Validator.check_schema(json.load(file))
        for name, total in (("ex01_estandar.json", "15718.00"),
                            ("ex02_ppd.json", "26703.20"),
                            ("ex03_ieps.json", "30780.00")):
            with self.subTest(name=name):
                rows, report = map_one(example(name))
                self.assertEqual(report["debe"], Decimal(total))
                self.assertEqual(report["haber"], Decimal(total))
                self.assertEqual(sum(r[6] for r in rows if isinstance(r[6], Decimal)),
                                 sum(r[7] for r in rows if isinstance(r[7], Decimal)))
                if "ppd" in name:
                    self.assertIn("pendiente", rows[-1][11])
                if "ieps" in name:
                    self.assertTrue(any(row[4] == "1185-001" for row in rows))

    def test_discount_is_subtracted_once(self):
        doc = example()
        doc["invoice"]["amounts"].update(discount="100.00", total="15618.00")
        rows, _ = map_one(doc)
        self.assertEqual(rows[0][6], Decimal("13450.00"))

    def test_zero_taxes_and_extension(self):
        doc = example()
        doc["invoice"]["tax_transfers"] = []
        doc["invoice"]["amounts"]["total"] = "13550.00"
        doc["extensions"] = {"erp.example": {"vendor_id": "42"}}
        rows, _ = map_one(doc)
        self.assertEqual(len(rows), 2)

    def test_unknown_and_unsupported_fields_fail(self):
        cases = [
            ("unknown discount", lambda i: i["amounts"].update(discount=None)),
            ("unknown transfers", lambda i: i.update(tax_transfers=None)),
            ("unknown withholdings", lambda i: i.update(tax_withholdings=None)),
            ("unknown method", lambda i: i["cfdi"].update(payment_method=None)),
            ("foreign currency", lambda i: i.update(currency="USD")),
            ("withholding", lambda i: i.update(tax_withholdings=[{"code": "001", "amount": "1.00"}])),
            ("unknown tax", lambda i: i.update(tax_transfers=[{"code": None, "amount": "1.00"}])),
            ("other tax", lambda i: i.update(tax_transfers=[{"code": "001", "amount": "1.00"}])),
            ("fractional cents", lambda i: i["amounts"].update(subtotal="13550.001")),
            ("total mismatch", lambda i: i["amounts"].update(total="15717.99")),
            ("invalid date", lambda i: i.update(issue_date="2025-02-30")),
            ("invalid rfc", lambda i: i["issuer"].update(rfc="BAD")),
            ("invalid uuid", lambda i: i["cfdi"].update(uuid="not-a-uuid")),
            ("float amount", lambda i: i["amounts"].update(total=15718.0)),
        ]
        for name, change in cases:
            with self.subTest(name=name):
                doc = example()
                change(doc["invoice"])
                with self.assertRaises(MappingError):
                    map_one(doc)

    def test_flat_input_is_rejected(self):
        with self.assertRaises(MappingError):
            map_one({"folio": "123", "total": 100})
        doc = example()
        doc["schema_version"] = "2.0.0"
        with self.assertRaises(MappingError):
            map_one(doc)

    def test_failure_does_not_emit_csv(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = main(["mapper.py", str(ROOT / "examples" / "missing.json")])
        self.assertEqual(status, 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("Error:", stderr.getvalue())

        doc = example()
        doc["invoice"]["cfdi"]["payment_method"] = None
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                status = main(["mapper.py", str(path)])
        self.assertEqual(status, 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("payment_method", stderr.getvalue())

    def test_example_csv_matches_cli(self):
        for stem in ("ex01_estandar", "ex02_ppd", "ex03_ieps"):
            with self.subTest(stem=stem):
                result = subprocess.run(
                    [sys.executable, str(ROOT / "scripts" / "mapper.py"),
                     str(ROOT / "examples" / f"{stem}.json")],
                    capture_output=True, text=True, encoding="utf-8", check=True,
                )
                with (ROOT / "examples" / f"{stem}_poliza.csv").open(
                    encoding="utf-8", newline=""
                ) as file:
                    expected = list(csv.reader(file))
                actual = list(csv.reader(io.StringIO(result.stdout)))
                self.assertEqual([row[:12] for row in actual], [row[:12] for row in expected])
                self.assertEqual(actual, expected)
                self.assertEqual(actual[0][12:], ["Moneda", "TipoCambio", "ImporteOriginal"])
                self.assertTrue(all(row[12:] == ["", "", ""] for row in actual[1:]))


if __name__ == "__main__":
    unittest.main()
