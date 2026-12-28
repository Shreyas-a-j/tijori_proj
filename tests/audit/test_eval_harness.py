"""Tests for eval.run_eval (P4)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from eval import run_eval

REPO_ROOT = Path(__file__).resolve().parents[2]
STUB = REPO_ROOT / "eval" / "sample_stub.jsonl"


def _run(tmp_path: Path, corpus: Path, extra: list[str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "eval.run_eval",
            "--corpus",
            str(corpus),
            "--out-dir",
            str(tmp_path),
            *(extra or []),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )


def test_stub_corpus_has_ten_tagged_rows() -> None:
    samples = run_eval.load_corpus(STUB)
    assert len(samples) == 10
    tags = {t for s in samples for t in s.tags}
    assert {"hinglish", "code", "json", "near_miss"} <= tags
    for s in samples:
        for label in s.labels:
            assert 0 <= label.start < label.end <= len(s.text)


def test_stub_corpus_has_labels_and_spans_point_at_text() -> None:
    samples = run_eval.load_corpus(STUB)
    assert sum(len(s.labels) for s in samples) > 0
    with_labels = [s for s in samples if s.labels]
    assert len(with_labels) >= 8


def test_eval_writes_results_and_report(tmp_path: Path) -> None:
    proc = _run(tmp_path, STUB)
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "results.json").is_file()
    assert (tmp_path / "REPORT.md").is_file()


def test_results_json_shape(tmp_path: Path) -> None:
    assert _run(tmp_path, STUB).returncode == 0
    data = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))

    assert data["corpus"]["rows"] == 10
    assert data["corpus"]["file_name"] == "sample_stub.jsonl"
    # P2 detection is merged, so the harness must use build_detector, not the
    # old stand-in FakeDetector.
    assert "build_detector" in data["detector"]["name"]
    assert "FakeDetector" not in data["detector"]["name"]
    assert data["warnings"] == []

    overall = data["overall"]
    for key in ("tp", "fp", "fn", "n_gold", "n_pred", "precision", "recall", "f1"):
        assert key in overall
    low, high = overall["precision_ci"]
    assert 0.0 <= low <= overall["precision"] <= high <= 1.0
    low, high = overall["recall_ci"]
    assert 0.0 <= low <= overall["recall"] <= high <= 1.0

    assert data["per_type"], "expected per-entity-type rows"
    for stats in data["per_type"].values():
        assert stats["tp"] <= min(stats["n_gold"], stats["n_pred"])
        assert stats["fp"] == stats["n_pred"] - stats["tp"]
        assert stats["fn"] == stats["n_gold"] - stats["tp"]

    assert {"hinglish", "code", "json", "near_miss"} <= set(data["slices"])
    assert data["latency"]["deterministic"]["n"] == 10
    assert data["latency"]["deterministic"]["p95"] >= data["latency"]["deterministic"]["median"]

    machine = data["machine"]
    assert machine["python_version"].startswith("3.")
    assert machine["cpu_model"]
    assert isinstance(machine["cpu_count"], int)


def test_report_has_no_sample_text(tmp_path: Path) -> None:
    assert _run(tmp_path, STUB).returncode == 0
    report = (tmp_path / "REPORT.md").read_text(encoding="utf-8")
    for sample in run_eval.load_corpus(STUB):
        assert sample.text not in report
        assert sample.text.strip() not in report
        for token in sample.text.split():
            # no long fragment of sample text may appear
            if len(token) > 12:
                assert token not in report, "report contains corpus text"


def test_report_sections(tmp_path: Path) -> None:
    assert _run(tmp_path, STUB).returncode == 0
    report = (tmp_path / "REPORT.md").read_text(encoding="utf-8")
    for heading in (
        "# Eval report",
        "## Setup",
        "## Overall",
        "## Per entity type",
        "## Slices by tag",
        "## Latency per call (ms)",
        "## What this does NOT measure",
    ):
        assert heading in report
    assert "IoU with the gold span is >= 0.5" in report
    assert "Wilson" in report
    assert "Synthetic data only" in report
    assert "Real traffic is unevaluated" in report
    assert "Adversarial evasion is unevaluated" in report
    assert "Languages outside the corpus are unevaluated" in report


def test_neural_flag_skips_gracefully_without_p2(tmp_path: Path) -> None:
    proc = _run(tmp_path, STUB, ["--neural"])
    assert proc.returncode == 0, proc.stderr
    data = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))
    assert data["latency"]["neural"]["n"] == 0
    assert any("Neural path skipped" in w for w in data["warnings"])


def test_missing_corpus_is_a_clean_error(tmp_path: Path) -> None:
    proc = _run(tmp_path, tmp_path / "nope.jsonl")
    assert proc.returncode == 2
    assert "corpus not found" in proc.stderr
    assert not (tmp_path / "results.json").exists()


def test_bad_corpus_row_is_a_clean_error(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"text": "abc", "labels": [{"entity_type": "PAN", "start": 0, "end": 99}]}\n', encoding="utf-8")
    proc = _run(tmp_path / "out", bad)
    assert proc.returncode == 2
    assert "out of range" in proc.stderr


def test_matching_rule_is_documented() -> None:
    assert "IoU" in run_eval.MATCH_RULE_TEXT
    assert "0.5" in run_eval.MATCH_RULE_TEXT
