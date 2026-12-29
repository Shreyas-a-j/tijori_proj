"""Tests for pattern definitions in tijori_lite.detection.patterns."""

from __future__ import annotations

import re

import pytest

from tijori_lite.contracts import ENTITY_TYPES
from tijori_lite.detection.document_fields import LABELED_ENTITY_TYPES
from tijori_lite.detection.patterns import PATTERNS

_SAMPLES = {
    "AADHAAR": "2345 6789 0123",
    "PAN": "ABCDE1234F",
    "GSTIN": "27ABCDE1234F1Z5",
    "IFSC": "HDFC0001234",
    "UPI_ID": "user@okaxis",
    "IN_MOBILE": "+91 98765 43210",
    "EMAIL": "user@example.com",
    "AWS_ACCESS_KEY": "AKIA" + "FAKEKEY" + "0" * 9,
    "AWS_SECRET_KEY": "Ab0/" * 10,
    "GITHUB_TOKEN": "ghp_" + "0" * 36,
    "OPENAI_KEY": "sk-" + "A1b2C3d4E5" * 3,
    "ANTHROPIC_KEY": "sk-ant-" + "Aa1Bb2Cc3Dd4" * 2 + "Aa1Bb2",
    "JWT": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJl",
    "PEM_PRIVATE_KEY": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----",
}


def test_patterns_cover_every_regex_entity() -> None:
    assert set(PATTERNS) == set(ENTITY_TYPES) - set(LABELED_ENTITY_TYPES)


@pytest.mark.parametrize("entity_type", sorted(_SAMPLES))
def test_pattern_defined_and_matches_synthetic_shape(entity_type: str) -> None:
    pattern = PATTERNS[entity_type]
    assert isinstance(pattern, re.Pattern)
    assert pattern.search(_SAMPLES[entity_type]) is not None
