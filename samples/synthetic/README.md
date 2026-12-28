# Synthetic sample documents

These files contain fake identifiers and fake secrets for testing bulk upload,
masking, policy blocking, OCR and document export in Tijori Lite.

Upload them from the browser UI at `http://127.0.0.1:8080/`:

- `customer_onboarding.txt` — several maskable identifiers plus an allowed email
- `incident_notes.md` — synthetic secret types that the default policy blocks
- `blocked_private_key.txt` — synthetic PEM fixture that should be blocked
- `upload_form.docx` — DOCX extraction test
- `bank_verification.pdf` — PDF extraction test
- `scanned_letter.png` / `scanned_letter.jpg` — OCR extraction test
- `records.jsonl` — small machine-readable synthetic test list

Regenerate with `python scripts/generate_synthetic_samples.py`.

Every value here is fake and was written only for this demo. Do not add real
personal data or real credentials.
