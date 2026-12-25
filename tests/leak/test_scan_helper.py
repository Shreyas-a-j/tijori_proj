"""Proves the leak scanner in tests/leak/canaries.py actually catches leaks.

Every check here is a control: a positive control shows the scanner is blind to
clean input, and negative controls plant a canary in a log line, a database row
and a response body and show that the scanner fails as it must. Without these,
a green leak suite would only prove that the scanner never finds anything.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

import pytest

from .canaries import (
    CANARIES,
    CANARY_AADHAAR,
    CANARY_AWS_SECRET_KEY,
    CANARY_BY_NAME,
    CANARY_EMAIL,
    CANARY_GITHUB_TOKEN,
    CANARY_IN_MOBILE,
    CANARY_OPENAI_KEY,
    CANARY_PAN,
    CANARY_PEM_PRIVATE_KEY,
    assert_no_canaries,
    canary_entity_types,
    canary_values,
    find_canaries,
    sample_request_text,
    verhoeff_check_digit,
    verhoeff_valid,
)

# --- fixture sanity -----------------------------------------------------------


def test_verhoeff_reference_vector() -> None:
    # Classic published Verhoeff example: 236 completes to 3.
    assert verhoeff_check_digit("236") == "3"
    assert verhoeff_valid("2363")


@pytest.mark.parametrize("canary", CANARIES, ids=[c.name for c in CANARIES])
def test_canary_value_is_detectable(canary) -> None:
    assert canary.value
    assert canary.name in find_canaries(canary.value)
    assert canary.entity_type == CANARY_BY_NAME[canary.name].entity_type


def test_aadhaar_canary_is_verhoeff_valid() -> None:
    assert len(CANARY_AADHAAR) == 12
    assert CANARY_AADHAAR[0] in "23456789"
    assert verhoeff_valid(CANARY_AADHAAR)
    # One changed digit must break the checksum.
    broken = CANARY_AADHAAR[:-1] + str((int(CANARY_AADHAAR[-1]) + 1) % 10)
    assert not verhoeff_valid(broken)


def test_fixtures_cover_the_canonical_types() -> None:
    types = canary_entity_types()
    for expected in (
        "AADHAAR",
        "PAN",
        "GITHUB_TOKEN",
        "OPENAI_KEY",
        "AWS_SECRET_KEY",
        "PEM_PRIVATE_KEY",
        "IN_MOBILE",
        "EMAIL",
    ):
        assert expected in types
    # No secret-shaped literal may be committed: secrets are built by joining.
    assert len(CANARY_GITHUB_TOKEN) > 20
    assert CANARY_OPENAI_KEY.startswith("sk-")
    assert len(CANARY_AWS_SECRET_KEY) == 40
    assert "PRIVATE KEY-----" in CANARY_PEM_PRIVATE_KEY
    assert CANARY_EMAIL.endswith(".invalid")
    assert CANARY_PAN[5:9] == "2345"
    assert CANARY_IN_MOBILE.startswith("+91")


def test_grouped_aadhaar_and_mobile_variants_are_caught() -> None:
    grouped = CANARY_BY_NAME["aadhaar"].variants[0]
    assert grouped != CANARY_AADHAAR
    assert find_canaries(f"aadhaar {grouped} in text") == ["aadhaar"]
    assert find_canaries("mobile 9000000001 in text") == ["in_mobile"]
    assert find_canaries("mobile +91-90000-00001 in text") == ["in_mobile"]


def test_sample_request_text_contains_every_canary() -> None:
    text = sample_request_text()
    assert find_canaries(text) == [c.name for c in CANARIES]
    for value in canary_values():
        # The plain value of every canary is in the sample body; variants are
        # covered by their own test.
        if value in (c.value for c in CANARIES):
            assert value in text


# --- positive control ---------------------------------------------------------


def test_clean_text_has_no_hits() -> None:
    clean = (
        "Order 42 shipped to Pune. Masked as [MASKED:EMAIL]. "
        "Counts: {'EMAIL': 1}. Nothing sensitive survives here."
    )
    assert find_canaries(clean) == []
    assert find_canaries(clean.encode("utf-8")) == []
    assert_no_canaries(clean, "clean fixture")


# --- negative controls --------------------------------------------------------


def test_scanner_flags_canary_planted_in_a_log_line(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("tests.leak.negative_control")
    with caplog.at_level(logging.WARNING, logger=logger.name):
        logger.warning("upstream rejected %s at 12:00", CANARY_PAN)
    captured = "\n".join(r.getMessage() for r in caplog.records)
    assert CANARY_PAN in captured, "control failed: the log line was not captured"
    with pytest.raises(AssertionError, match="canary leak in log"):
        assert_no_canaries(captured, "log")


def test_scanner_flags_canary_planted_in_a_db_row(tmp_path: Path) -> None:
    db = tmp_path / "planted.db"
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("CREATE TABLE leaky (id INTEGER PRIMARY KEY, note TEXT)")
        conn.execute("INSERT INTO leaky (note) VALUES (?)", (f"key={CANARY_GITHUB_TOKEN}",))
        conn.commit()
        rows = [
            str(cell)
            for row in conn.execute("SELECT * FROM leaky")
            for cell in row
        ]
        dump = "\n".join(conn.iterdump())
    finally:
        conn.close()

    assert CANARY_GITHUB_TOKEN in "\n".join(rows)
    with pytest.raises(AssertionError, match="canary leak in audit rows"):
        assert_no_canaries("\n".join(rows), "audit rows")
    with pytest.raises(AssertionError):
        assert_no_canaries(dump, "sqlite dump")
    raw = db.read_bytes()
    assert CANARY_GITHUB_TOKEN.encode("ascii") in raw, "control failed: row not on disk"
    with pytest.raises(AssertionError, match="canary leak in db bytes"):
        assert_no_canaries(raw, "db bytes")


def test_scanner_flags_canary_planted_in_a_response_body() -> None:
    body = {"status": 200, "text": f"hello {CANARY_OPENAI_KEY} bye"}
    payload = json.dumps(body)
    with pytest.raises(AssertionError, match="canary leak in response body"):
        assert_no_canaries(payload, "response body")
    # A clean body of the same shape must pass.
    assert_no_canaries(json.dumps({"status": 200, "text": "hello [MASKED:EMAIL] bye"}), "clean body")


def test_assert_message_names_the_canary_but_never_the_value() -> None:
    with pytest.raises(AssertionError) as excinfo:
        assert_no_canaries(f"x {CANARY_AWS_SECRET_KEY} y", "bytes")
    message = str(excinfo.value)
    assert "aws_secret_key" in message
    assert CANARY_AWS_SECRET_KEY not in message
