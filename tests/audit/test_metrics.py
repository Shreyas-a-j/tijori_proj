"""Tests for eval.metrics (P4)."""
from __future__ import annotations

import pytest

from eval import metrics

# --- Wilson -----------------------------------------------------------------
# Reference values are the standard Wilson score interval at 95%.


@pytest.mark.parametrize(
    ("k", "n", "low", "high"),
    [
        (5, 10, 0.2366, 0.7634),
        (0, 10, 0.0, 0.2775),
        (10, 10, 0.7225, 1.0),
        (1, 2, 0.0945, 0.9055),
        (81, 263, 0.2553, 0.3656),
    ],
)
def test_wilson_known_values(k: int, n: int, low: float, high: float) -> None:
    got_low, got_high = metrics.wilson_interval(k, n)
    assert got_low == pytest.approx(low, abs=2e-3)
    assert got_high == pytest.approx(high, abs=2e-3)


def test_wilson_is_symmetric_around_half() -> None:
    low, high = metrics.wilson_interval(5, 10)
    assert high - 0.5 == pytest.approx(0.5 - low, abs=1e-12)


def test_wilson_narrows_with_more_data() -> None:
    narrow = metrics.wilson_interval(500, 1000)
    wide = metrics.wilson_interval(5, 10)
    assert (narrow[1] - narrow[0]) < (wide[1] - wide[0])


def test_wilson_zero_samples_is_uninformative() -> None:
    assert metrics.wilson_interval(0, 0) == (0.0, 1.0)


def test_wilson_stays_in_unit_range() -> None:
    for k in range(0, 41):
        low, high = metrics.wilson_interval(k, 40)
        assert 0.0 <= low <= high <= 1.0


def test_wilson_rejects_bad_input() -> None:
    with pytest.raises(ValueError):
        metrics.wilson_interval(5, 4)
    with pytest.raises(ValueError):
        metrics.wilson_interval(-1, 4)
    with pytest.raises(ValueError):
        metrics.wilson_interval(1, 4, confidence=1.0)


# --- IoU and matching -------------------------------------------------------


def test_iou_disjoint_is_zero() -> None:
    assert metrics.iou(0, 5, 5, 10) == 0.0
    assert metrics.iou(0, 5, 6, 10) == 0.0


def test_iou_identical_is_one() -> None:
    assert metrics.iou(3, 9, 3, 9) == 1.0


def test_iou_exact_half() -> None:
    # gold (0,3), pred (1,4): intersection 2, union 4
    assert metrics.iou(0, 3, 1, 4) == 0.5


def test_exact_half_iou_is_a_true_positive() -> None:
    gold = [metrics.Span("AADHAAR", 0, 3)]
    pred = [metrics.Span("AADHAAR", 1, 4)]
    tp, fps, fns = metrics.match_spans(gold, pred)
    assert (tp, len(fps), len(fns)) == (1, 0, 0)


def test_low_iou_is_fp_and_fn() -> None:
    gold = [metrics.Span("AADHAAR", 0, 3)]
    pred = [metrics.Span("AADHAAR", 2, 5)]  # IoU 0.2
    tp, fps, fns = metrics.match_spans(gold, pred)
    assert (tp, len(fps), len(fns)) == (0, 1, 1)


def test_same_span_wrong_type_never_matches() -> None:
    gold = [metrics.Span("AADHAAR", 0, 5)]
    pred = [metrics.Span("PAN", 0, 5)]
    tp, fps, fns = metrics.match_spans(gold, pred)
    assert (tp, len(fps), len(fns)) == (0, 1, 1)


def test_matching_is_one_to_one() -> None:
    gold = [metrics.Span("EMAIL", 0, 4)]
    pred = [metrics.Span("EMAIL", 0, 4), metrics.Span("EMAIL", 0, 4)]
    tp, fps, fns = metrics.match_spans(gold, pred)
    assert (tp, len(fps), len(fns)) == (1, 1, 0)


def test_more_gold_than_pred_gives_fns() -> None:
    gold = [metrics.Span("PAN", 0, 1), metrics.Span("PAN", 10, 11)]
    pred = [metrics.Span("PAN", 0, 1)]
    tp, fps, fns = metrics.match_spans(gold, pred)
    assert (tp, len(fps), len(fns)) == (1, 0, 1)


# --- PRF --------------------------------------------------------------------


def test_prf1_basic() -> None:
    p, r, f1 = metrics.prf1(tp=8, n_pred=10, n_gold=16)
    assert p == pytest.approx(0.8)
    assert r == pytest.approx(0.5)
    assert f1 == pytest.approx(2 * 0.8 * 0.5 / 1.3)


def test_prf1_no_predictions() -> None:
    assert metrics.prf1(0, 0, 5) == (0.0, 0.0, 0.0)


def test_prf1_perfect() -> None:
    assert metrics.prf1(3, 3, 3) == (1.0, 1.0, 1.0)


def test_type_stats_has_support_counts() -> None:
    s = metrics.type_stats(tp=2, n_pred=3, n_gold=4)
    assert (s["tp"], s["n_gold"], s["n_pred"], s["fp"], s["fn"]) == (2, 4, 3, 1, 2)
    assert s["precision"] == pytest.approx(2 / 3)
    assert s["recall"] == pytest.approx(0.5)
    low, high = s["precision_ci"]
    assert low < 2 / 3 < high


# --- latency ----------------------------------------------------------------


def test_latency_summary_known_values() -> None:
    values = [float(i) for i in range(1, 101)]  # 1..100
    out = metrics.summarize_latency(values)
    assert out["n"] == 100
    assert out["median"] == pytest.approx(50.5)
    assert out["p95"] == 95.0  # nearest rank: ceil(0.95*100) = 95
    assert out["max"] == 100.0


def test_latency_summary_small_sample() -> None:
    out = metrics.summarize_latency([3.0, 1.0, 2.0])
    assert out["n"] == 3
    assert out["median"] == 2.0
    assert out["p95"] == 3.0


def test_latency_summary_empty() -> None:
    assert metrics.summarize_latency([]) == {"n": 0, "median": 0.0, "p95": 0.0, "max": 0.0}
