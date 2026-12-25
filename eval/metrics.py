"""Evaluation metrics for tijori_lite (P4).

Design notes
------------
* Matching rule: a predicted span is a true positive (TP) when its
  ``entity_type`` equals the gold ``entity_type`` AND the span overlap with the
  gold span has IoU >= 0.5. IoU = |intersection| / |union| in characters.
  Matching is one-to-one and greedy: predictions are visited in sort order
  (start, then end) and each takes the best still-unmatched gold span of the
  same type. Unmatched predictions are FP. Unmatched gold spans are FN.
  A span of a different type NEVER matches, even with IoU 1.0.
* Confidence intervals: Wilson score interval (95% by default). Wilson is used
  because it stays inside [0, 1] and behaves for small counts and 0%/100%.
* Latency percentiles: nearest-rank. p95 of n sorted samples is the value at
  1-based rank ceil(0.95 * n).
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from statistics import NormalDist, median

MATCH_IOU = 0.5
DEFAULT_CONFIDENCE = 0.95


@dataclass(frozen=True, slots=True)
class Span:
    entity_type: str
    start: int
    end: int


def iou(a_start: int, a_end: int, b_start: int, b_end: int) -> float:
    """Intersection over union of two character spans. 0.0 when disjoint."""
    inter = max(0, min(a_end, b_end) - max(a_start, b_start))
    if inter == 0:
        return 0.0
    union = (a_end - a_start) + (b_end - b_start) - inter
    if union <= 0:
        return 0.0
    return inter / union


def match_spans(
    gold: Sequence[Span],
    pred: Sequence[Span],
    threshold: float = MATCH_IOU,
) -> tuple[int, list[Span], list[Span]]:
    """Return (tp, unmatched_predictions, unmatched_gold)."""
    gold_left = list(gold)
    tp = 0
    fps: list[Span] = []
    for p in sorted(pred, key=lambda s: (s.start, s.end)):
        best_index = -1
        best_iou = 0.0
        for i, g in enumerate(gold_left):
            if g.entity_type != p.entity_type:
                continue
            score = iou(p.start, p.end, g.start, g.end)
            if score > best_iou:
                best_iou = score
                best_index = i
        if best_index >= 0 and best_iou >= threshold:
            tp += 1
            del gold_left[best_index]
        else:
            fps.append(p)
    return tp, fps, gold_left


def prf1(tp: int, n_pred: int, n_gold: int) -> tuple[float, float, float]:
    """Precision, recall, F1. A zero denominator gives 0.0 for that metric."""
    precision = tp / n_pred if n_pred else 0.0
    recall = tp / n_gold if n_gold else 0.0
    if precision + recall == 0:
        f1 = 0.0
    else:
        f1 = 2 * precision * recall / (precision + recall)
    return precision, recall, f1


def wilson_interval(
    successes: int,
    n: int,
    confidence: float = DEFAULT_CONFIDENCE,
) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion.

    Returns (low, high), clamped to [0, 1]. With n == 0 returns (0.0, 1.0):
    no data, so no information.
    """
    if n < 0:
        raise ValueError("n must be >= 0")
    if successes < 0 or successes > n:
        raise ValueError("successes must be between 0 and n")
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must be between 0 and 1")

    if n == 0:
        return 0.0, 1.0

    p = successes / n
    z = NormalDist().inv_cdf(0.5 + confidence / 2)
    z2 = z * z
    denominator = 1 + z2 / n
    center = (p + z2 / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / denominator
    return max(0.0, center - half), min(1.0, center + half)


def summarize_latency(samples: Iterable[float]) -> dict[str, float | int]:
    """Median, p95 and max of per-call latencies in milliseconds."""
    values = sorted(samples)
    n = len(values)
    if n == 0:
        return {"n": 0, "median": 0.0, "p95": 0.0, "max": 0.0}
    rank = max(1, math.ceil(0.95 * n))
    return {
        "n": n,
        "median": float(median(values)),
        "p95": float(values[rank - 1]),
        "max": float(values[-1]),
    }


def type_stats(tp: int, n_pred: int, n_gold: int) -> dict[str, object]:
    """All reported numbers for one entity type or one slice."""
    precision, recall, f1 = prf1(tp, n_pred, n_gold)
    p_low, p_high = wilson_interval(tp, n_pred)
    r_low, r_high = wilson_interval(tp, n_gold)
    return {
        "tp": tp,
        "n_gold": n_gold,
        "n_pred": n_pred,
        "fp": n_pred - tp,
        "fn": n_gold - tp,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "precision_ci": [p_low, p_high],
        "recall_ci": [r_low, r_high],
    }
