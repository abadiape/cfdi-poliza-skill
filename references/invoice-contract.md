# Invoice extraction contract 1.0.0

The [JSON Schema](../schemas/invoice-extraction-1.0.0.schema.json) is the
normative structure. Validate with a Draft 2020-12 validator and format
checking enabled. This is an invoice contract, not yet a contract for other
document types. `schema_version` identifies its exact version; incompatible
changes require a new version and an explicit adapter.

## Extraction boundary

- Record what the document says, not account assignments, inferred payment
  status, validation against SAT, or a decision that it is safe to post.
- Set a required but unknown scalar to `null`; do not manufacture a zero,
  payment method, currency, UUID, or other fact. Optional fields may be omitted.
  An empty tax array means the extractor established there are no such taxes;
  `null` means unknown. Likewise, `line_items: null` means not extracted;
  `[]` means established to be empty.
- Amounts, rates and quantities are nonnegative decimal strings with up to
  six fractional digits, not floating-point JSON numbers. Invoice amounts are
  in `currency`; `amounts.subtotal` is before `amounts.discount`. Tax arrays
  are document-level totals, not line tax lists. CFDI transfer codes `002`
  and `003` denote IVA and IEPS. Other codes can be preserved, but the
  mapper does not support them. Retentions go in `tax_withholdings`.
- Preserve CFDI codes as codes, e.g. `PUE`, `03`, `G03` and `I`. Keep the
  folio and series separately. `issue_date` is the document's local calendar
  date, while optional `issue_datetime` preserves its original representation;
  do not infer a timezone. RFC and UUID structure is not proof of authenticity.
- `source.document_id` is an opaque caller-controlled identifier, not
  necessarily a path or a globally unique ID. Optional SHA-256 identifies
  source bytes; it does not prove authenticity. Evidence keys are JSON
  Pointers to extracted values; pages are 1-based. Confidence scores are
  provider-specific and not comparable across providers. Evidence text can
  contain personal information: store and transmit it only as permitted.
  The schema does not verify that pointers resolve.
- Put provider/ERP-specific data in `extensions`, grouped under an owner
  namespace, rather than redefining core fields. The mapper ignores extensions.
  Avoid inserting sensitive raw document content unless required.

## Mapping boundary

The schema permits incomplete extraction; schema validity does **not** imply
accounting readiness. The current mapper additionally requires a folio, date,
issuer RFC, CFDI type `I` or `E`, `PUE`/`PPD`, MXN or USD, known subtotal, discount,
total, and known document-level transfer and withholding lists. It
supports transfer codes `002` (IVA) and `003` (IEPS), and withholding codes
`001` (ISR) and `002` (IVA). It rejects other codes, fractional cents,
nonpositive totals and totals that do not reconcile exactly. Subtotal minus
discount plus transfers minus withholdings must equal total. A zero discount
must be supported by the source, not assumed.

The mapper is a limited example, not a complete CFDI 4.0 validator. It does
not verify line items against totals, SAT catalogs, tax rates, deductibility,
tax eligibility, payment, duplicate UUIDs, cancellation, or ERP import
compatibility. Other currencies, exempt transfers without an amount, and other
CFDI types remain unsupported. USD requires a positive exchange rate from the
CFDI or a manual override; conflicting extracted rates are rejected. Components
are converted separately to MXN and rounded to cents using ROUND_HALF_UP;
supplier payable is their signed sum and any difference from the directly
converted total is disclosed. The CSV preserves each row's original USD
amount, rate and currency. In batch, a manual rate applies only to USD.
There is no payment exchange difference, REP complement, balance revaluation,
DOF rate verification, or support for importing services from abroad. The CFDI
rate may differ from the rate required by accounting.
A zero-rate transfer with a known zero
amount can be mapped without an IVA row, but its tax treatment is not
validated. An exempt IVA transfer without an amount is rejected; the mapper
does not validate the tax factor.
Ingreso credits the supplier for both payment methods; egreso reverses the
entry and debits the supplier. The mapper reads
`extensions.parse_cfdi_xml.related_cfdi` only to annotate egreso supplier
rows; it does not verify the relationship. `PUE` is not evidence of payment.
Defaults and all outputs require professional review.
Invoices outside this subset need another accounting rules implementation.
