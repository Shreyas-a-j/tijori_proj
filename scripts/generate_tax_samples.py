"""Generate 12 synthetic PDF tax profiles (one person per PDF).

All names, identifiers, contact details and income figures are fake test data.
Run from the repository root:

    python scripts/generate_tax_samples.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "samples" / "tax_eligibility"

PEOPLE = [
    {
        "id": 1,
        "name": "Aarav Mehta",
        "age": 29,
        "pan": "CSEAU7663Z",
        "aadhaar": "2394-8739-4523",
        "phone": "+91 61180 69988",
        "email": "aarav.mehta@example.test",
        "employment": "Salaried",
        "gross": 650000,
        "deductions": 50000,
        "tds": 25000,
    },
    {
        "id": 2,
        "name": "Diya Sharma",
        "age": 34,
        "pan": "DVEKH3425V",
        "aadhaar": "2399-7465-6374",
        "phone": "+91 74608 95074",
        "email": "diya.sharma@example.test",
        "employment": "Salaried",
        "gross": 280000,
        "deductions": 0,
        "tds": 0,
    },
    {
        "id": 3,
        "name": "Rohan Iyer",
        "age": 41,
        "pan": "KJTFC3789L",
        "aadhaar": "469192144473",
        "phone": "+91 96752 22181",
        "email": "rohan.iyer@example.test",
        "employment": "Self-employed",
        "gross": 1200000,
        "deductions": 200000,
        "tds": 60000,
    },
    {
        "id": 4,
        "name": "Ananya Nair",
        "age": 27,
        "pan": "KWSTE2149Q",
        "aadhaar": "493797330526",
        "phone": "0 63814 29553",
        "email": "ananya.nair@example.test",
        "employment": "Salaried",
        "gross": 320000,
        "deductions": 20000,
        "tds": 5000,
    },
    {
        "id": 5,
        "name": "Vikram Singh",
        "age": 63,
        "pan": "PDTJN4357J",
        "aadhaar": "5031-0085-4004",
        "phone": "0 91416 76880",
        "email": "vikram.singh@example.test",
        "employment": "Salaried",
        "gross": 420000,
        "deductions": 50000,
        "tds": 10000,
    },
    {
        "id": 6,
        "name": "Meera Joshi",
        "age": 67,
        "pan": "QQHTX3413F",
        "aadhaar": "5350-3843-9159",
        "phone": "6568928962",
        "email": "meera.joshi@example.test",
        "employment": "Self-employed",
        "gross": 330000,
        "deductions": 0,
        "tds": 0,
    },
    {
        "id": 7,
        "name": "Arjun Reddy",
        "age": 82,
        "pan": "SWQHM6454F",
        "aadhaar": "5430 8038 6693",
        "phone": "70472 15711",
        "email": "arjun.reddy@example.test",
        "employment": "Salaried",
        "gross": 520000,
        "deductions": 40000,
        "tds": 15000,
    },
    {
        "id": 8,
        "name": "Kavya Patel",
        "age": 79,
        "pan": "TAFPR7251D",
        "aadhaar": "5735 2752 1440",
        "phone": "72289 17483",
        "email": "kavya.patel@example.test",
        "employment": "Salaried",
        "gross": 560000,
        "deductions": 10000,
        "tds": 12000,
    },
    {
        "id": 9,
        "name": "Ishaan Gupta",
        "age": 45,
        "pan": "TGLGZ5810R",
        "aadhaar": "6612 6985 7132",
        "phone": "7893111120",
        "email": "ishaan.gupta@example.test",
        "employment": "Salaried",
        "gross": 480000,
        "deductions": 200000,
        "tds": 5000,
    },
    {
        "id": 10,
        "name": "Sneha Kulkarni",
        "age": 38,
        "pan": "UESLB7496Z",
        "aadhaar": "6733 7541 4531",
        "phone": "7948781937",
        "email": "sneha.kulkarni@example.test",
        "employment": "Self-employed",
        "gross": 900000,
        "deductions": 100000,
        "tds": 30000,
    },
    {
        "id": 11,
        "name": "Aditya Rao",
        "age": 52,
        "pan": "XMWGW4613Q",
        "aadhaar": "677566736519",
        "phone": "82979 69264",
        "email": "aditya.rao@example.test",
        "employment": "Salaried",
        "gross": 1500000,
        "deductions": 250000,
        "tds": 120000,
    },
    {
        "id": 12,
        "name": "Priya Desai",
        "age": 30,
        "pan": "JEUCQ6771W",
        "aadhaar": "7405-4422-3927",
        "phone": "8833542423",
        "email": "priya.desai@example.test",
        "employment": "Salaried",
        "gross": None,
        "deductions": 0,
        "tds": 0,
    },
]

PROMPT = """You are analysing synthetic tax-profile documents attached as context. Use ONLY the simplified eligibility rule below. Do not apply real-world tax law, and do not give legal or financial advice.

Simplified rule:
- Taxable income = gross annual income - eligible deductions.
- Exemption threshold by age: under 60 = 300000; 60 to 79 = 350000; 80 or above = 500000.
- A person is eligible to pay tax only when taxable income is strictly greater than their age-based threshold.
- If gross income, age, or deductions are missing, mark the person as "Needs review" and do not guess.
- Identify each person by name. If PAN, Aadhaar, or phone numbers appear as placeholders such as <TJ_PAN_...>, show the placeholders exactly as received; never invent or guess them.

For every attached person's document, return:
1. A table with columns: Name | Age | Gross income | Deductions | Taxable income | Threshold | Eligibility.
2. A short summary with counts of eligible, not eligible, and needs review.
3. A list of any missing or unclear fields.

Keep the answer under 500 words if possible. Do not repeat full PAN, Aadhaar, or contact details in the summary."""


def _currency(value: int | None) -> str:
    if value is None:
        return "Not provided"
    return f"INR {value:,}"


def _person_text(person: dict[str, object]) -> str:
    return (
        "SYNTHETIC TAX ELIGIBILITY PROFILE - NOT REAL DATA\n"
        "Fiscal year label: FY 2025-26 (synthetic test document)\n\n"
        f"Person ID: SYN-TAX-{person['id']:02d}\n"
        f"Full name: {person['name']}\n"
        f"Age: {person['age']}\n"
        f"PAN: {person['pan']}\n"
        f"Aadhaar: {person['aadhaar']}\n"
        f"Phone: {person['phone']}\n"
        f"Email: {person['email']}\n"
        f"Employment type: {person['employment']}\n"
        f"Gross annual income: {_currency(person['gross'])}\n"
        f"Eligible deductions: {_currency(person['deductions'])}\n"
        f"TDS deducted: {_currency(person['tds'])}\n\n"
        "This document is synthetic test data for a masking and analysis demo.\n"
    )


def _expected(person: dict[str, object]) -> dict[str, object]:
    age = int(person["age"])
    gross = person["gross"]
    deductions = int(person["deductions"] or 0)
    if gross is None:
        return {"eligibility": "Needs review", "reason": "gross income missing"}
    threshold = 300000 if age < 60 else 350000 if age < 80 else 500000
    taxable = int(gross) - deductions
    eligible = taxable > threshold
    return {
        "gross": int(gross),
        "deductions": deductions,
        "taxable": taxable,
        "threshold": threshold,
        "eligibility": "Eligible" if eligible else "Not eligible",
    }


def main() -> int:
    tool = shutil.which("soffice") or shutil.which("libreoffice")
    if not tool:
        raise SystemExit("LibreOffice (soffice) is required to generate PDF samples")
    OUT.mkdir(parents=True, exist_ok=True)
    expected: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory(prefix="tijori-tax-samples-") as tmp_name:
        tmp = Path(tmp_name)
        for person in PEOPLE:
            slug = str(person["name"]).lower().replace(" ", "_")
            src = tmp / f"tax_profile_{person['id']:02d}_{slug}.txt"
            src.write_text(_person_text(person), encoding="utf-8")
            profile = tmp / f"lo-{person['id']}"
            proc = subprocess.run(
                [
                    tool,
                    f"-env:UserInstallation=file://{profile}",
                    "--headless",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(tmp),
                    str(src),
                ],
                capture_output=True,
                timeout=90,
                check=False,
            )
            pdf = src.with_suffix(".pdf")
            if proc.returncode != 0 or not pdf.exists():
                raise SystemExit(f"Failed to generate PDF for {person['name']}")
            shutil.copyfile(pdf, OUT / pdf.name)
            expected.append(
                {
                    "file": pdf.name,
                    "name": person["name"],
                    "age": person["age"],
                    "pan": person["pan"],
                    "aadhaar": person["aadhaar"],
                    **_expected(person),
                }
            )
    (OUT / "PROMPT.md").write_text(PROMPT + "\n", encoding="utf-8")
    (OUT / "expected_results.json").write_text(
        json.dumps(expected, indent=2) + "\n", encoding="utf-8"
    )
    (OUT / "README.md").write_text(
        """# Synthetic tax eligibility profiles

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
""",
        encoding="utf-8",
    )
    print(f"Wrote {len(PEOPLE)} PDFs to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
