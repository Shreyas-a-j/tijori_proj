"""Behavioural tests for regex patterns and structural validators.

Covers the Indian identifier entities (AADHAAR, PAN, GSTIN, IFSC, UPI_ID,
IN_MOBILE) plus EMAIL. Every positive test is paired with near-miss negatives
(wrong checksum, wrong length, embedded in a longer token, invalid case).

All values are synthetic. Aadhaar/GSTIN check characters are generated locally
from published algorithm tables so no real identifier is hard-coded.
"""

from __future__ import annotations

import pytest

from tijori_lite.detection.patterns import PATTERNS
from tijori_lite.detection.validators import (
    VALIDATORS,
    gstin_valid,
    in_mobile_valid,
    pan_valid,
    upi_valid,
    verhoeff_valid,
)

# Standard Verhoeff dihedral D5 / permutation / inverse tables (published).
_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8],
    [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2],
    [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0],
    [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5],
    [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]
_INV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]

_GSTIN_CHARSET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _verhoeff_check_digit(base: str) -> str:
    """Return the Verhoeff check digit that makes ``base + digit`` valid."""
    c = 0
    for i, ch in enumerate(reversed(base)):
        c = _D[c][_P[(i + 1) % 8][int(ch)]]
    return str(_INV[c])


def _make_aadhaar(base11: str) -> str:
    assert len(base11) == 11
    assert base11[0] in "23456789"
    return base11 + _verhoeff_check_digit(base11)


def _gstin_check_char(first14: str) -> str:
    factor = 1
    total = 0
    for ch in first14:
        code = _GSTIN_CHARSET.index(ch) * factor
        total += code // 36 + code % 36
        factor = 2 if factor == 1 else 1
    return _GSTIN_CHARSET[(36 - total % 36) % 36]


def _make_gstin(state: str = "27", pan: str = "ABCPE1234F", entity: str = "1") -> str:
    first14 = f"{state}{pan}{entity}Z"
    return first14 + _gstin_check_char(first14)


def _find(entity_type: str, text: str) -> list:
    pattern = PATTERNS[entity_type]
    validator = VALIDATORS[entity_type]
    return [m for m in pattern.finditer(text) if validator(m.group(0))]


# --------------------------------------------------------------------------- AADHAAR


def test_verhoeff_known_vectors() -> None:
    assert verhoeff_valid("2363") is True
    assert verhoeff_valid("2364") is False
    assert verhoeff_valid("") is False
    assert verhoeff_valid("12a45") is False


# Standard Verhoeff permutation table row 3 must be (8, 9, 1, 6, 0, 4, 3, 5, 2, 7).
# These synthetic vectors exercise positions whose checksum depends on that row,
# including the leading digit (index 11 from the right) for 8 and 9.
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("800000000008", True),
        ("900000000002", True),
        ("712345678908", True),
        ("234567898127", True),
        ("234567890826", True),
        ("800000000009", False),
        ("900000000003", False),
    ],
)
def test_verhoeff_reference_vectors_cover_row_three(value: str, expected: bool) -> None:
    assert verhoeff_valid(value) is expected


@pytest.mark.parametrize(
    "rendered",
    [
        "8000 0000 0008",
        "8000  0000  0008",
        "8000\t0000\t0008",
        "8000\n0000\n0008",
        "8000\u00a00000\u00a00008",
        "8000-0000-0008",
        "9000 0000 0002",
        "900000000002",
    ],
)
def test_aadhaar_accepts_separator_variants(rendered: str) -> None:
    findings = _find("AADHAAR", f"mera aadhaar {rendered} hai")
    assert len(findings) == 1
    assert findings[0].group(0) == rendered


@pytest.mark.parametrize(
    "format_digits",
    [
        lambda d: d,
        lambda d: f"{d[:4]} {d[4:8]} {d[8:]}",
        lambda d: f"{d[:4]}-{d[4:8]}-{d[8:]}",
    ],
)
def test_aadhaar_positive_variants(format_digits) -> None:
    digits = _make_aadhaar("23456789012")
    rendered = format_digits(digits)
    text = f"mera aadhaar {rendered} hai"

    findings = _find("AADHAAR", text)

    assert len(findings) == 1
    match = findings[0]
    assert text[match.start() : match.end()] == rendered


def test_aadhaar_wrong_checksum_produces_no_finding() -> None:
    digits = _make_aadhaar("23456789012")
    bad = digits[:-1] + str((int(digits[-1]) + 1) % 10)

    assert verhoeff_valid(bad) is False
    assert _find("AADHAAR", f"aadhaar {bad}") == []


def test_aadhaar_first_digit_must_be_two_to_nine() -> None:
    base = "12345678901"
    digits = base + _verhoeff_check_digit(base)

    assert verhoeff_valid(digits) is True
    assert _find("AADHAAR", digits) == []


def test_aadhaar_wrong_length_and_embedded_longer_number() -> None:
    digits = _make_aadhaar("23456789012")

    assert _find("AADHAAR", digits[:-1]) == []
    assert _find("AADHAAR", digits + "0") == []
    assert _find("AADHAAR", "9" + digits + "9") == []
    grouped = f"{digits[:4]} {digits[4:8]} {digits[8:]}"
    assert _find("AADHAAR", f"{grouped} 9") == []


def test_aadhaar_inside_json_and_code_block() -> None:
    digits = _make_aadhaar("23456789012")
    grouped = f"{digits[:4]} {digits[4:8]} {digits[8:]}"

    json_text = f'{{"aadhaar": "{digits}"}}'
    assert len(_find("AADHAAR", json_text)) == 1

    code_text = f'```json\n{{"uidai": "{grouped}"}}\n```'
    matches = _find("AADHAAR", code_text)
    assert len(matches) == 1
    assert code_text[matches[0].start() : matches[0].end()] == grouped


# --------------------------------------------------------------------------- PAN


@pytest.mark.parametrize(
    "pan",
    [
        "ABCPE1234F",
        "abcpe1234f",
        "AbCpE1234f",
        "ABCPE 1234 F",
        "ABCPE  1234  F",
        "ABCPE\t1234\tF",
        "ABCPE-1234-F",
    ],
)
def test_pan_positive_and_case_insensitive(pan: str) -> None:
    text = f"mera PAN {pan} hai"
    findings = _find("PAN", text)

    assert len(findings) == 1
    assert text[findings[0].start() : findings[0].end()] == pan
    assert pan_valid(pan) is True


@pytest.mark.parametrize("pan", ["ABCDE1234F", "ABCQE1234F", "ABCZE1234F"])
def test_pan_invalid_entity_type_code(pan: str) -> None:
    assert pan_valid(pan) is False
    assert _find("PAN", f"PAN {pan}") == []


def test_pan_wrong_length_and_embedded_in_longer_token() -> None:
    assert _find("PAN", "ABCPE1234") == []
    assert _find("PAN", "ABCPE1234FF") == []
    assert _find("PAN", "XABCPE1234FY") == []


def test_pan_inside_json_and_code_block() -> None:
    pan = "ABCPE1234F"
    assert len(_find("PAN", f'{{"pan": "{pan}"}}')) == 1
    assert len(_find("PAN", f"```\nPAN={pan}\n```")) == 1


# --------------------------------------------------------------------------- GSTIN


def test_gstin_positive_and_no_inner_pan_hit() -> None:
    gstin = _make_gstin()
    assert gstin_valid(gstin) is True

    text = f"GSTIN {gstin} mila"
    findings = _find("GSTIN", text)
    assert len(findings) == 1
    assert text[findings[0].start() : findings[0].end()] == gstin

    # The PAN-looking slice sits between alphanumerics, so it is not a PAN hit.
    assert _find("PAN", gstin) == []


def test_gstin_wrong_checksum() -> None:
    gstin = _make_gstin()
    bad_char = _GSTIN_CHARSET[(_GSTIN_CHARSET.index(gstin[-1]) + 1) % 36]
    bad = gstin[:-1] + bad_char

    assert gstin_valid(bad) is False
    assert _find("GSTIN", bad) == []


@pytest.mark.parametrize("state", ["00", "39", "96", "98"])
def test_gstin_invalid_state_code(state: str) -> None:
    gstin = _make_gstin(state=state)

    assert gstin_valid(gstin) is False
    assert _find("GSTIN", gstin) == []


def test_gstin_lowercase_is_rejected() -> None:
    gstin = _make_gstin()

    assert gstin_valid(gstin.lower()) is False
    assert _find("GSTIN", gstin.lower()) == []


def test_gstin_wrong_length_and_embedded() -> None:
    gstin = _make_gstin()

    assert _find("GSTIN", gstin[:-1]) == []
    assert _find("GSTIN", gstin + "0") == []
    assert _find("GSTIN", "X" + gstin + "Y") == []


def test_gstin_hinglish_and_json() -> None:
    gstin = _make_gstin()
    assert len(_find("GSTIN", f"gst no {gstin} hai")) == 1
    assert len(_find("GSTIN", f'{{"gstin": "{gstin}"}}')) == 1


# --------------------------------------------------------------------------- IFSC


@pytest.mark.parametrize("code", ["HDFC0001234", "SBIN0ABC123", "ICIC0000001"])
def test_ifsc_positive(code: str) -> None:
    text = f"IFSC code {code} hai"
    findings = _find("IFSC", text)

    assert len(findings) == 1
    assert text[findings[0].start() : findings[0].end()] == code


@pytest.mark.parametrize(
    "bad",
    ["HDFC1001234", "HDF0001234", "HDFC000123", "HDFC00012345", "hdfc0001234"],
)
def test_ifsc_invalid_shape(bad: str) -> None:
    assert _find("IFSC", bad) == []


def test_ifsc_inside_json_and_code_block() -> None:
    code = "HDFC0001234"
    assert len(_find("IFSC", f'{{"ifsc": "{code}"}}')) == 1
    assert len(_find("IFSC", f"```\nifsc_code = '{code}'\n```")) == 1


# --------------------------------------------------------------------------- UPI_ID


@pytest.mark.parametrize(
    "handle",
    [
        "shashidhar@okaxis",
        "first.last@ybl",
        "user_123@paytm",
        "Name@OKAXIS",
    ],
)
def test_upi_positive(handle: str) -> None:
    text = f"mera UPI id {handle} hai"
    findings = _find("UPI_ID", text)

    assert len(findings) == 1
    assert text[findings[0].start() : findings[0].end()] == handle


def test_plain_email_is_not_a_upi_id() -> None:
    text = "contact name@gmail.com today"

    assert _find("UPI_ID", text) == []
    assert len(_find("EMAIL", text)) == 1


@pytest.mark.parametrize("candidate", ["name@randombank", "name@upi.com", "name@okaxis-bank"])
def test_upi_near_misses(candidate: str) -> None:
    assert _find("UPI_ID", candidate) == []


def test_upi_allowlist_is_configurable() -> None:
    assert upi_valid("alice@mycustom", providers={"mycustom"}) is True
    assert upi_valid("alice@mycustom") is False


def test_upi_inside_json_and_code_block() -> None:
    handle = "shashidhar@okaxis"
    assert len(_find("UPI_ID", f'{{"vpa": "{handle}"}}')) == 1
    assert len(_find("UPI_ID", f"```\nupi = '{handle}'\n```")) == 1


# --------------------------------------------------------------------------- IN_MOBILE


@pytest.mark.parametrize(
    "raw",
    [
        "9876543210",
        "+91 98765 43210",
        "+919876543210",
        "91-98765-43210",
        "0 98765 43210",
        "98765 43210",
    ],
)
def test_mobile_positive(raw: str) -> None:
    text = f"mera number {raw} hai"
    findings = _find("IN_MOBILE", text)

    assert len(findings) == 1
    assert text[findings[0].start() : findings[0].end()] == raw


@pytest.mark.parametrize(
    "raw",
    [
        "5876543210",
        "987654321",
        "98765432101",
        "12349876543210",
    ],
)
def test_mobile_near_misses(raw: str) -> None:
    assert _find("IN_MOBILE", raw) == []


@pytest.mark.parametrize("base", ["23456789012", "91234567890", "98765432109"])
def test_mobile_does_not_fire_inside_aadhaar(base: str) -> None:
    digits = _make_aadhaar(base)
    assert verhoeff_valid(digits) is True

    assert _find("AADHAAR", f"aadhaar {digits}") != []
    assert _find("IN_MOBILE", f"aadhaar {digits}") == []

    grouped = f"{digits[:4]} {digits[4:8]} {digits[8:]}"
    assert _find("IN_MOBILE", f"aadhaar {grouped}") == []


def test_mobile_validator_accepts_stripped_forms() -> None:
    assert in_mobile_valid("+91 98765-43210") is True
    assert in_mobile_valid("09876543210") is True
    assert in_mobile_valid("5876543210") is False


def test_mobile_inside_json_and_code_block() -> None:
    number = "98765 43210"
    assert len(_find("IN_MOBILE", f'{{"phone": "{number}"}}')) == 1
    assert len(_find("IN_MOBILE", f"```\nphone = '{number}'\n```")) == 1


# --------------------------------------------------------------------------- EMAIL


@pytest.mark.parametrize(
    "email",
    ["name@gmail.com", "first.last+tag@example.co.in", "UPPER@Example.COM"],
)
def test_email_positive(email: str) -> None:
    text = f"mail me at {email} please"
    findings = _find("EMAIL", text)

    assert len(findings) == 1
    assert text[findings[0].start() : findings[0].end()] == email


@pytest.mark.parametrize("bad", ["not-an-email", "name@upi", "name@host.c"])
def test_email_near_misses(bad: str) -> None:
    assert _find("EMAIL", bad) == []


# --------------------------------------------------------------------------- offsets


def test_offsets_point_into_original_text_only() -> None:
    text = "x ABCPE1234F y"
    findings = _find("PAN", text)

    assert len(findings) == 1
    match = findings[0]
    assert (match.start(), match.end()) == (2, 12)
    assert text[match.start() : match.end()] == "ABCPE1234F"
