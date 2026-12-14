---
name: cfdi-poliza-skill
description: Map supported normalized Mexican CFDI invoice JSON to illustrative balanced journal rows for review.
version: 0.1.0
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

For CFDI 4.0 XML, `python scripts/parse_cfdi_xml.py <file.xml>` emits contract JSON and rejects DOCTYPE/ENTITY declarations; it does not verify `Sello` or `Certificado`. An absent global discount in stamped XML is emitted as `"0.00"`; an absent concept discount remains `null`. XML document types T, P, and N are preserved and may be unsupported by the mapper.

El mapper admite ingresos y egresos de compras con retenciones ISR/IVA y
cuentas opcionales configurables; el XML conserva los UUID relacionados para
la nota de egreso. T, P y N se rechazan explícitamente, y las monedas distintas
de MXN/USD y los traslados exentos sin importe siguen sin soporte. El procesamiento por lotes admite
`--chart` y reporta el motivo de cada rechazo.
Los egresos usan `EGR` en el concepto general; las retenciones positivas
añaden una nota para verificar el entero al SAT. Los errores del catálogo
identifican claves y líneas cuando es posible; las cuentas son ilustrativas
y deben corresponder al catálogo del cliente. El IVA a tasa cero con importe
cero no genera renglón de IVA y no se valida su tratamiento fiscal; el exento
sin importe se rechaza y no se valida el factor fiscal.

Las facturas y egresos USD se convierten por componente a MXN usando el TC del
CFDI o `--fx-rate`, con redondeo a centavos; el TC del CFDI puede diferir del
de contabilidad. Las columnas `Moneda`, `TipoCambio` e `ImporteOriginal`
registran datos USD y quedan vacías para MXN. En lotes el TC manual solo se
aplica a USD; no se valida contra el DOF ni se calculan revaluaciones,
diferencias al pagar, complementos REP o importaciones de servicios extranjeros.

## Workflow

1. Validate the JSON against the schema with format checking enabled. Unknown
   facts must remain null; an empty tax array asserts no such taxes. Do not
   insert accounting conclusions into the extraction. If validation fails,
   stop, report each schema error with its JSON path, and do not run the mapper.
2. Run `python scripts/mapper.py <invoice.json>`. On any validation or
   unsupported-input error, stop and report it; do not emit a final póliza.
   The mapper's supported subset and limitations are documented in the
   [contract guide](references/invoice-contract.md).
3. Present the CSV rows and balance result. If debits and credits do not
   balance, or the balance cannot be computed, do not present the rows as a
   final póliza. Report the imbalance and the mapper output, and stop.
   Explain that the default accounts
   in [cuentas.md](references/cuentas.md), tax treatment, and payment status
   require review. For both PUE and PPD, an ingreso credits the supplier;
   an egreso debits the supplier. Neither records a payment.
   PUE does not establish that payment occurred. Do not claim ERP import
   compatibility, payment, SAT validation, or global duplicate checking.
   `scripts/batch.py` can flag duplicate UUIDs within a single local batch;
   it does not check previous batches. The optional text-PDF helper described
   in the README is separate from this JSON-only skill.

See the synthetic inputs and generated outputs in [examples](examples/).
