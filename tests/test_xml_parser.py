import csv
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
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


def run_mapper(document: dict[str, object], *args: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "invoice.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(MAPPER), str(path), *args],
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
    def parsed_fixture(self, number: int) -> dict:
        result = run_parser(next(XML_DIR.glob(f"{number:02d}_*.xml")))
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        Draft202012Validator(SCHEMA, format_checker=FormatChecker()).validate(document)
        return document

    def test_existing_invoice_csv_rows_do_not_change(self):
        cases = {
            1: ("10000.00", "1600.00", None, "11600.00"),
            2: ("9000.00", "1440.00", None, "10440.00"),
            3: ("1000.00", "172.80", "80.00", "1252.80"),
            5: ("5000.00", "800.00", None, "5800.00"),
            8: ("3000.00", None, None, "3000.00"),
            10: ("3400.99", "544.16", None, "3945.15"),
        }
        for number, (expense, iva, ieps, total) in cases.items():
            with self.subTest(fixture=number):
                mapped = run_mapper(self.parsed_fixture(number))
                self.assertEqual(mapped.returncode, 0, mapped.stderr)
                folio = str(100 + number)
                method = "99" if number == 5 else "03"
                tipo = "Diario-Provision-PPD" if number == 5 else "Diario"
                common = [tipo, "0001", "2026-03-10",
                          f"FAC {folio} ESCUELA KEMPER URGATE {method}"]
                trace = [f"A1B2C3D4-0000-4000-8000-{number:012d}", folio, "EKU9003173C9"]
                expected = [common + ["6000-001", f"Compra {folio}", expense, ""] + trace + [""]]
                if iva is not None:
                    expected.append(common + ["1190-001", f"IVA {folio}", iva, ""] + trace + [""])
                if ieps is not None:
                    expected.append(common + ["1185-001", f"IEPS {folio}", ieps, ""] + trace + [""])
                note = ("PPD provision, pendiente complemento" if number == 5
                        else "PUE: verificar pago y cuenta")
                expected.append(common + ["2010-001", "Proveedor EKU9003173C9", "", total] + trace + [note])
                actual = list(csv.reader(io.StringIO(mapped.stdout)))
                self.assertEqual(actual[0], [
                    "TipoPoliza", "NumPoliza", "Fecha", "ConceptoGeneral", "Cuenta",
                    "ConceptoMov", "Debe", "Haber", "UUID", "Folio", "RFC", "Nota",
                    "Moneda", "TipoCambio", "ImporteOriginal",
                ])
                self.assertEqual([row[:12] for row in actual[1:]], expected)
                self.assertTrue(all(row[12:] == ["", "", ""] for row in actual[1:]))

    def test_retention_and_egreso_exact_rows(self):
        for number, expected in (
            (4, [
                ("6000-001", "Compra 104", "10000.00", ""),
                ("1190-001", "IVA 104", "1600.00", ""),
                ("2145-001", "IVA retenido 104", "", "1066.67"),
                ("2140-001", "ISR retenido 104", "", "1000.00"),
                ("2010-001", "Proveedor EKU9003173C9", "", "9533.33"),
            ]),
            (6, [
                ("2010-001", "Proveedor EKU9003173C9", "2320.00", ""),
                ("6000-001", "Devolución/descuento 106", "", "2000.00"),
                ("1190-001", "IVA 106", "", "320.00"),
            ]),
        ):
            with self.subTest(fixture=number):
                document = self.parsed_fixture(number)
                result = run_mapper(document)
                self.assertEqual(result.returncode, 0, result.stderr)
                rows = list(csv.DictReader(io.StringIO(result.stdout)))
                self.assertEqual(
                    [(row["Cuenta"], row["ConceptoMov"], row["Debe"], row["Haber"])
                     for row in rows], expected
                )
                folio = str(100 + number)
                tipo = "Diario" if number == 4 else "Diario-Egreso"
                prefix = "FAC" if number == 4 else "EGR"
                common = [tipo, "0001", "2026-03-10",
                          f"{prefix} {folio} ESCUELA KEMPER URGATE 03"]
                trace = [f"A1B2C3D4-0000-4000-8000-{number:012d}",
                         folio, "EKU9003173C9"]
                supplier_note = (
                    "PUE: verificar pago y cuenta; Retenciones: verificar entero al SAT"
                    if number == 4 else
                    "Egreso: revisar aplicación contra CFDI relacionado: "
                    "A1B2C3D4-0000-4000-8000-000000000001"
                )
                expected_rows = [
                    common + list(fields) + trace
                    + [supplier_note if fields[0] == "2010-001" else ""]
                    for fields in expected
                ]
                self.assertEqual([list(row.values())[:12] for row in rows], expected_rows)
                self.assertTrue(all(list(row.values())[12:] == ["", "", ""] for row in rows))
                self.assertEqual(
                    sum((Decimal(row["Debe"]) for row in rows if row["Debe"]), Decimal(0)),
                    sum((Decimal(row["Haber"]) for row in rows if row["Haber"]), Decimal(0)),
                )
                if number == 4:
                    self.assertIn("debe=11600.00 haber=11600.00", result.stderr)
                    self.assertEqual({row["ConceptoGeneral"] for row in rows},
                                     {"FAC 104 ESCUELA KEMPER URGATE 03"})
                    self.assertEqual(rows[-1]["Nota"],
                                     "PUE: verificar pago y cuenta; Retenciones: verificar entero al SAT")
                else:
                    self.assertEqual({row["TipoPoliza"] for row in rows}, {"Diario-Egreso"})
                    self.assertEqual({row["ConceptoGeneral"] for row in rows},
                                     {"EGR 106 ESCUELA KEMPER URGATE 03"})
                    self.assertEqual(
                        document["extensions"]["parse_cfdi_xml"]["related_cfdi"],
                        [{"relation_type": "01", "uuid": "A1B2C3D4-0000-4000-8000-000000000001"}],
                    )
                    self.assertIn("A1B2C3D4-0000-4000-8000-000000000001", rows[0]["Nota"])

    def test_egreso_with_withholdings_and_related_uuid_validation(self):
        document = self.parsed_fixture(4)
        document["invoice"]["cfdi"]["document_type"] = "E"
        document["extensions"] = self.parsed_fixture(6)["extensions"]
        result = run_mapper(document)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = list(csv.DictReader(io.StringIO(result.stdout)))
        self.assertEqual(
            [(row["Cuenta"], row["Debe"], row["Haber"]) for row in rows],
            [("2010-001", "9533.33", ""), ("2145-001", "1066.67", ""),
             ("2140-001", "1000.00", ""), ("6000-001", "", "10000.00"),
             ("1190-001", "", "1600.00")],
        )
        self.assertIn("debe=11600.00 haber=11600.00", result.stderr)
        self.assertEqual(
            rows[0]["Nota"],
            "Egreso: revisar aplicación contra CFDI relacionado: "
            "A1B2C3D4-0000-4000-8000-000000000001; Retenciones: verificar entero al SAT",
        )
        self.assertTrue(all(row["ConceptoGeneral"].startswith("EGR 104 ") for row in rows))

        document["extensions"] = {"parse_cfdi_xml": {"related_cfdi": [{"uuid": "invalid"}]}}
        invalid = run_mapper(document)
        self.assertNotEqual(invalid.returncode, 0)
        self.assertEqual(invalid.stdout, "")
        self.assertIn("Invalid UUID", invalid.stderr)

    def test_zero_withholding_does_not_add_supplier_note(self):
        for kind in ("I", "E"):
            document = self.parsed_fixture(1)
            document["invoice"]["cfdi"]["document_type"] = kind
            document["invoice"]["tax_withholdings"] = [{"code": "001", "amount": "0.00"}]
            result = run_mapper(document)
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = list(csv.DictReader(io.StringIO(result.stdout)))
            supplier = next(row for row in rows if row["Cuenta"] == "2010-001")
            self.assertNotIn("Retenciones:", supplier["Nota"])

    def test_withholding_validation_and_type_priority(self):
        for change, message in (
            (lambda invoice: invoice["tax_withholdings"][0].update(code="003"),
             "Unsupported tax withholdings code: 003"),
            (lambda invoice: invoice["tax_withholdings"][0].update(amount="1066.671"),
             "representable in MXN cents"),
            (lambda invoice: invoice["amounts"].update(total="9533.32"), "Total mismatch"),
        ):
            document = self.parsed_fixture(4)
            change(document["invoice"])
            result = run_mapper(document)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertIn(message, result.stderr)

        for number, reason in ((11, "traslado"), (12, "pago/REP"), (13, "nómina")):
            result = run_mapper(self.parsed_fixture(number))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Tipo de comprobante no soportado", result.stderr)
            self.assertIn(reason, result.stderr)
            self.assertNotIn("discount", result.stderr)
            self.assertNotIn("payment_method", result.stderr)

        for number, message in ((7, "Moneda no soportada: EUR"), (9, "amount is unknown")):
            result = run_mapper(self.parsed_fixture(number))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)

    def test_related_xml_multiple_groups(self):
        source = next(XML_DIR.glob("06_*.xml")).read_bytes()
        insertion = (
            b'<cfdi:CfdiRelacionados TipoRelacion="04">'
            b'<cfdi:CfdiRelacionado UUID="A1B2C3D4-0000-4000-8000-000000000002"/>'
            b'</cfdi:CfdiRelacionados>'
        )
        result = run_parser_bytes(source.replace(b"<cfdi:Emisor ", insertion + b"<cfdi:Emisor ", 1))
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        Draft202012Validator(SCHEMA, format_checker=FormatChecker()).validate(document)
        self.assertEqual(document["extensions"]["parse_cfdi_xml"]["related_cfdi"], [
            {"relation_type": "01", "uuid": "A1B2C3D4-0000-4000-8000-000000000001"},
            {"relation_type": "04", "uuid": "A1B2C3D4-0000-4000-8000-000000000002"},
        ])
        mapped = run_mapper(document)
        self.assertEqual(mapped.returncode, 0, mapped.stderr)
        rows = list(csv.DictReader(io.StringIO(mapped.stdout)))
        self.assertIn("000000000001;A1B2C3D4-0000-4000-8000-000000000002", rows[0]["Nota"])
        self.assertNotIn("extensions", self.parsed_fixture(1))

    def test_batch_with_custom_chart_and_rejection_reasons(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = root / "inputs"
            inputs.mkdir()
            for number in (1, 4, 7, 11):
                document = self.parsed_fixture(number)
                (inputs / f"{number:02d}.json").write_text(json.dumps(document), encoding="utf-8")
            chart = root / "chart.csv"
            chart.write_text(
                "key,account\ngasto,A1\niva,A2\nieps,A3\nprov,A4\nret_isr,R1\nret_iva,R2\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "batch.py"), str(inputs),
                 "--chart", str(chart)],
                capture_output=True, text=True, encoding="utf-8", cwd=root,
            )
            self.assertNotEqual(result.returncode, 0)
            report = json.loads((root / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["ok_count"], 2)
            self.assertEqual(len(report["review"]), 2)
            self.assertIn("07.json: Moneda no soportada: EUR", report["review"][0]["error"])
            self.assertIn("11.json: Tipo de comprobante no soportado", report["review"][1]["error"])
            with (root / "polizas.csv").open(encoding="utf-8", newline="") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual({row["Folio"] for row in rows}, {"101", "104"})
            self.assertTrue({"R1", "R2"}.issubset({row["Cuenta"] for row in rows}))

    def test_batch_rejects_bad_chart_before_creating_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            chart = root / "chart.csv"
            chart.write_text(
                "key,account\ngasto,A1\niva,A2\nieps,A3\nprov,A4\notro,X\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "batch.py"), str(root),
                 "--chart", str(chart)],
                capture_output=True, text=True, encoding="utf-8", cwd=root,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("clave desconocida: otro", result.stderr)
            self.assertIn("línea 6", result.stderr)
            self.assertFalse((root / "polizas.csv").exists())
            self.assertFalse((root / "report.json").exists())

    def test_valid_fixtures_validate_and_round_trip_to_mapper(self):
        mapped = {"01", "02", "03", "04", "05", "06", "08", "10"}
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
                if f"{number:02d}" in mapped:
                    self.assertEqual(mapped_result.returncode, 0, mapped_result.stderr)
                    self.assertNotEqual(mapped_result.stdout, "")
                    if number in (1, 8):
                        rows = list(csv.DictReader(io.StringIO(mapped_result.stdout)))
                        debit = sum((Decimal(row["Debe"]) for row in rows if row["Debe"]), Decimal(0))
                        credit = sum((Decimal(row["Haber"]) for row in rows if row["Haber"]), Decimal(0))
                        expected_total = Decimal("11600.00" if number == 1 else "3000.00")
                        self.assertEqual(debit, expected_total)
                        self.assertEqual(credit, expected_total)
                else:
                    self.assertNotEqual(mapped_result.returncode, 0)
                    self.assertEqual(mapped_result.stdout, "")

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

    def test_absent_global_discount_is_zero_but_concept_discount_is_null(self):
        path = next(XML_DIR.glob("01_*.xml"))
        result = run_parser(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        self.assertEqual(document["invoice"]["amounts"]["discount"], "0.00")
        self.assertIsNone(document["invoice"]["line_items"][0]["discount"])

        incorrect = run_parser(next(XML_DIR.glob("90_*.xml")))
        self.assertEqual(incorrect.returncode, 3)
        self.assertEqual(incorrect.stdout, "")

    def test_discount_values_are_preserved(self):
        invoice_02 = json.loads(run_parser(next(XML_DIR.glob("02_*.xml"))).stdout)["invoice"]
        self.assertEqual(invoice_02["amounts"]["discount"], "1000.00")
        invoice_10 = json.loads(run_parser(next(XML_DIR.glob("10_*.xml"))).stdout)["invoice"]
        self.assertEqual(invoice_10["amounts"]["discount"], "100.00")
        self.assertIsNone(invoice_10["line_items"][0]["discount"])
        self.assertEqual(invoice_10["line_items"][1]["discount"], "100.00")

    def test_without_document_taxes_consistency(self):
        source = next(XML_DIR.glob("11_*.xml")).read_bytes()
        result = run_parser_bytes(source)
        self.assertEqual(result.returncode, 0, result.stderr)
        invoice = json.loads(result.stdout)["invoice"]
        self.assertIsNone(invoice["tax_transfers"])
        self.assertIsNone(invoice["tax_withholdings"])

        incorrect = source.replace(b' Total="0.00"', b' Total="1.00"', 1)
        result = run_parser_bytes(incorrect)
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout, "")
        self.assertIn("0.00", result.stderr)
        self.assertIn("1.00", result.stderr)

        cases = {
            "ObjetoImp 02": source.replace(b'ObjetoImp="01"', b'ObjetoImp="02"', 1),
            **{
                node: source.replace(
                    b"</cfdi:Concepto>",
                    f"<cfdi:{node}/></cfdi:Concepto>".encode("ascii"),
                    1,
                )
                for node in ("Impuestos", "Traslados", "Retenciones")
            },
        }
        for label, data in cases.items():
            with self.subTest(case=label):
                result = run_parser_bytes(data)
                self.assertEqual(result.returncode, 3)
                self.assertEqual(result.stdout, "")
                self.assertIn("Conceptos declaran impuestos pero falta Impuestos global", result.stderr)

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
