---
name: cfdi-poliza-skill
description: Map supported normalized Mexican CFDI invoice JSON to illustrative balanced journal rows for review.
version: 2.0.0
author: Pedro Abadía
license: proprietary
tags: [mexico, cfdi, contabilidad, poliza, facturas]
agents: [claude-code, cursor, codex-cli, windsurf, copilot]
---

# CFDI → póliza MX

Convert **already-extracted** invoice facts into illustrative accounting rows.
The [invoice extraction contract](references/invoice-contract.md) and
[schema](schemas/invoice-extraction-1.0.0.schema.json) define the input.
Extraction and accounting rules are separate; this skill does not read PDFs,
perform OCR, call a model, check SAT, or post to an ERP.

If given a PDF or image, request contract JSON from an external extractor.
Never infer missing facts or claim that a PDF, RFC or UUID is authentic.
The old flat JSON format is not supported. The contract is invoice-first; it
does not yet define contract, POD, claim or CV extraction.

## Workflow

1. Validate the JSON against the schema with format checking enabled. Unknown
   facts must remain null; an empty tax array asserts no such taxes. Do not
   insert accounting conclusions into the extraction.
2. Run `python scripts/mapper.py <invoice.json>`. On any validation or
   unsupported-input error, stop and report it; do not emit a final póliza.
   The mapper's supported subset and limitations are documented in the
   [contract guide](references/invoice-contract.md).
3. Present the CSV rows and balance result. Explain that the default accounts
   in [cuentas.md](references/cuentas.md), tax treatment, and payment status
   require review. The mapper creates a supplier credit for both PUE and PPD;
   PUE does not establish that payment occurred. Do not claim ERP import
   compatibility, payment, SAT validation, or global duplicate checking.
   `scripts/batch.py` can flag duplicate UUIDs within a single local batch;
   it does not check previous batches. The optional text-PDF helper described
   in the README is separate from this JSON-only skill.

See the synthetic inputs and generated outputs in [examples](examples/).
