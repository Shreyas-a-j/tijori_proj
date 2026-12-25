"""Synthetic sensitive fixtures ("canaries") for the leak tests.

Every value in this module is fake and is built in memory at import time.
Secret-looking strings are joined from short parts so that the repository never
contains a string that looks like a live credential. Values are obviously
synthetic by construction (sequence letters, zeros, `example.invalid`).

Nothing here writes to disk. The module also holds the scanner that the leak
tests use to look for these values inside logs, audit rows, HTTP bodies and raw
database bytes.

The scanner is case-sensitive on purpose: a masked value stays masked, so a hit
on any variant is a real leak.
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from typing import Final

# --- Verhoeff -----------------------------------------------------------------
# The Aadhaar checksum. A 12-digit Aadhaar number passes when the Verhoeff check
# over all digits is 0.

_D: Final = (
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

_P: Final = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)

_INV: Final = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


def verhoeff_check_digit(digits: str) -> str:
    """Return the Verhoeff check digit that completes `digits`."""
    if not digits or not digits.isdigit():
        raise ValueError("digits must be a non-empty string of digits")
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _D[c][_P[(i + 1) % 8][int(ch)]]
    return str(_INV[c])


def verhoeff_valid(number: str) -> bool:
    """True when `number` passes the Verhoeff check over all of its digits."""
    if not number or not number.isdigit():
        return False
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


# --- fixtures -----------------------------------------------------------------

_AADHAAR_BASE: Final = "2345" + "6789" + "012"  # 11 digits, first digit 2-9
CANARY_AADHAAR: Final = _AADHAAR_BASE + verhoeff_check_digit(_AADHAAR_BASE)

CANARY_PAN: Final = "MNOPQ" + "2345" + "R"
CANARY_IN_MOBILE: Final = "+91" + " " + "90000" + " " + "00001"
CANARY_EMAIL: Final = "leak" + "." + "canary" + "@" + "example" + "." + "invalid"

# Secrets are concatenated so no secret-shaped literal lands in the repo.
CANARY_GITHUB_TOKEN: Final = "gh" + "p" + "_" + ("a1B2c3D4e5F6g7H8i9J0" * 2)
CANARY_OPENAI_KEY: Final = (
    "sk" + "-" + "proj" + "-" + "Tijori" + "Leak" + "Canary" + "0000" + "abcd"
)
CANARY_AWS_SECRET_KEY: Final = (
    "tIj0r1" + "FaKe" + "S3cr3t" + "K3y" + "Q9zX" + "vB7n" + "M2pL" + "rT5w" + "Y8kH" + "0"
)

_PEM_LABEL: Final = "PRIVATE" + " KEY"


def _pem_body_lines() -> tuple[str, ...]:
    seed = ("tijori-lite synthetic pem body, not a key. " * 8).encode("ascii")
    blob = base64.b64encode(seed).decode("ascii")
    return tuple(blob[i : i + 64] for i in range(0, min(len(blob), 256), 64))


CANARY_PEM_PRIVATE_KEY: Final = (
    "-----BEGIN RSA " + _PEM_LABEL + "-----\n"
    + "\n".join(_pem_body_lines())
    + "\n-----END RSA " + _PEM_LABEL + "-----\n"
)


@dataclass(frozen=True, slots=True)
class Canary:
    """One synthetic sensitive value.

    `variants` holds other spellings of the same value (for example the spaced
    Aadhaar form). `compact_ok` allows a hit on the value with all punctuation
    and spaces removed, which catches a leak that reformats the value.
    """

    name: str
    entity_type: str
    value: str
    variants: tuple[str, ...] = ()
    compact_ok: bool = True


def _grouped(value: str, size: int = 4) -> str:
    return " ".join(value[i : i + size] for i in range(0, len(value), size))


CANARIES: Final[tuple[Canary, ...]] = (
    Canary(
        "aadhaar",
        "AADHAAR",
        CANARY_AADHAAR,
        variants=(_grouped(CANARY_AADHAAR), f"{CANARY_AADHAAR[:4]}-{CANARY_AADHAAR[4:8]}-{CANARY_AADHAAR[8:]}"),
    ),
    Canary("pan", "PAN", CANARY_PAN),
    Canary(
        "github_token",
        "GITHUB_TOKEN",
        CANARY_GITHUB_TOKEN,
    ),
    Canary("openai_key", "OPENAI_KEY", CANARY_OPENAI_KEY),
    Canary("aws_secret_key", "AWS_SECRET_KEY", CANARY_AWS_SECRET_KEY, compact_ok=False),
    Canary("pem_private_key", "PEM_PRIVATE_KEY", CANARY_PEM_PRIVATE_KEY, compact_ok=False),
    Canary(
        "in_mobile",
        "IN_MOBILE",
        CANARY_IN_MOBILE,
        variants=("9000000001", "+919000000001"),
    ),
    Canary("email", "EMAIL", CANARY_EMAIL),
)

CANARY_BY_NAME: Final[dict[str, Canary]] = {c.name: c for c in CANARIES}


def canary_values() -> tuple[str, ...]:
    """Every canary value and variant, as plain strings."""
    out: list[str] = []
    for c in CANARIES:
        out.append(c.value)
        out.extend(c.variants)
    return tuple(out)


def canary_entity_types() -> tuple[str, ...]:
    """The canonical entity type for each canary, in fixture order."""
    return tuple(c.entity_type for c in CANARIES)


def sample_request_text(*, include: tuple[str, ...] | None = None) -> str:
    """A request body that contains every canary, or only the named ones."""
    chosen = {c.name: c for c in CANARIES} if include is None else {
        name: CANARY_BY_NAME[name] for name in include
    }
    lines = ["Customer ticket from the synthetic leak corpus."]
    for name, c in chosen.items():
        lines.append(f"{name} = {c.value}")
    return "\n".join(lines) + "\n"


# --- scanner ------------------------------------------------------------------

_STRIP: Final = re.compile(r"[^A-Za-z0-9]")


def _compact(text: str) -> str:
    return _STRIP.sub("", text)


def _as_text(blob: str | bytes | bytearray | memoryview) -> str:
    if isinstance(blob, str):
        return blob
    if isinstance(blob, (bytes, bytearray, memoryview)):
        return bytes(blob).decode("utf-8", "replace")
    raise TypeError("blob must be str or bytes-like")


def find_canaries(blob: str | bytes | bytearray | memoryview) -> list[str]:
    """Return the names of all canaries that appear in `blob`.

    Empty list means the artifact is clean. Names only: the caller learns what
    leaked, not the value.
    """
    text = _as_text(blob)
    compact = _compact(text)
    hits: list[str] = []
    for c in CANARIES:
        if c.value and c.value in text:
            hits.append(c.name)
            continue
        if any(v and v in text for v in c.variants):
            hits.append(c.name)
            continue
        if c.compact_ok:
            needle = _compact(c.value)
            if needle and needle in compact:
                hits.append(c.name)
    return hits


def assert_no_canaries(
    blob: str | bytes | bytearray | memoryview, where: str = "artifact"
) -> None:
    """Fail with the canary names (never the values) if `blob` leaks."""
    names = find_canaries(blob)
    if names:
        raise AssertionError(
            f"canary leak in {where}: {', '.join(sorted(names))} "
            f"({len(names)} of {len(CANARIES)} canaries found)"
        )
