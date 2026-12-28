# Eval report

> Detector: real `tijori_lite.detection.build_detector`.

## Setup

- Generated (UTC): 2026-12-28T06:13:38Z
- Detector: `tijori_lite.detection.build_detector(neural=False)`
- Corpus: `synthetic_samples.jsonl` (286 rows)
- Python: 3.14.4
- CPU: x86_64 (16 logical cores)
- Platform: Linux-7.0.0-56-generic-x86_64-with-glibc2.43
- Samples with a detector error: 0

**Matching rule.** A prediction is a true positive when entity_type matches and the span IoU with the gold span is >= 0.5. Matching is one-to-one and greedy. Unmatched predictions are false positives; unmatched gold spans are false negatives.

**Interval method.** Wilson score interval at 95% for precision and recall. Interval width grows with small counts; read it before comparing numbers.

## Overall

| scope | n gold | n pred | TP | FP | FN | P | P 95% CI | R | R 95% CI | F1 |
|---|---|---|---|---|---|---|---|---|---|---|
| ALL | 210 | 210 | 210 | 0 | 0 | 100.0% | 98.2% – 100.0% | 100.0% | 98.2% – 100.0% | 100.0% |

## Per entity type

| entity type | n gold | n pred | TP | FP | FN | P | P 95% CI | R | R 95% CI | F1 |
|---|---|---|---|---|---|---|---|---|---|---|
| AADHAAR | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |
| ANTHROPIC_KEY | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |
| AWS_ACCESS_KEY | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |
| AWS_SECRET_KEY | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |
| EMAIL | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |
| GITHUB_TOKEN | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |
| GSTIN | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |
| IFSC | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |
| IN_MOBILE | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |
| JWT | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |
| OPENAI_KEY | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |
| PAN | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |
| PEM_PRIVATE_KEY | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |
| UPI_ID | 15 | 15 | 15 | 0 | 0 | 100.0% | 79.6% – 100.0% | 100.0% | 79.6% – 100.0% | 100.0% |

## Slices by tag

| tag | n gold | n pred | TP | FP | FN | P | P 95% CI | R | R 95% CI | F1 |
|---|---|---|---|---|---|---|---|---|---|---|
| code | 44 | 44 | 44 | 0 | 0 | 100.0% | 92.0% – 100.0% | 100.0% | 92.0% – 100.0% | 100.0% |
| hinglish | 57 | 57 | 57 | 0 | 0 | 100.0% | 93.7% – 100.0% | 100.0% | 93.7% – 100.0% | 100.0% |
| json | 52 | 52 | 52 | 0 | 0 | 100.0% | 93.1% – 100.0% | 100.0% | 93.1% – 100.0% | 100.0% |
| near_miss | 0 | 0 | 0 | 0 | 0 | 0.0% | 0.0% – 100.0% | 0.0% | 0.0% – 100.0% | 0.0% |
| plain | 57 | 57 | 57 | 0 | 0 | 100.0% | 93.7% – 100.0% | 100.0% | 93.7% – 100.0% | 100.0% |

## Latency per call (ms)

| path | calls | median | p95 | max |
|---|---|---|---|---|
| deterministic | 286 | 0.04 | 0.08 | 0.21 |

Percentiles use nearest-rank. Latency is wall-clock around one `detect()` call on this machine, so it is not comparable across hosts.

## What this does NOT measure

- Synthetic data only. Every sample in this corpus is written by hand or generated for the test set. It is not a sample of real traffic.
- Real traffic is unevaluated. No production request, log or user text was used here.
- Adversarial evasion is unevaluated. No one tried to defeat the detector with encoding tricks, splitting, homoglyphs or prompt injection.
- Languages outside the corpus are unevaluated. Only the languages that appear in the corpus were tested.
