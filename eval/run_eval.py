"""Evaluate the tijori_lite detector on a labelled corpus.

Usage
-----
python -m eval.run_eval --corpus eval/sample_stub.jsonl
python -m eval.run_eval --neural

Outputs ``eval/results.json`` and ``eval/REPORT.md`` (or the ``--out-dir``).
The report holds counts and metrics only. It never includes sample text.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import sys
import time
import traceback
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from eval import metrics

DEFAULT_CORPUS = Path("tests/detection/fixtures/synthetic_samples.jsonl")
STUB_CORPUS = Path("eval/sample_stub.jsonl")
MATCH_RULE_TEXT = (
    "A prediction is a true positive when entity_type matches and the span "
    "IoU with the gold span is >= 0.5. Matching is one-to-one and greedy. "
    "Unmatched predictions are false positives; unmatched gold spans are "
    "false negatives."
)
NOT_MEASURED = [
    "Synthetic data only. Every sample in this corpus is written by hand or "
    "generated for the test set. It is not a sample of real traffic.",
    "Real traffic is unevaluated. No production request, log or user text was "
    "used here.",
    "Adversarial evasion is unevaluated. No one tried to defeat the detector "
    "with encoding tricks, splitting, homoglyphs or prompt injection.",
    "Languages outside the corpus are unevaluated. Only the languages that "
    "appear in the corpus were tested.",
]


# --- corpus -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Sample:
    text: str
    labels: tuple[metrics.Span, ...]
    tags: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Prediction:
    entity_type: str
    start: int
    end: int


class CorpusError(ValueError):
    """Raised when the corpus file is missing or malformed."""


def load_corpus(path: Path) -> list[Sample]:
    if not path.is_file():
        raise CorpusError(f"corpus not found: {path}")
    samples: list[Sample] = []
    with path.open("r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise CorpusError(f"{path}:{lineno}: bad JSON") from exc
            if not isinstance(row, dict):
                raise CorpusError(f"{path}:{lineno}: row is not an object")
            text = row.get("text")
            if not isinstance(text, str):
                raise CorpusError(f"{path}:{lineno}: missing text")
            labels = row.get("labels", [])
            if not isinstance(labels, list):
                raise CorpusError(f"{path}:{lineno}: labels is not a list")
            spans: list[metrics.Span] = []
            for item in labels:
                if not isinstance(item, dict):
                    raise CorpusError(f"{path}:{lineno}: label is not an object")
                etype = item.get("entity_type")
                start = item.get("start")
                end = item.get("end")
                if not isinstance(etype, str) or not etype:
                    raise CorpusError(f"{path}:{lineno}: label has no entity_type")
                if not isinstance(start, int) or not isinstance(end, int):
                    raise CorpusError(f"{path}:{lineno}: label span is not an int")
                if start < 0 or end > len(text) or start >= end:
                    raise CorpusError(f"{path}:{lineno}: label span is out of range")
                spans.append(metrics.Span(etype, start, end))
            tags = row.get("tags", [])
            if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
                raise CorpusError(f"{path}:{lineno}: tags is not a list of strings")
            samples.append(Sample(text=text, labels=tuple(spans), tags=tuple(tags)))
    if not samples:
        raise CorpusError(f"corpus is empty: {path}")
    return samples


# --- detectors --------------------------------------------------------------


class FakeDetector:
    """Stand-in detector. NOT a real detector, NOT P2's code.

    It exists so the harness can run before P2's detection package is merged.
    It uses a few regular expressions and knows nothing about Hinglish, code or
    JSON context. Any number it produces says nothing about the real product.
    """

    NAME = "FakeDetector (stand-in, P2 detection package not merged)"

    _PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
        ("AADHAAR", re.compile(r"\b\d{4}\s\d{4}\s\d{4}\b")),
        ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
        ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
        ("JWT", re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]+\b")),
        ("IFSC", re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")),
        ("UPI_ID", re.compile(r"\b[\w.-]+@(?:okaxis|okhdfcbank|oksbi|ybl|paytm)\b")),
        ("IN_MOBILE", re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")),
    )

    def detect(self, text: str) -> list[Prediction]:
        found: list[Prediction] = []
        for etype, pattern in self._PATTERNS:
            for m in pattern.finditer(text):
                found.append(Prediction(etype, m.start(), m.end()))
        return found


def _coerce_predictions(raw: Any) -> list[Prediction]:
    """Accept objects (attributes) or dicts from the real detector."""
    out: list[Prediction] = []
    for item in raw:
        if isinstance(item, dict):
            etype = item.get("entity_type")
            start = item.get("start")
            end = item.get("end")
        else:
            etype = getattr(item, "entity_type", None)
            start = getattr(item, "start", None)
            end = getattr(item, "end", None)
        if not isinstance(etype, str):
            continue
        if not isinstance(start, int) or not isinstance(end, int):
            continue
        out.append(Prediction(etype, start, end))
    return out


class _DetectAdapter:
    def __init__(self, detector: Any) -> None:
        self._detector = detector

    def detect(self, text: str) -> list[Prediction]:
        return _coerce_predictions(self._detector.detect(text))


def build(args: argparse.Namespace) -> tuple[Any, str, list[str]]:
    """Return (detector, name, warnings)."""
    warnings: list[str] = []
    try:
        from tijori_lite.detection import build_detector  # type: ignore[import-not-found]
    except Exception:
        build_detector = None  # type: ignore[assignment]
        warnings.append(
            "P2 detection package is not available (tijori_lite.detection "
            "could not be imported). Using FakeDetector. ALL DETECTION NUMBERS "
            "BELOW ARE FROM A STAND-IN AND SAY NOTHING ABOUT THE REAL DETECTOR."
        )
        print("=" * 78, file=sys.stderr)
        print("WARNING: P2 detection package not found.", file=sys.stderr)
        print("Using FakeDetector. These numbers are NOT real detector results.", file=sys.stderr)
        print("=" * 78, file=sys.stderr)
        return _DetectAdapter(FakeDetector()), FakeDetector.NAME, warnings

    try:
        detector = build_detector(neural=bool(args.neural))
    except Exception as exc:  # extras missing for the neural path
        if not args.neural:
            raise
        warnings.append(
            f"Neural path unavailable ({type(exc).__name__}); neural latency "
            "and neural metrics were skipped."
        )
        detector = build_detector(neural=False)
        name = "tijori_lite.detection.build_detector(neural=False)"
    else:
        name = f"tijori_lite.detection.build_detector(neural={bool(args.neural)})"
    return _DetectAdapter(detector), name, warnings


# --- evaluation -------------------------------------------------------------


def _timed_detect(detector: Any, text: str) -> tuple[list[Prediction], float]:
    t0 = time.perf_counter()
    preds = detector.detect(text)
    elapsed = (time.perf_counter() - t0) * 1000.0
    return preds, elapsed


def evaluate_run(detector: Any, samples: list[Sample]) -> dict[str, Any]:
    latencies: list[float] = []
    overall = [0, 0, 0]  # tp, n_pred, n_gold
    per_type: dict[str, list[int]] = {}
    per_tag: dict[str, list[int]] = {}
    failures = 0

    for sample in samples:
        try:
            preds, elapsed = _timed_detect(detector, sample.text)
        except Exception:
            failures += 1
            traceback.print_exc(file=sys.stderr)
            preds, elapsed = [], 0.0
        latencies.append(elapsed)

        pred_spans = [metrics.Span(p.entity_type, p.start, p.end) for p in preds]
        tp, fps, fns = metrics.match_spans(list(sample.labels), pred_spans)

        overall[0] += tp
        overall[1] += len(pred_spans)
        overall[2] += len(sample.labels)

        types = {s.entity_type for s in sample.labels} | {s.entity_type for s in pred_spans}
        for etype in types:
            g = [s for s in sample.labels if s.entity_type == etype]
            p = [s for s in pred_spans if s.entity_type == etype]
            t, _f, _n = metrics.match_spans(g, p)
            bucket = per_type.setdefault(etype, [0, 0, 0])
            bucket[0] += t
            bucket[1] += len(p)
            bucket[2] += len(g)

        for tag in sample.tags:
            bucket = per_tag.setdefault(tag, [0, 0, 0])
            bucket[0] += tp
            bucket[1] += len(pred_spans)
            bucket[2] += len(sample.labels)

    return {
        "overall": metrics.type_stats(*overall),
        "per_type": {k: metrics.type_stats(*v) for k, v in sorted(per_type.items())},
        "slices": {k: metrics.type_stats(*v) for k, v in sorted(per_tag.items())},
        "latency": metrics.summarize_latency(latencies),
        "errors": failures,
    }


# --- machine info -----------------------------------------------------------


def _cpu_model() -> str:
    if os.name == "nt":
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            )
            with key:
                value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if value:
                    return str(value).strip()
        except Exception:
            pass
    return platform.processor() or platform.machine() or "unknown"


def machine_info() -> dict[str, Any]:
    return {
        "cpu_model": _cpu_model(),
        "cpu_count": os.cpu_count(),
        "platform": platform.platform(),
        "python_version": platform.python_version(),
    }


# --- report -----------------------------------------------------------------


def _pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def _ci(pair: list[float] | tuple[float, float]) -> str:
    return f"{_pct(pair[0])} – {_pct(pair[1])}"


def _metric_table(rows: dict[str, dict[str, Any]], label: str) -> list[str]:
    out = [
        f"| {label} | n gold | n pred | TP | FP | FN | P | P 95% CI | R | R 95% CI | F1 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, s in rows.items():
        out.append(
            "| {name} | {g} | {p} | {tp} | {fp} | {fn} | {prec} | {pci} | {rec} | {rci} | {f1} |".format(
                name=name,
                g=s["n_gold"],
                p=s["n_pred"],
                tp=s["tp"],
                fp=s["fp"],
                fn=s["fn"],
                prec=_pct(s["precision"]),
                pci=_ci(s["precision_ci"]),
                rec=_pct(s["recall"]),
                rci=_ci(s["recall_ci"]),
                f1=_pct(s["f1"]),
            )
        )
    if not rows:
        out.append("| (none) | 0 | 0 | 0 | 0 | 0 | – | – | – | – | – |")
    return out


def render_report(results: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# Eval report")
    lines.append("")
    for warning in results["warnings"]:
        lines.append(f"> **WARNING:** {warning}")
        lines.append("")
    if not results["warnings"]:
        lines.append("> Detector: real `tijori_lite.detection.build_detector`.")
        lines.append("")

    lines.append("## Setup")
    lines.append("")
    lines.append(f"- Generated (UTC): {results['generated_at']}")
    lines.append(f"- Detector: `{results['detector']['name']}`")
    lines.append(f"- Corpus: `{results['corpus']['file_name']}` ({results['corpus']['rows']} rows)")
    lines.append(f"- Python: {results['machine']['python_version']}")
    lines.append(
        f"- CPU: {results['machine']['cpu_model']} ({results['machine']['cpu_count']} logical cores)"
    )
    lines.append(f"- Platform: {results['machine']['platform']}")
    lines.append(f"- Samples with a detector error: {results['errors']}")
    lines.append("")
    lines.append(f"**Matching rule.** {results['match_rule']}")
    lines.append("")
    lines.append(
        "**Interval method.** Wilson score interval at 95% for precision and "
        "recall. Interval width grows with small counts; read it before "
        "comparing numbers."
    )
    lines.append("")

    lines.append("## Overall")
    lines.append("")
    lines.extend(_metric_table({"ALL": results["overall"]}, "scope"))
    lines.append("")

    lines.append("## Per entity type")
    lines.append("")
    lines.extend(_metric_table(results["per_type"], "entity type"))
    lines.append("")

    lines.append("## Slices by tag")
    lines.append("")
    lines.extend(_metric_table(results["slices"], "tag"))
    lines.append("")

    lines.append("## Latency per call (ms)")
    lines.append("")
    lines.append("| path | calls | median | p95 | max |")
    lines.append("|---|---|---|---|---|")
    for path_name, lat in results["latency"].items():
        if lat["n"] == 0:
            lines.append(f"| {path_name} | 0 | – | – | – |")
        else:
            lines.append(
                f"| {path_name} | {lat['n']} | {lat['median']:.2f} | "
                f"{lat['p95']:.2f} | {lat['max']:.2f} |"
            )
    lines.append("")
    lines.append(
        "Percentiles use nearest-rank. Latency is wall-clock around one "
        "`detect()` call on this machine, so it is not comparable across hosts."
    )
    lines.append("")

    lines.append("## What this does NOT measure")
    lines.append("")
    for item in results["not_measured"]:
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


# --- main -------------------------------------------------------------------


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m eval.run_eval",
        description="Evaluate detection quality and latency on a labelled corpus.",
    )
    parser.add_argument(
        "--corpus",
        default=None,
        help=f"JSONL corpus (default: {DEFAULT_CORPUS}, else {STUB_CORPUS})",
    )
    parser.add_argument(
        "--neural",
        action="store_true",
        help="also run the neural path and report its latency separately",
    )
    parser.add_argument(
        "--out-dir",
        default="eval",
        help="directory for results.json and REPORT.md (default: eval)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.corpus:
        corpus_path = Path(args.corpus)
    elif DEFAULT_CORPUS.is_file():
        corpus_path = DEFAULT_CORPUS
    else:
        corpus_path = STUB_CORPUS

    try:
        samples = load_corpus(corpus_path)
    except CorpusError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    detector, detector_name, warnings = build(args)

    primary = evaluate_run(detector, samples)

    latency: dict[str, dict[str, Any]] = {"deterministic": primary["latency"]}
    if args.neural:
        try:
            from tijori_lite.detection import build_detector  # type: ignore[import-not-found]

            neural_detector = _DetectAdapter(build_detector(neural=True))
            neural_run = evaluate_run(neural_detector, samples)
            latency["neural"] = neural_run["latency"]
        except Exception as exc:
            warnings.append(
                f"Neural path skipped ({type(exc).__name__}). Latency for the "
                "neural path was not measured."
            )
            latency["neural"] = {"n": 0, "median": 0.0, "p95": 0.0, "max": 0.0}

    results = {
        "generated_at": datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z"),
        "detector": {"name": detector_name, "neural_requested": bool(args.neural)},
        "corpus": {
            "file_name": corpus_path.name,
            "rows": len(samples),
            "tags": sorted({t for s in samples for t in s.tags}),
        },
        "match_rule": MATCH_RULE_TEXT,
        "machine": machine_info(),
        "overall": primary["overall"],
        "per_type": primary["per_type"],
        "slices": primary["slices"],
        "latency": latency,
        "errors": primary["errors"],
        "warnings": warnings,
        "not_measured": NOT_MEASURED,
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps(results, indent=2, sort_keys=False) + "\n", encoding="utf-8"
    )
    (out_dir / "REPORT.md").write_text(render_report(results), encoding="utf-8")

    ov = results["overall"]
    print(f"corpus: {corpus_path} ({len(samples)} rows)")
    print(f"detector: {detector_name}")
    print(
        "overall: "
        f"P={ov['precision']:.3f} R={ov['recall']:.3f} F1={ov['f1']:.3f} "
        f"(tp={ov['tp']}, pred={ov['n_pred']}, gold={ov['n_gold']})"
    )
    det = results["latency"]["deterministic"]
    print(
        f"latency deterministic (ms): median={det['median']:.2f} "
        f"p95={det['p95']:.2f} max={det['max']:.2f}"
    )
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    print(f"wrote {out_dir / 'results.json'} and {out_dir / 'REPORT.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
