"""Generate synthetic sample documents for testing the Tijori Lite UI.

All identifiers and secrets are fake test fixtures. Never put real data here.
Run from the repository root:

    python scripts/generate_synthetic_samples.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from tijori_lite.documents import build_docx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "samples" / "synthetic"

FAKE_PAN = "ABCPE1234F"
FAKE_AADHAAR = "2345 6789 0124"
FAKE_MOBILE = "0 91416 76880"
FAKE_EMAIL = "contact998@mail.example.net"
FAKE_UPI = "nh_fj62uzn@airtel"
FAKE_IFSC = "GQSX01GB1R6"
FAKE_GSTIN = "09QPAPB3190YCZG"
FAKE_AWS_ACCESS = "ASIAFAKEKEY000000000"
FAKE_AWS_SECRET = "Ab0/Ab0/Ab0/Ab0/Ab0/Ab0/Ab0/Ab0/Ab0/Ab0/"
FAKE_GITHUB = "gho_0123456789abcdef0123456789ABCDEFghij"
FAKE_OPENAI = "sk-proj-A1b2C3d4E5A1b2C3d4E5A1b2C3d4E5"
FAKE_ANTHROPIC = "sk-ant-Aa1Bb2Cc3Dd4Aa1Bb2Cc3Dd4Aa1Bb2"
FAKE_JWT = (
    "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiJ1c2VyMjU2OSIsImlhdCI6MTU0MzY4NDc2fQ."
    "c2lnbmF0dXJlZmFrZXNpZ25hdHVyZWZha2VzaWc"
)
FAKE_PEM = (
    "-----BEGIN RSA PRIVATE KEY-----\n"
    "MIIEfakefakefakefakefake\n"
    "ZmFrZWZha2VibG9ja2JvZHk=\n"
    "-----END RSA PRIVATE KEY-----"
)


def _write(name: str, content: str) -> None:
    (OUT / name).write_text(content, encoding="utf-8")


def _convert(src: Path, to_ext: str, outdir: Path) -> Path | None:
    tool = shutil.which("soffice") or shutil.which("libreoffice")
    if not tool:
        return None
    profile = outdir / "lo-profile"
    proc = subprocess.run(
        [
            tool,
            f"-env:UserInstallation=file://{profile}",
            "--headless",
            "--convert-to",
            to_ext,
            "--outdir",
            str(outdir),
            str(src),
        ],
        capture_output=True,
        timeout=90,
        check=False,
    )
    result = outdir / (src.stem + "." + to_ext)
    if proc.returncode != 0 or not result.exists():
        return None
    return result


def _render_image(pdf: Path, outdir: Path, stem: str, kind: str) -> Path | None:
    tool = shutil.which("pdftoppm")
    if not tool:
        return None
    flag = "-png" if kind == "png" else "-jpeg"
    prefix = outdir / stem
    proc = subprocess.run(
        [tool, flag, "-r", "150", "-f", "1", "-l", "1", str(pdf), str(prefix)],
        capture_output=True,
        timeout=60,
        check=False,
    )
    if proc.returncode != 0:
        return None
    matches = sorted(outdir.glob(stem + "-*.png")) + sorted(outdir.glob(stem + "-*.jpg"))
    return matches[0] if matches else None


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    _write(
        "customer_onboarding.txt",
        f"""Customer onboarding form (SYNTHETIC TEST DATA)

Name: Test Customer
PAN: {FAKE_PAN}
Aadhaar: {FAKE_AADHAAR}
Mobile: {FAKE_MOBILE}
Email: {FAKE_EMAIL}
UPI: {FAKE_UPI}
IFSC: {FAKE_IFSC}
GSTIN: {FAKE_GSTIN}

Note: This is fake sample data for a masking demo. The email is allowed by the
default policy; the other identifiers are masked before an upstream model sees
this text.
""",
    )

    _write(
        "incident_notes.md",
        f"""# Incident notes (SYNTHETIC TEST DATA)

These values are fake test fixtures. The default policy blocks secret types.

- AWS access key id: `{FAKE_AWS_ACCESS}`
- AWS secret access key: `aws_secret_access_key = {FAKE_AWS_SECRET}`
- GitHub token: `{FAKE_GITHUB}`
- OpenAI key: `{FAKE_OPENAI}`
- Anthropic key: `{FAKE_ANTHROPIC}`
- JWT: `{FAKE_JWT}`
""",
    )

    _write(
        "blocked_private_key.txt",
        f"""Synthetic private key fixture (fake test data only):

{FAKE_PEM}

This file should be marked blocked by the default policy.
""",
    )

    (OUT / "upload_form.docx").write_bytes(
        build_docx(
            "Customer upload form (synthetic)",
            f"Name: Test Customer\nPAN: {FAKE_PAN}\n"
            f"Aadhaar: {FAKE_AADHAAR}\nEmail: {FAKE_EMAIL}\n"
            "All values are fake fixtures.",
        )
    )

    with tempfile.TemporaryDirectory(prefix="tijori-samples-") as tmp_name:
        tmp = Path(tmp_name)
        pdf_source = tmp / "bank_verification.txt"
        pdf_source.write_text(
            f"Bank verification letter (synthetic test data)\n"
            f"PAN: {FAKE_PAN}\nAadhaar: {FAKE_AADHAAR}\n"
            f"IFSC: {FAKE_IFSC}\nAccount holder: Test Customer\n",
            encoding="utf-8",
        )
        pdf = _convert(pdf_source, "pdf", tmp)
        if pdf is not None:
            shutil.copyfile(pdf, OUT / "bank_verification.pdf")

        ocr_source = tmp / "scanned_letter.txt"
        ocr_source.write_text(
            f"Scanned KYC letter (synthetic)\nPAN {FAKE_PAN}\nMobile {FAKE_MOBILE}\n",
            encoding="utf-8",
        )
        ocr_pdf = _convert(ocr_source, "pdf", tmp)
        if ocr_pdf is not None:
            for kind in ("png", "jpg"):
                image = _render_image(ocr_pdf, tmp, f"scanned_letter_{kind}", kind)
                if image is not None:
                    target = OUT / ("scanned_letter." + ("png" if kind == "png" else "jpg"))
                    shutil.copyfile(image, target)

    rows = [
        {"id": "SYN-001", "text": f"Customer PAN is {FAKE_PAN}.", "expect": ["PAN"]},
        {"id": "SYN-002", "text": f"Aadhaar {FAKE_AADHAAR} needs masking.", "expect": ["AADHAAR"]},
        {"id": "SYN-003", "text": f"Call {FAKE_MOBILE} or email {FAKE_EMAIL}.", "expect": ["IN_MOBILE", "EMAIL"]},
        {"id": "SYN-004", "text": f"Pay via {FAKE_UPI}; IFSC {FAKE_IFSC}.", "expect": ["UPI_ID", "IFSC"]},
        {"id": "SYN-005", "text": f"GSTIN {FAKE_GSTIN} on invoice.", "expect": ["GSTIN"]},
        {"id": "SYN-006", "text": f"aws key {FAKE_AWS_ACCESS} is fake.", "expect": ["AWS_ACCESS_KEY"]},
        {"id": "SYN-007", "text": f"github token {FAKE_GITHUB} is fake.", "expect": ["GITHUB_TOKEN"]},
        {"id": "SYN-008", "text": f"openai key {FAKE_OPENAI} is fake.", "expect": ["OPENAI_KEY"]},
        {"id": "SYN-009", "text": f"jwt {FAKE_JWT} is fake.", "expect": ["JWT"]},
        {"id": "SYN-010", "text": "Summarise the quarterly report in three bullets.", "expect": []},
    ]
    (OUT / "records.jsonl").write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8"
    )

    _write(
        "README.md",
        """# Synthetic sample documents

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
""",
    )

    print(f"Wrote synthetic samples to {OUT}")
    for path in sorted(OUT.iterdir()):
        print(f"  {path.name} ({path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
