Title: CFDI Invoice JSON → Illustrative Póliza
Price: $12
Tagline: Turn normalized Mexican invoice facts into balanced example journal rows.

Inputs: versioned invoice extraction JSON. An optional local helper extracts
limited labeled data from text PDFs; scanned PDFs need external OCR and
normalization. A missing or ambiguous fact must remain unknown.

Limits: MXN CFDI ingreso (I), PUE/PPD, IVA/IEPS transfers, no retentions;
the mapper rejects incomplete or unsupported data. No SAT verification,
payment posting, ERP integration or model service is included.

Review means a professional verifies the source and evidence, accounts, tax
treatment, payment status, duplicates beyond the local batch and ERP import
format. Balance alone is not fiscal validation. A future Apify Actor could
perform PDF/OCR extraction and emit the same JSON contract before mapping;
no Actor is included.
