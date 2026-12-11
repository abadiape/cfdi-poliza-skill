# CFDI → póliza MX

This package separates a versioned, OCR-neutral invoice extraction contract
from an illustrative Mexican accounting mapper. It does not extract PDFs, call
an LLM, verify SAT records, or post to an ERP.

## Pipeline

1. Extract externally, for example with [llm-harness-lite](https://github.com/abadiape/llm-harness-lite).
2. Normalize the extracted facts to [invoice extraction 1.0.0](schemas/invoice-extraction-1.0.0.schema.json).
   See [the contract guide](references/invoice-contract.md) and [examples](examples/).
3. Validate and map supported invoices with `scripts/mapper.py`. Review the
   resulting accounts, tax treatment and payment status before using the CSV.

The harness's [document example](https://github.com/abadiape/llm-harness-lite/blob/main/examples/07_document_inquirer.py)
reads text-based PDFs with pypdf; image-only PDFs need a separate OCR provider.
It is a document Q&A example, not a ready-made contract adapter. Build and
validate your own external normalization step. Choose the model and provider
with appropriate privacy controls; document contents may be sensitive.

## Run

Requires Python 3.10+ and the dependency in `requirements.txt`:

```text
python -m pip install -r requirements.txt
python scripts/mapper.py examples/ex01_estandar.json
python -m unittest discover -s tests
```

CSV goes to stdout; errors and the balance report go to stderr. Unsupported or
invalid inputs produce no CSV and a nonzero exit code. The old flat JSON input
is intentionally no longer supported.
