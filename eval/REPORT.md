# Eval report

> **WARNING:** P2 detection package is not available (tijori_lite.detection could not be imported). Using FakeDetector. ALL DETECTION NUMBERS BELOW ARE FROM A STAND-IN AND SAY NOTHING ABOUT THE REAL DETECTOR.

## Setup

- Generated (UTC): 2026-12-23T16:46:36Z
- Detector: `FakeDetector (stand-in, P2 detection package not merged)`
- Corpus: `sample_stub.jsonl` (10 rows)
- Python: 3.15.3
- CPU: Intel(R) Core(TM) 3 100U (8 logical cores)
- Platform: Windows-11-10.0.26300-SP0
- Samples with a detector error: 0

**Matching rule.** A prediction is a true positive when entity_type matches and the span IoU with the gold span is >= 0.5. Matching is one-to-one and greedy. Unmatched predictions are false positives; unmatched gold spans are false negatives.

**Interval method.** Wilson score interval at 95% for precision and recall. Interval width grows with small counts; read it before comparing numbers.

## Overall

| scope | n gold | n pred | TP | FP | FN | P | P 95% CI | R | R 95% CI | F1 |
|---|---|---|---|---|---|---|---|---|---|---|
| ALL | 10 | 9 | 8 | 1 | 2 | 88.9% | 56.5% – 98.0% | 80.0% | 49.0% – 94.3% | 84.2% |

## Per entity type

| entity type | n gold | n pred | TP | FP | FN | P | P 95% CI | R | R 95% CI | F1 |
|---|---|---|---|---|---|---|---|---|---|---|
| AADHAAR | 1 | 2 | 1 | 1 | 0 | 50.0% | 9.5% – 90.5% | 100.0% | 20.7% – 100.0% | 66.7% |
| EMAIL | 2 | 2 | 2 | 0 | 0 | 100.0% | 34.2% – 100.0% | 100.0% | 34.2% – 100.0% | 100.0% |
| IFSC | 1 | 1 | 1 | 0 | 0 | 100.0% | 20.7% – 100.0% | 100.0% | 20.7% – 100.0% | 100.0% |
| IN_MOBILE | 2 | 1 | 1 | 0 | 1 | 100.0% | 20.7% – 100.0% | 50.0% | 9.5% – 90.5% | 66.7% |
| JWT | 1 | 1 | 1 | 0 | 0 | 100.0% | 20.7% – 100.0% | 100.0% | 20.7% – 100.0% | 100.0% |
| PAN | 1 | 1 | 1 | 0 | 0 | 100.0% | 20.7% – 100.0% | 100.0% | 20.7% – 100.0% | 100.0% |
| PERSON | 1 | 0 | 0 | 0 | 1 | 0.0% | 0.0% – 100.0% | 0.0% | 0.0% – 79.3% | 0.0% |
| UPI_ID | 1 | 1 | 1 | 0 | 0 | 100.0% | 20.7% – 100.0% | 100.0% | 20.7% – 100.0% | 100.0% |

## Slices by tag

| tag | n gold | n pred | TP | FP | FN | P | P 95% CI | R | R 95% CI | F1 |
|---|---|---|---|---|---|---|---|---|---|---|
| code | 3 | 3 | 3 | 0 | 0 | 100.0% | 43.9% – 100.0% | 100.0% | 43.9% – 100.0% | 100.0% |
| hinglish | 4 | 3 | 3 | 0 | 1 | 100.0% | 43.9% – 100.0% | 75.0% | 30.1% – 95.4% | 85.7% |
| json | 3 | 2 | 2 | 0 | 1 | 100.0% | 34.2% – 100.0% | 66.7% | 20.8% – 93.9% | 80.0% |
| near_miss | 1 | 1 | 0 | 1 | 1 | 0.0% | 0.0% – 79.3% | 0.0% | 0.0% – 79.3% | 0.0% |

## Latency per call (ms)

| path | calls | median | p95 | max |
|---|---|---|---|---|
| deterministic | 10 | 0.08 | 0.13 | 0.13 |

Percentiles use nearest-rank. Latency is wall-clock around one `detect()` call on this machine, so it is not comparable across hosts.

## What this does NOT measure

- Synthetic data only. Every sample in this corpus is written by hand or generated for the test set. It is not a sample of real traffic.
- Real traffic is unevaluated. No production request, log or user text was used here.
- Adversarial evasion is unevaluated. No one tried to defeat the detector with encoding tricks, splitting, homoglyphs or prompt injection.
- Languages outside the corpus are unevaluated. Only the languages that appear in the corpus were tested.
