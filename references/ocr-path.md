# External OCR path for scanned PDFs

The optional text-PDF helper is not OCR. When it reports a likely scan,
preserve the original and perform OCR outside this skill:

1. Render each page at approximately 300 dpi.
2. Clean up rotation, skew, contrast and noise on copies; retain page order.
   A `scan_preprocess.py`-style helper is a possible external implementation;
   no such helper or OpenCV binary is supplied here.
3. Run a separately installed Tesseract with Spanish and English language data
   (`spa+eng`). Check language availability and image quality.
4. Extract and normalize actual facts into the same
   [versioned contract](../schemas/invoice-extraction-1.0.0.schema.json).
   Do not paste OCR text as if it were verified facts. Keep unknowns null,
   retain page/text evidence for each identified value, and manually review
   ambiguous digits, currency, document type, tax totals and retentions.
5. Record confidence only when supplied by the OCR provider; scores differ by
   engine and are not calibrated accounting guarantees. Validate against the
   schema with format checking, then use the mapper only if its accounting
   prerequisites are satisfied.

Documents and evidence may contain sensitive information. Apply appropriate
local access, retention and deletion controls; do not upload them to a service
without authorization. No OCR engine, binaries or OCR dependencies are
packaged with this skill.
