"""Generate the deterministic labelled corpus used by P4's evaluation.

All values are synthetic and produced from a fixed seed. The JSONL labels store
only entity type and character offsets; matched values are never stored in the
label objects.
"""

from __future__ import annotations

import argparse
import base64
import json
import random
from collections.abc import Callable
from pathlib import Path

DEFAULT_SEED = 20261211
OUTPUT_PATH = Path(__file__).resolve().parent / "fixtures" / "synthetic_samples.jsonl"

ENTITY_TYPES = (
    "AADHAAR",
    "PAN",
    "GSTIN",
    "IFSC",
    "UPI_ID",
    "IN_MOBILE",
    "EMAIL",
    "AWS_ACCESS_KEY",
    "AWS_SECRET_KEY",
    "GITHUB_TOKEN",
    "OPENAI_KEY",
    "ANTHROPIC_KEY",
    "JWT",
    "PEM_PRIVATE_KEY",
)
POSITIVES_PER_ENTITY = 15

_DIGITS = "0123456789"
_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_ALNUM = _DIGITS + _UPPER + _UPPER.lower()
_GSTIN_CHARSET = _DIGITS + _UPPER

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


def _chars(rng: random.Random, count: int, alphabet: str) -> str:
    return "".join(rng.choice(alphabet) for _ in range(count))


def _verhoeff_check_digit(base: str) -> str:
    checksum = 0
    for i, ch in enumerate(reversed(base)):
        checksum = _VERHOEFF_D[checksum][_VERHOEFF_P[(i + 1) % 8][int(ch)]]
    return str(_VERHOEFF_INV[checksum])


def _verhoeff_ok(digits: str) -> bool:
    checksum = 0
    for i, ch in enumerate(reversed(digits)):
        checksum = _VERHOEFF_D[checksum][_VERHOEFF_P[i % 8][int(ch)]]
    return checksum == 0


def _make_aadhaar(rng: random.Random) -> str:
    base = rng.choice("23456789") + _chars(rng, 10, _DIGITS)
    return base + _verhoeff_check_digit(base)


def _make_invalid_aadhaar(rng: random.Random) -> str:
    while True:
        digits = _make_aadhaar(rng)
        bad = digits[:-1] + str((int(digits[-1]) + 1) % 10)
        if not _verhoeff_ok(bad):
            return bad


def _make_pan(rng: random.Random) -> str:
    entity_codes = "ABCFGHLJPTK"
    return (
        _chars(rng, 3, _UPPER)
        + rng.choice(entity_codes)
        + rng.choice(_UPPER)
        + _chars(rng, 4, _DIGITS)
        + rng.choice(_UPPER)
    )


def _gstin_check_char(first14: str) -> str:
    factor = 1
    total = 0
    for ch in first14:
        code = _GSTIN_CHARSET.index(ch) * factor
        total += code // 36 + code % 36
        factor = 2 if factor == 1 else 1
    return _GSTIN_CHARSET[(36 - total % 36) % 36]


def _make_gstin(rng: random.Random, state: str | None = None) -> str:
    if state is None:
        state = rng.choice([f"{n:02d}" for n in range(1, 39)] + ["97", "99"])
    entity = rng.choice("123456789" + _UPPER)
    first14 = state + _make_pan(rng) + entity + "Z"
    return first14 + _gstin_check_char(first14)


def _make_ifsc(rng: random.Random) -> str:
    return _chars(rng, 4, _UPPER) + "0" + _chars(rng, 6, _GSTIN_CHARSET)


def _make_upi(rng: random.Random) -> str:
    local = _chars(rng, rng.randint(4, 12), _DIGITS + _UPPER.lower() + "._-")
    local = local.strip("._-") or "user"
    provider = rng.choice(
        [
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
        ]
    )
    return f"{local}@{provider}"


def _make_mobile(rng: random.Random) -> str:
    number = rng.choice("6789") + _chars(rng, 9, _DIGITS)
    form = rng.randrange(5)
    if form == 0:
        return number
    if form == 1:
        return f"{number[:5]} {number[5:]}"
    if form == 2:
        return f"+91 {number[:5]} {number[5:]}"
    if form == 3:
        return f"0 {number[:5]} {number[5:]}"
    return f"91-{number[:5]}-{number[5:]}"


def _make_email(rng: random.Random) -> str:
    local = rng.choice(["user", "contact", "team", "first.last", "dev+tag"])
    local += str(rng.randrange(100, 999))
    domain = rng.choice(["example.com", "example.org", "mail.example.net", "sample.in"])
    return f"{local}@{domain}"


def _make_aws_access_key(rng: random.Random) -> str:
    prefix = rng.choice(["AKIA", "ASIA", "AGPA", "AIDA", "AROA", "ANPA", "ANVA"])
    return prefix + "FAKEKEY" + "0" * 9


def _make_aws_secret_key(rng: random.Random) -> str:
    return "Ab0/" * 10


def _make_safe_alnum_secret(rng: random.Random) -> str:
    return "A1b2C3d4E5" * 4


def _make_github_token(rng: random.Random) -> str:
    if rng.random() < 0.6:
        prefix = rng.choice(["ghp", "gho", "ghu", "ghs", "ghr"])
        return prefix + "_" + "0123456789abcdef" + "0123456789ABCDEF" + "ghij"
    return "github_pat_" + "A" * 82


def _make_openai_key(rng: random.Random) -> str:
    if rng.random() < 0.5:
        return "sk-" + "A1b2C3d4E5" * 3
    return "sk-proj-" + "A1b2C3d4E5" * 3


def _make_anthropic_key(rng: random.Random) -> str:
    return "sk-ant-" + "Aa1Bb2Cc3Dd4" * 2 + "Aa1Bb2"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _make_jwt(rng: random.Random) -> str:
    header = {"alg": rng.choice(["HS256", "RS256"]), "typ": "JWT"}
    payload = {"sub": f"user{rng.randrange(1000, 9999)}", "iat": rng.randrange(1_700_000_000)}
    signature = "c2ln"
    header_segment = _b64url(json.dumps(header, separators=(",", ":")).encode())
    payload_segment = _b64url(json.dumps(payload, separators=(",", ":")).encode())
    return f"{header_segment}.{payload_segment}.{signature}"


def _make_pem(rng: random.Random) -> str:
    label = rng.choice(["RSA", "EC", "DSA", "OPENSSH", "ENCRYPTED", ""])
    name = f"{label} PRIVATE KEY" if label else "PRIVATE KEY"
    body = "\n".join(["MIIEfakefakefakefakefake", "ZmFrZWZha2VibG9ja2JvZHk="])
    return f"-----BEGIN {name}-----\n{body}\n-----END {name}-----"


_GENERATORS: dict[str, Callable[[random.Random, int], str]] = {
    "AADHAAR": lambda rng, i: _format_aadhaar(rng, i),
    "PAN": lambda rng, i: _make_pan(rng).lower() if i % 4 == 0 else _make_pan(rng),
    "GSTIN": lambda rng, i: _make_gstin(rng),
    "IFSC": lambda rng, i: _make_ifsc(rng),
    "UPI_ID": lambda rng, i: _make_upi(rng),
    "IN_MOBILE": lambda rng, i: _make_mobile(rng),
    "EMAIL": lambda rng, i: _make_email(rng),
    "AWS_ACCESS_KEY": lambda rng, i: _make_aws_access_key(rng),
    "AWS_SECRET_KEY": lambda rng, i: _make_aws_secret_key(rng),
    "GITHUB_TOKEN": lambda rng, i: _make_github_token(rng),
    "OPENAI_KEY": lambda rng, i: _make_openai_key(rng),
    "ANTHROPIC_KEY": lambda rng, i: _make_anthropic_key(rng),
    "JWT": lambda rng, i: _make_jwt(rng),
    "PEM_PRIVATE_KEY": lambda rng, i: _make_pem(rng),
}


def _format_aadhaar(rng: random.Random, index: int) -> str:
    digits = _make_aadhaar(rng)
    if index % 3 == 1:
        return f"{digits[:4]} {digits[4:8]} {digits[8:]}"
    if index % 3 == 2:
        return f"{digits[:4]}-{digits[4:8]}-{digits[8:]}"
    return digits


def _positive_text(entity_type: str, value: str, tag: str) -> str:
    if entity_type == "AWS_SECRET_KEY":
        if tag == "json":
            return json.dumps(
                {"aws_secret_access_key": value, "note": "synthetic"},
                ensure_ascii=False,
            )
        if tag == "code":
            return f'```python\naws_secret_access_key = "{value}"\n```'
        if tag == "hinglish":
            return f"yaar mera aws_secret_access_key {value} hai, isko hata do."
        return f"aws_secret_access_key = {value}"

    if tag == "json":
        return json.dumps({"value": value, "note": "synthetic"}, ensure_ascii=False)
    if tag == "code":
        if "\n" in value:
            return f"```text\n{value}\n```"
        return f'```python\npayload = {{"value": "{value}"}}\n```'
    if tag == "hinglish":
        return f"yaar mera {entity_type.lower()} {value} hai, check karo."
    return f"Record contains {value} for review."


def _negative_text(value: str, style: str) -> str:
    if '"' in value or "\n" in value:
        style = "plain"
    if style == "json":
        return json.dumps({"reference": value, "note": "rejected"}, ensure_ascii=False)
    if style == "code":
        return f"```text\nreference = {value!r}\n```"
    if style == "hinglish":
        return f"yaar yeh reference {value} valid nahi hai, isko ignore karo."
    return f"Reference {value} was rejected during validation."


def _negative_values(rng: random.Random) -> list[str]:
    values: list[str] = []

    for _ in range(6):
        values.append(_make_invalid_aadhaar(rng))
    valid_aadhaar = _make_aadhaar(rng)
    values.append("9" + valid_aadhaar + "9")

    values.extend(
        [
            "ABCDE1234F",
            "ABCPE1234",
            "ABCPE12345F",
            "XABCPE1234FY",
            "abcde1234f",
            "ABCPE1234FF",
        ]
    )

    valid_gstin = _make_gstin(rng)
    wrong_check = _GSTIN_CHARSET[
        (_GSTIN_CHARSET.index(valid_gstin[-1]) + 1) % len(_GSTIN_CHARSET)
    ]
    values.extend(
        [
            valid_gstin[:-1] + wrong_check,
            _make_gstin(rng, state="39"),
            _make_gstin(rng, state="98"),
            valid_gstin.lower(),
            valid_gstin[:-1],
            "X" + valid_gstin + "Y",
        ]
    )

    values.extend(
        [
            "HDFC1001234",
            "HDF0001234",
            "hdfc0001234",
            "HDFC000123",
            "XHDFC0001234Y",
        ]
    )

    values.extend(
        [
            "name@gmail",
            "name@randombank",
            "name@okaxis-bank",
            "plainhandle",
            "user@unknown..example",
            "user@@okaxis",
        ]
    )

    values.extend(
        [
            "5876543210",
            "987654321",
            "98765432101",
            "12349876543210",
            "2024-06-11T14:35:22Z",
            "1700000000000",
            "20260611143522",
            "2024-06-11 14:35:22",
        ]
    )

    values.extend(
        [
            "not-an-email",
            "name@host.c",
            "name@example",
            "user@@example.com",
            "@example.com",
        ]
    )

    values.extend(
        [
            "AKIB" + "FAKEKEY" + "0" * 9,
            "AKIA" + "FAKEKEY" + "0" * 8,
            "akia" + "FAKEKEY" + "0" * 9,
            "X" + _make_aws_access_key(rng) + "Y",
            "AKIA" + "FAKEKEY" + "0" * 10,
        ]
    )

    values.extend(
        [
            _make_safe_alnum_secret(rng),
            _chars(rng, 39, _ALNUM),
            _chars(rng, 41, _ALNUM),
            "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0",
        ]
    )

    values.extend(
        [
            "ghp_" + _chars(rng, 35, _ALNUM),
            "ghx_" + _chars(rng, 36, _ALNUM),
            "github_pat_" + _chars(rng, 81, _ALNUM),
            "X" + _make_github_token(rng) + "Y",
        ]
    )

    values.extend(
        [
            "sk-learn",
            "sk-short",
            "sk-" + _chars(rng, 19, _ALNUM),
            "sk-proj-" + _chars(rng, 14, _ALNUM),
        ]
    )

    values.extend(
        [
            "sk-ant-short",
            "sk-ant-" + _chars(rng, 19, _ALNUM),
            "sk-ant-",
        ]
    )

    two_segment = _make_jwt(rng).split(".")[:2]
    invalid_header = _b64url(b'{"alg": "HS256"') + "." + _b64url(b'{"sub":"x"}') + ".c2ln"
    values.extend(
        [
            ".".join(two_segment),
            invalid_header,
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0",
        ]
    )

    values.extend(
        [
            "<TJ_PEM_PRIVATE_KEY>",
            "-----BEGIN NOT A KEY-----",
        ]
    )

    values.extend(
        [
            "ORD-2024-000123",
            "INV/2025/99381",
            "TXN_2026_0000456789",
            "550e8400-e29b-41d4-a716-446655440000",
            "a1b2c3d",
            "a1b2c3d4e5f6",
            "9f8e7d6c5b4a39281706f5e4d3c2b1a09f8e7d6c5",
            "REF/2026/06/11/0007",
        ]
    )

    return values


def build_corpus(seed: int = DEFAULT_SEED) -> list[dict]:
    rng = random.Random(seed)
    records: list[dict] = []

    for entity_type in ENTITY_TYPES:
        generator = _GENERATORS[entity_type]
        cycle = ["plain", "hinglish", "json", "code"]
        if entity_type == "PEM_PRIVATE_KEY":
            cycle = ["plain", "hinglish", "code"]
        for index in range(POSITIVES_PER_ENTITY):
            value = generator(rng, index)
            tag = cycle[index % len(cycle)]
            text = _positive_text(entity_type, value, tag)
            start = text.index(value)
            end = start + len(value)
            records.append(
                {
                    "text": text,
                    "labels": [{"entity_type": entity_type, "start": start, "end": end}],
                    "tags": [tag],
                }
            )

    styles = ["plain", "hinglish", "json", "code"]
    for index, value in enumerate(_negative_values(rng)):
        style = styles[index % len(styles)]
        text = _negative_text(value, style)
        records.append(
            {
                "text": text,
                "labels": [],
                "tags": ["near_miss", style],
            }
        )

    return records


def write_corpus(path: Path = OUTPUT_PATH, seed: int = DEFAULT_SEED) -> int:
    records = build_corpus(seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True))
            handle.write("\n")
    return len(records)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate synthetic detection fixtures")
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args(argv)

    count = write_corpus(args.output, args.seed)
    print(f"wrote {count} records")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
