"""Behavioural tests for RuleDetector (frozen contract compliance)."""

from __future__ import annotations

from tijori_lite.contracts import Detector, Finding
from tijori_lite.detection import RuleDetector


def test_detects_entity_and_returns_offsets_only() -> None:
    detector = RuleDetector()
    findings = detector.detect("PAN ABCDE1234F")

    assert isinstance(detector, Detector)
    assert findings
    finding = findings[0]
    assert isinstance(finding, Finding)
    assert finding.entity_type == "PAN"
    assert (finding.start, finding.end) == (4, 14)
    assert "ABCDE1234F" not in repr(finding)


def test_returns_multiple_entities_sorted_by_offset() -> None:
    text = "mail a@b.com then PAN ABCPE1234F then 9876543210"
    findings = RuleDetector().detect(text)

    types = [finding.entity_type for finding in findings]
    assert types == ["EMAIL", "PAN", "IN_MOBILE"]
    assert [finding.start for finding in findings] == sorted(
        finding.start for finding in findings
    )
