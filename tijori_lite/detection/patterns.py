"""Regex building blocks for rule-based detection.

Patterns are intentionally permissive enough to find candidates inside prose,
JSON and code blocks; structural validators in ``validators.py`` decide whether
a candidate is a real finding. Matched text is never stored by this module.
"""

from __future__ import annotations

import re

from tijori_lite.detection.validators import DEFAULT_UPI_PROVIDERS

_AADHAAR_SEP = r"[ \t\u00a0\-\u2013\u2014\r\n]{0,6}"

AADHAAR = re.compile(
    rf"(?<!\d)(?<!\d[ \t\u00a0\-\u2013\u2014])[2-9][0-9]{{3}}{_AADHAAR_SEP}"
    rf"[0-9]{{4}}{_AADHAAR_SEP}[0-9]{{4}}(?![ \t\u00a0\-\u2013\u2014]{{0,6}}[0-9])"
)

_PAN_SEP = r"[ \t\u00a0\-]{0,2}"

PAN = re.compile(
    rf"(?<![A-Za-z0-9])[A-Za-z]{{5}}{_PAN_SEP}[0-9]{{4}}{_PAN_SEP}[A-Za-z](?![A-Za-z0-9])"
)

GSTIN = re.compile(
    r"(?<![A-Z0-9])[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z](?![A-Z0-9])"
)

IFSC = re.compile(r"(?<![A-Z0-9])[A-Z]{4}0[A-Z0-9]{6}(?![A-Z0-9])")


def _build_upi_pattern(providers: frozenset[str] | set[str]) -> re.Pattern[str]:
    alternation = "|".join(re.escape(p) for p in sorted(providers, key=len, reverse=True))
    return re.compile(
        rf"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._-]{{2,64}}@(?:{alternation})"
        rf"(?![A-Za-z0-9_-])(?!\.[A-Za-z])",
        re.IGNORECASE,
    )


UPI_ID = _build_upi_pattern(DEFAULT_UPI_PROVIDERS)

IN_MOBILE = re.compile(
    r"(?<!\d)(?:"
    r"\+(?:91[ -]?)?[6-9][0-9]{4}[ -]?[0-9]{5}"
    r"|91[ -][6-9][0-9]{4}[ -]?[0-9]{5}"
    r"|0[ -]?[6-9][0-9]{4}[ -]?[0-9]{5}"
    r"|[6-9][0-9]{4}[ -]?[0-9]{5}"
    r")(?!\d)"
)

EMAIL = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+"
    r"(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![A-Za-z0-9-])"
)

AWS_ACCESS_KEY = re.compile(
    r"(?<![A-Za-z0-9])(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA|ANVA)[A-Z0-9]{16}(?![A-Za-z0-9])"
)

AWS_SECRET_KEY = re.compile(
    r"(?<![A-Za-z0-9/+=])[A-Za-z0-9/+=]{40}(?![A-Za-z0-9/+=])"
)

GITHUB_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{36}"
    r"|github_pat_[A-Za-z0-9_]{82})(?![A-Za-z0-9_])"
)

OPENAI_KEY = re.compile(
    r"(?<![A-Za-z0-9_-])sk-(?!ant-)(?:proj-)?[A-Za-z0-9_-]{20,200}(?![A-Za-z0-9_-])"
)

ANTHROPIC_KEY = re.compile(
    r"(?<![A-Za-z0-9_-])sk-ant-[A-Za-z0-9_-]{20,200}(?![A-Za-z0-9_-])"
)

JWT = re.compile(
    r"(?<![A-Za-z0-9_-])(?<![A-Za-z0-9_-]\.)eyJ[A-Za-z0-9_-]*"
    r"\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"(?![A-Za-z0-9_-])(?!\.[A-Za-z0-9_-])"
)

PEM_PRIVATE_KEY = re.compile(
    r"-----BEGIN (?P<label>[A-Z0-9 ]*)PRIVATE KEY-----"
    r"(?:.*?-----END (?P=label)PRIVATE KEY-----|.*)",
    re.DOTALL,
)

PATTERNS: dict[str, re.Pattern[str]] = {
    "AADHAAR": AADHAAR,
    "PAN": PAN,
    "GSTIN": GSTIN,
    "IFSC": IFSC,
    "UPI_ID": UPI_ID,
    "IN_MOBILE": IN_MOBILE,
    "EMAIL": EMAIL,
    "AWS_ACCESS_KEY": AWS_ACCESS_KEY,
    "AWS_SECRET_KEY": AWS_SECRET_KEY,
    "GITHUB_TOKEN": GITHUB_TOKEN,
    "OPENAI_KEY": OPENAI_KEY,
    "ANTHROPIC_KEY": ANTHROPIC_KEY,
    "JWT": JWT,
    "PEM_PRIVATE_KEY": PEM_PRIVATE_KEY,
}
