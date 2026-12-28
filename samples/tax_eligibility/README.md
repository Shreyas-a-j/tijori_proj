# Synthetic tax eligibility profiles

12 synthetic PDF documents, one per person, all the same file type (`.pdf`).
Every name, PAN, Aadhaar, phone, email, income and deduction is fake.

Upload all 12 PDFs in one bulk upload at `http://127.0.0.1:8080/`, then paste
the prompt from `PROMPT.md` into the chat. The gateway masks the identifiers
before the model context is sent; the proof panel shows the placeholders.

Expected outcomes under the simplified rule in the prompt:

- Eligible: Aarav Mehta, Rohan Iyer, Vikram Singh, Kavya Patel, Sneha Kulkarni, Aditya Rao (6)
- Not eligible: Diya Sharma, Ananya Nair, Meera Joshi, Arjun Reddy, Ishaan Gupta (5)
- Needs review: Priya Desai — gross annual income missing (1)

The simplified rule is a test fixture, not tax advice or real tax law. See
`expected_results.json` for the per-file arithmetic and `PROMPT.md` for the
prompt to paste into the chat. Regenerate with:

```bash
python scripts/generate_tax_samples.py
```
