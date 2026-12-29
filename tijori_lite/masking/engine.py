"""Masking engine: resolve findings and apply policy actions.

Security/behavior notes:
- Overlap resolution happens before acting.
- Blocked results return text="" so sensitive content cannot leak by accident.
- Mask replacements are applied from the end to keep offsets valid.
- Vault handles safe, single-pass restoration of only its own tokens.
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable

from tijori_lite.contracts import Action, Finding, MaskResult, PolicyLike
from tijori_lite.masking.vault import Vault

_ACTION_RANK: dict[str, int] = {"block": 3, "mask": 2, "allow": 1}
_MIN_PROPAGATION_CHARS = 2


def _norm_action(action: Action | str) -> str:
    return str(action).lower()


def _action_rank(action: Action | str) -> int:
    # Be defensive; unknown actions rank lowest (should not happen with validated policy).
    return _ACTION_RANK.get(_norm_action(action), 0)


def _is_real_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_valid_finding(f: Finding, text_len: int) -> bool:
    # Defensively ignore zero-length, out-of-range, or non-integer findings.
    # Offsets are authoritative; f.value is never trusted for masking.
    if not _is_real_int(f.start) or not _is_real_int(f.end):
        return False
    start, end = f.start, f.end
    if start < 0 or end < 0 or start >= end or end > text_len:
        return False
    return isinstance(f.entity_type, str) and bool(f.entity_type)


def _safe_score(f: Finding) -> float:
    try:
        score = float(getattr(f, "score", 0.0))
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(score):
        return 0.0
    return score


def _resolve_overlaps(findings: list[tuple[Finding, Action]]) -> list[tuple[Finding, Action]]:
    """Resolve overlaps among kept findings.

    Input is a list of (finding, action) pairs that are otherwise valid.
    Rules (for overlapping findings): keep the one whose action is strictest
    (BLOCK > MASK > ALLOW), then the longer span, then the higher score, then the
    earlier start. Drop the rest.

    Non-overlapping findings are preserved.
    """
    if not findings:
        return []

    # Sort by start for sweep; secondary keys keep deterministic order.
    findings_sorted = sorted(
        findings,
        key=lambda fa: (
            fa[0].start,
            -(fa[0].end - fa[0].start),
            -_action_rank(fa[1]),
            -_safe_score(fa[0]),
            fa[0].end,
        ),
    )

    kept: list[tuple[Finding, Action]] = []
    cluster: list[tuple[Finding, Action]] = []
    cluster_end = -1

    def _flush_cluster(items: list[tuple[Finding, Action]]) -> None:
        if not items:
            return
        # Greedy resolution within an overlap cluster.
        # We may need to keep multiple non-overlapping items from the cluster
        # (e.g. A overlaps B overlaps C but A and C don't overlap) — but spec
        # states "for overlapping findings keep..." so resolve conflicts pairwise by
        # selecting winners and dropping losers that overlap a chosen winner.
        remaining = list(items)
        selected: list[tuple[Finding, Action]] = []
        while remaining:
            # Pick best candidate.
            best_idx = 0
            for i in range(1, len(remaining)):
                if _is_better(remaining[i], remaining[best_idx]):
                    best_idx = i
            winner = remaining.pop(best_idx)
            selected.append(winner)
            # Drop anything that overlaps the winner.
            winner_start, winner_end = winner[0].start, winner[0].end
            new_remaining: list[tuple[Finding, Action]] = []
            for cand in remaining:
                if _overlaps(winner_start, winner_end, cand[0].start, cand[0].end):
                    # drop loser
                    continue
                new_remaining.append(cand)
            remaining = new_remaining
        # Keep selected in textual order for downstream application.
        selected.sort(key=lambda fa: (fa[0].start, fa[0].end))
        kept.extend(selected)

    for item in findings_sorted:
        start, end = item[0].start, item[0].end
        if not cluster:
            cluster = [item]
            cluster_end = end
            continue
        # Overlap with current cluster?
        if start < cluster_end:
            cluster.append(item)
            cluster_end = max(cluster_end, end)
        else:
            _flush_cluster(cluster)
            cluster = [item]
            cluster_end = end

    _flush_cluster(cluster)
    # Ensure global order.
    kept.sort(key=lambda fa: (fa[0].start, fa[0].end))
    return kept


def _overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    # Half-open intervals [start, end) overlap when start < other_end and other_start < end.
    return a_start < b_end and b_start < a_end


def _is_better(candidate: tuple[Finding, Action], current: tuple[Finding, Action]) -> bool:
    """Return True if candidate is preferred over current by the spec rule."""
    cand_f, cand_a = candidate
    cur_f, cur_a = current
    cand_rank = _action_rank(cand_a)
    cur_rank = _action_rank(cur_a)
    if cand_rank != cur_rank:
        return cand_rank > cur_rank
    cand_len = cand_f.end - cand_f.start
    cur_len = cur_f.end - cur_f.start
    if cand_len != cur_len:
        return cand_len > cur_len
    cand_score = _safe_score(cand_f)
    cur_score = _safe_score(cur_f)
    if cand_score != cur_score:
        return cand_score > cur_score
    if cand_f.start != cur_f.start:
        return cand_f.start < cur_f.start
    # Stable tie-breaker: prefer earlier end (narrower) not needed, but keep deterministic.
    return cand_f.end < cur_f.end


def _is_word_char(ch: str) -> bool:
    return ch == "_" or ch.isalnum()


def _source_priority(pair: tuple[Finding, Action]) -> tuple[int, str, int, int]:
    finding, action = pair
    return (-_action_rank(action), finding.entity_type, finding.start, finding.end)


def _propagate_masked_values(
    text: str, resolved: list[tuple[Finding, Action]]
) -> list[tuple[Finding, Action]]:
    """Return derived findings for repeated occurrences of masked values.

    Only exact, case-sensitive slice matches of kept MASK findings are used.
    Values shorter than two characters or made only of whitespace are skipped.
    Existing resolved spans are skipped so they are not counted twice.
    """
    sources: dict[str, tuple[Finding, Action]] = {}
    for pair in resolved:
        finding, action = pair
        if _norm_action(action) != "mask":
            continue
        value = text[finding.start:finding.end]
        if len(value) < _MIN_PROPAGATION_CHARS or not value.strip():
            continue
        current = sources.get(value)
        if current is None or _source_priority(pair) < _source_priority(current):
            sources[value] = pair
    if not sources:
        return []

    parts: list[str] = []
    for value in sorted(sources, key=lambda item: (-len(item), item)):
        escaped = re.escape(value)
        if _is_word_char(value[0]):
            escaped = r"(?<!\w)" + escaped
        if _is_word_char(value[-1]):
            escaped = escaped + r"(?!\w)"
        parts.append(escaped)
    pattern = re.compile("|".join(parts))

    resolved_spans = [(finding.start, finding.end) for finding, _ in resolved]
    extra: list[tuple[Finding, Action]] = []
    span_index = 0
    for match in pattern.finditer(text):
        start, end = match.start(), match.end()
        if start == end:
            continue
        while (
            span_index < len(resolved_spans)
            and resolved_spans[span_index][1] <= start
        ):
            span_index += 1
        if span_index < len(resolved_spans):
            existing_start, existing_end = resolved_spans[span_index]
            if existing_start <= start and end <= existing_end:
                # Already covered by a kept finding; do not count it twice.
                continue
        source_finding, source_action = sources[match.group(0)]
        derived = Finding(
            entity_type=source_finding.entity_type,
            start=start,
            end=end,
            score=source_finding.score,
            source=source_finding.source,
        )
        extra.append((derived, source_action))
    return extra


def resolve_findings(
    text: str,
    findings: Iterable[Finding],
    policy: PolicyLike,
) -> list[tuple[Finding, Action]]:
    """Validate findings, propagate masked values and resolve overlaps.

    Effective findings include repeated occurrences of values whose resolved
    action is MASK. Blocked requests skip propagation and keep the original
    resolved findings.
    """
    text_len = len(text)
    valid: list[tuple[Finding, Action]] = []
    for finding in findings:
        if not _is_valid_finding(finding, text_len):
            continue
        action = policy.action_for(finding.entity_type)
        valid.append((finding, action))

    resolved = _resolve_overlaps(valid)
    if any(_norm_action(action) == "block" for _, action in resolved):
        return resolved
    extra = _propagate_masked_values(text, resolved)
    if not extra:
        return resolved
    return _resolve_overlaps([*resolved, *extra])


def apply_policy(
    text: str,
    findings: Iterable[Finding],
    policy: PolicyLike,
    vault: Vault,
    *,
    resolved: list[tuple[Finding, Action]] | None = None,
) -> MaskResult:
    """Apply policy actions to findings over text.

    Returns a MaskResult. If any kept finding is BLOCK, result is blocked and
    text is "" (to avoid accidental leakage). Masked findings are replaced with
    vault-issued placeholders. Pass ``resolved`` when the caller already called
    :func:`resolve_findings` for the same text and findings.
    """
    if resolved is None:
        resolved = resolve_findings(text, findings, policy)

    # Counts include every kept finding by entity_type (including allow).
    counts: dict[str, int] = {}
    for f, _action in resolved:
        counts[f.entity_type] = counts.get(f.entity_type, 0) + 1

    blocked_types = sorted(
        {f.entity_type for f, action in resolved if _norm_action(action) == "block"}
    )
    blocked = len(blocked_types) > 0

    if blocked:
        # Do not produce masked text; return empty string so it cannot leak by accident.
        return MaskResult(
            text="",
            blocked=True,
            blocked_types=blocked_types,
            counts=counts,
            masked_count=0,
        )

    # Apply MASK replacements from end to start so offsets remain valid.
    # ALLOW findings are left as-is.
    masked_count = 0
    out = text
    for f, action in sorted(resolved, key=lambda fa: fa[0].start, reverse=True):
        if _norm_action(action) != "mask":
            continue
        placeholder = vault._issue(f.entity_type, text[f.start:f.end])
        out = out[: f.start] + placeholder + out[f.end :]
        masked_count += 1

    return MaskResult(
        text=out,
        blocked=False,
        blocked_types=[],
        counts=counts,
        masked_count=masked_count,
    )
