"""Integrity checks for the synthetic detection fixture corpus."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from tests.detection.make_fixtures import (
    DEFAULT_SEED,
    ENTITY_TYPES,
    POSITIVES_PER_ENTITY,
    build_corpus,
    write_corpus,
)
from tijori_lite.contracts import ENTITY_TYPES as CONTRACT_ENTITY_TYPES
from tijori_lite.detection.document_fields import LABELED_ENTITY_TYPES
from tijori_lite.detection.patterns import PATTERNS
from tijori_lite.detection.validators import VALIDATORS

_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "synthetic_samples.jsonl"
_ALLOWED_TAGS = frozenset({"hinglish", "code", "json", "near_miss", "plain"})
_LABEL_KEYS = frozenset({"entity_type", "start", "end"})


def _load_records() -> list[dict]:
    lines = _FIXTURE.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def test_generator_entities_match_regex_contract() -> None:
    assert set(ENTITY_TYPES) == set(CONTRACT_ENTITY_TYPES) - set(LABELED_ENTITY_TYPES)
    assert set(ENTITY_TYPES) == set(PATTERNS)


def test_fixture_file_is_reproducible(tmp_path: Path) -> None:
    records = _load_records()
    target = tmp_path / "synthetic_samples.jsonl"
    count = write_corpus(target, DEFAULT_SEED)
    assert count == len(records)
    assert target.read_bytes() == _FIXTURE.read_bytes()
    assert build_corpus(DEFAULT_SEED) == records


def test_corpus_balance() -> None:
    records = _load_records()
    assert len(records) >= 200

    positives: Counter[str] = Counter()
    negatives = 0
    seen_tags: set[str] = set()

    for record in records:
        assert isinstance(record["text"], str) and record["text"]
        assert record["tags"]
        assert set(record["tags"]) <= _ALLOWED_TAGS
        seen_tags.update(record["tags"])

        labels = record["labels"]
        if labels:
            assert len(labels) == 1
            positives[labels[0]["entity_type"]] += 1
        else:
            negatives += 1

    assert negatives >= 60
    for entity_type in ENTITY_TYPES:
        assert positives[entity_type] >= POSITIVES_PER_ENTITY
    assert seen_tags == _ALLOWED_TAGS


def test_label_offsets_point_at_valid_value() -> None:
    records = _load_records()
    for index, record in enumerate(records):
        text = record["text"]
        for label in record["labels"]:
            assert set(label) == _LABEL_KEYS, f"record {index}: unexpected label keys"
            entity_type = label["entity_type"]
            start = label["start"]
            end = label["end"]

            assert entity_type in ENTITY_TYPES, f"record {index}: unknown entity type"
            assert isinstance(start, int) and isinstance(end, int)
            assert 0 <= start < end <= len(text), f"record {index}: offsets out of bounds"

            value = text[start:end]
            assert PATTERNS[entity_type].fullmatch(value), (
                f"record {index} {entity_type}: value does not match pattern"
            )
            validator = VALIDATORS.get(entity_type)
            if validator is not None:
                assert validator(value), (
                    f"record {index} {entity_type}: value fails validator"
                )
