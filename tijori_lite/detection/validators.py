"""Structural validators that confirm a regex candidate.

Each validator is a pure function that takes a candidate string and returns
whether it is structurally valid. Validators never raise on bad input and never
log or embed the candidate value in any error.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable

# Verhoeff dihedral D5, permutation and inverse tables (published constants).
_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)
_VERHOEFF_INV = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)

_PAN_ENTITY_CODES = frozenset("ABCFGHLJPTK")
_PAN_RE = re.compile(r"[A-Z]{5}[0-9]{4}[A-Z]")

_GSTIN_CHARSET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GSTIN_STATE_CODES = frozenset({f"{n:02d}" for n in range(1, 39)} | {"97", "99"})
_GSTIN_ENTITY_CHARS = frozenset("123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")

_IFSC_RE = re.compile(r"[A-Z]{4}0[A-Z0-9]{6}")
_UPI_LOCAL_RE = re.compile(r"[A-Za-z0-9._-]{2,64}")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")

# Common UPI PSP handles. Callers can override this per-call.
DEFAULT_UPI_PROVIDERS = frozenset(
    {
        "okaxis",
        "okhdfcbank",
        "okicici",
        "oksbi",
        "ybl",
        "paytm",
        "upi",
        "ibl",
        "axl",
        "apl",
        "airtel",
        "sbi",
        "freecharge",
        "jupiteraxis",
        "naviaxis",
        "yesg",
        "yesbank",
        "idfcbank",
        "indus",
        "federal",
        "kotak",
        "hsbc",
        "barodampay",
        "pthdfc",
        "ptaxis",
        "ptsbi",
        "pnb",
        "cnrb",
    }
)


_AADHAAR_SEPARATOR_RE = re.compile(r"[\s\-\u2013\u2014]+")


def verhoeff_valid(s: str) -> bool:
    """Return True if ``s`` (digits, optional separators) passes Verhoeff."""
    digits = _AADHAAR_SEPARATOR_RE.sub("", s)
    if not digits or not digits.isascii() or not digits.isdigit():
        return False

    checksum = 0
    for i, ch in enumerate(reversed(digits)):
        checksum = _VERHOEFF_D[checksum][_VERHOEFF_P[i % 8][int(ch)]]
    return checksum == 0


def aadhaar_valid(s: str) -> bool:
    """Validate a 12-digit Aadhaar number using shape and the Verhoeff checksum."""
    digits = _AADHAAR_SEPARATOR_RE.sub("", s)
    if len(digits) != 12 or not digits.isascii() or not digits.isdigit():
        return False
    if digits[0] not in "23456789":
        return False
    return verhoeff_valid(digits)


def pan_valid(s: str) -> bool:
    """Validate a 10-character PAN, including the 4th-letter entity code.

    OCR/layout sometimes separates PAN groups with spaces or hyphens. Those
    separators are ignored for validation; the stored offsets still cover the
    rendered span.
    """
    upper = re.sub(r"[ \t\u00a0\-]+", "", s).upper()
    if not _PAN_RE.fullmatch(upper):
        return False
    return upper[3] in _PAN_ENTITY_CODES


def _gstin_check_char(first14: str) -> str:
    factor = 1
    total = 0
    for ch in first14:
        code = _GSTIN_CHARSET.index(ch) * factor
        total += code // 36 + code % 36
        factor = 2 if factor == 1 else 1
    return _GSTIN_CHARSET[(36 - total % 36) % 36]


def gstin_valid(s: str) -> bool:
    """Validate a 15-character GSTIN (state code, embedded PAN, mod-36 checksum)."""
    if len(s) != 15 or s != s.upper():
        return False
    if s[:2] not in _GSTIN_STATE_CODES:
        return False
    if not pan_valid(s[2:12]):
        return False
    if s[12] not in _GSTIN_ENTITY_CHARS:
        return False
    if s[13] != "Z":
        return False
    if s[14] not in _GSTIN_CHARSET:
        return False
    return _gstin_check_char(s[:14]) == s[14]


def ifsc_valid(s: str) -> bool:
    """Validate the 11-character IFSC shape."""
    return bool(_IFSC_RE.fullmatch(s))


def upi_valid(s: str, providers: frozenset[str] | set[str] | None = None) -> bool:
    """Validate ``handle@provider`` against a configurable PSP allow-list."""
    allowed = DEFAULT_UPI_PROVIDERS if providers is None else frozenset(p.lower() for p in providers)
    if s.count("@") != 1:
        return False

    local, provider = s.split("@")
    if not _UPI_LOCAL_RE.fullmatch(local):
        return False
    if local.startswith(".") or local.endswith(".") or ".." in local:
        return False
    return provider.lower() in allowed


def in_mobile_valid(s: str) -> bool:
    """Validate an Indian mobile number after stripping an optional prefix."""
    compact = s.strip().replace(" ", "").replace("-", "")
    if compact.startswith("+"):
        compact = compact[1:]
    if len(compact) == 12 and compact.startswith("91"):
        compact = compact[2:]
    elif len(compact) == 11 and compact.startswith("0"):
        compact = compact[1:]

    if len(compact) != 10 or not compact.isascii() or not compact.isdigit():
        return False
    return compact[0] in "6789"


def email_valid(s: str) -> bool:
    """Pragmatic email shape check used to keep EMAIL separate from UPI_ID."""
    if not _EMAIL_RE.fullmatch(s):
        return False
    local, _, _domain = s.rpartition("@")
    if len(local) > 64:
        return False
    return not (local.startswith(".") or local.endswith(".") or ".." in local)


def jwt_valid(s: str) -> bool:
    """Validate a JWT whose header segment decodes to a JSON object."""
    parts = s.split(".")
    if len(parts) != 3:
        return False
    header, payload, signature = parts
    if not header or not payload or not signature:
        return False
    if not header.startswith("eyJ"):
        return False

    try:
        padded = header + "=" * (-len(header) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed = json.loads(decoded)
    except Exception:
        return False
    return isinstance(parsed, dict)


VALIDATORS: dict[str, Callable[[str], bool]] = {
    "AADHAAR": aadhaar_valid,
    "PAN": pan_valid,
    "GSTIN": gstin_valid,
    "IFSC": ifsc_valid,
    "UPI_ID": upi_valid,
    "IN_MOBILE": in_mobile_valid,
    "EMAIL": email_valid,
    "JWT": jwt_valid,
}
