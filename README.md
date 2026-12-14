# CFDI → póliza MX

Input 1 invoice JSON → Output import-ready póliza CSV in 1 command. Balances Debe=Haber,
splits IVA/IEPS, flags PPD provision. Rejects bad data instead of guessing.
python scripts/mapper.py examples/contract/ex05_clean.json → 4 rows, $10,440 OK.
You bring JSON (via your extractor agent). Skill guarantees the accounting math.

## Phase A: text PDF → extraction JSON

Install Python 3.10+ and the two declared dependencies, `pypdf` and
`jsonschema`, using `python -m pip install -r requirements.txt`. No API,
network service or model is used at runtime.

```text
python scripts/extract_simple.py input.pdf > invoice.json
```

In PowerShell, use UTF-8 output (PowerShell 7 redirection uses UTF-8) and
check the extractor exit status before using the file. A PDF with fewer than
300 stripped text characters exits 2 and prints no JSON. Scans require
[external OCR](references/ocr-path.md); this helper does not perform OCR.

The helper is deliberately limited to unambiguous, labeled, text-based fields.
It recognizes explicit `RFC Emisor`, `RFC Receptor`, `Tipo de comprobante`,
`Moneda`, payment codes, dates, UUIDs and labeled amounts. It does not infer a
zero discount, document type, currency or absence of retentions. It requires a
stated `Total impuestos trasladados` that reconciles with the recognized IVA
and IEPS lines before treating the transfer list as complete. Unknown or
conflicting values remain null. A stated nonzero withholding is retained as
unknown-code withholding and rejected by the mapper. Verify the complete
document and evidence manually: regex matching does not establish that the PDF
or tax summaries are authentic, complete or correctly classified.

## Entrada XML

Para CFDI 4.0, `python scripts/parse_cfdi_xml.py factura.xml > invoice.json`
genera datos del contrato 1.0.0 y calcula SHA-256 del archivo. Rechaza XML
malformado, versiones distintas de 4.0 y cualquier declaración DOCTYPE/ENTITY;
no verifica `Sello` ni `Certificado`. Los importes se conservan como cadenas
decimales. En un CFDI 4.0 timbrado, la ausencia de `Descuento` global respalda
que no hay descuento, por lo que se emite `"0.00"`; los descuentos ausentes en
conceptos siguen como `null`. En la ruta PDF, `extract_simple.py` sigue
emitiendo `null` si falta, pues allí existe incertidumbre real. El timbre no
demuestra autenticidad: no se verifica la firma. Los tipos T, P y N
se representan en `invoice.cfdi.document_type`, aunque el mapper puede no
soportarlos. Un traslado `Exento` sin `Importe` conserva `amount: null` y aporta
cero solo a las comprobaciones aritméticas.

Alternatively use an external extractor such as
[llm-harness-lite](https://github.com/abadiape/llm-harness-lite) and normalize
its output to the same contract. Its document example reads embedded PDF text;
image-only PDFs need separate OCR. Treat document contents as sensitive and
choose appropriate local or provider privacy controls.

## Validate → Phase B: JSON → póliza

[The contract](schemas/invoice-extraction-1.0.0.schema.json) is normative;
see its [guide](references/invoice-contract.md). Schema-valid JSON may still be
incomplete or unsupported for accounting. `mapper.py` validates it with
Draft 2020-12 and format checking before mapping:

```text
python scripts/mapper.py invoice.json
python scripts/mapper.py invoice.json --chart accounts.csv
python -m unittest discover -s tests
```

CSV goes to stdout; errors and balance diagnostics go to stderr. Invalid or
unsupported invoices produce no CSV and a nonzero exit code. The old flat
JSON input is not supported. See [account configuration](references/cuentas.md).
La salida CSV y los diagnósticos del mapper usan UTF-8.
Output is illustrative: a professional must review accounts, tax treatment,
payment and ERP import. PUE does not establish payment.

El mapper admite ingresos y egresos de compras y retenciones ISR/IVA; las
cuentas de retención opcionales se configuran con `--chart`. Los CFDI
relacionados extraídos del XML se anotan en el proveedor de los egresos.
Los tipos T, P y N se rechazan con su motivo; las monedas distintas de MXN/USD
y los traslados exentos sin importe siguen sin soporte, y la tasa cero no
implica validación fiscal.
El concepto general de egresos comienza con `EGR` y la nota del proveedor
advierte verificar el entero al SAT cuando existen retenciones positivas.
Los errores del catálogo identifican la clave y, cuando es posible, la línea;
las cuentas son ilustrativas y deben corresponder al catálogo del cliente.
IVA a tasa cero con importe cero no genera renglón de IVA; el mapper no valida
el factor fiscal y rechaza el exento sin importe.

Las facturas y egresos USD se convierten por componente a MXN con redondeo
`ROUND_HALF_UP`, usando el tipo de cambio del CFDI o `--fx-rate 17.25`; el
tipo del CFDI puede diferir del utilizado por contabilidad. Las columnas
finales `Moneda`, `TipoCambio` e `ImporteOriginal` registran la moneda, tasa e
importe USD de cada renglón y permanecen vacías en MXN. Se informa cualquier
diferencia frente a convertir el total directamente. No se verifica el TC
contra el DOF ni se realizan revaluaciones, diferencias al pagar, complementos
REP o importación de servicios del extranjero.

The [contract fixtures](examples/contract/) include a withholding example
and a hypothetical no-withholding variant that maps.
They share a UUID because the latter is a what-if variant, not a second
invoice; neither implies SAT validation or timbrado.

## Batch

From an empty output directory, run `python <path-to-scripts>/batch.py
<path-to-invoice-json-directory>`. The script reads `*.json` in filename order
and writes `polizas.csv` and `report.json` in the current directory; it refuses
to overwrite either file. The report lists successful mappings, rejected files
and UUIDs repeated within this batch. The first occurrence reserves a UUID
even if mapping subsequently fails; missing UUIDs cannot be deduplicated.
Exit status is nonzero if any invoice needs review. This is not a persistent
duplicate check or an ERP import.

Para un catálogo personalizado, agrega `--chart accounts.csv`; el reporte
incluye el motivo textual de cada archivo rechazado y, en `usd`, el tipo de
cambio y origen de cada USD aceptado. En lotes `--fx-rate` solo se aplica a
USD y se ignora para MXN; en el mapper individual se rechaza para MXN.
