"""Tests for structural validators in tijori_lite.detection.validators."""

from __future__ import annotations

import pytest

from tijori_lite.detection.validators import VALIDATORS, verhoeff_valid

_VALID = {
    "AADHAAR": "2345 6789 0124",  # Verhoeff-valid synthetic value used in docs
    "PAN": "ABCPE1234F",
    "GSTIN": "27ABCPE1234F1ZB",
    "IFSC": "HDFC0001234",
    "UPI_ID": "user@okaxis",
    "IN_MOBILE": "+91 98765 43210",
    "EMAIL": "user@example.com",
    "JWT": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJl",
}


def test_validators_cover_expected_entity_types() -> None:
    assert set(VALIDATORS) == set(_VALID)


@pytest.mark.parametrize("entity_type", sorted(_VALID))
def test_validator_accepts_valid_shape(entity_type: str) -> None:
    assert VALIDATORS[entity_type](_VALID[entity_type]) is True


@pytest.mark.parametrize("entity_type", sorted(_VALID))
def test_validator_rejects_garbage(entity_type: str) -> None:
    assert VALIDATORS[entity_type]("not-a-real-value") is False


def test_verhoeff_known_vectors() -> None:
    assert verhoeff_valid("2363") is True
    assert verhoeff_valid("2364") is False
    assert verhoeff_valid("") is False
