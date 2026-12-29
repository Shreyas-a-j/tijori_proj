"""Regex + validator + context-keyword detector implementing the frozen contract."""

from __future__ import annotations

from collections.abc import Callable

from tijori_lite.contracts import Detector, DetectorError, Finding
from tijori_lite.detection import document_fields, patterns, validators

MAX_INPUT_LEN = 1_048_576
_CONTEXT_WINDOW = 80

# Entity -> context keywords that must appear within ``_CONTEXT_WINDOW`` chars
# of a candidate before it is emitted. Lower-cased for comparison.
_CONTEXT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "AWS_SECRET_KEY": ("aws_secret_access_key", "secret_access_key", "aws_secret"),
}

_DETECTORS: tuple[tuple[str, Callable[[str], bool] | None], ...] = tuple(
    (entity_type, validators.VALIDATORS.get(entity_type))
    for entity_type in patterns.PATTERNS
)


def _has_context(text: str, start: int, end: int, keywords: tuple[str, ...]) -> bool:
    window = text[max(0, start - _CONTEXT_WINDOW) : min(len(text), end + _CONTEXT_WINDOW)]
    lowered = window.lower()
    return any(keyword in lowered for keyword in keywords)


class RuleDetector(Detector):
    """Rule-based detector for structured entity types.

    Findings carry character offsets and a score only; the matched text is never
    stored. Overlapping findings are allowed and left for the policy layer to
    resolve.
    """

    def detect(self, text: str) -> list[Finding]:
        """Return findings for ``text``, sorted by start offset.

        Raises ``DetectorError`` on oversized input or any internal failure. The
        exception message never contains the input or matched text.
        """
        try:
            if len(text) > MAX_INPUT_LEN:
                raise DetectorError("input exceeds detection limit")

            findings: list[Finding] = []
            for entity_type, validator in _DETECTORS:
                pattern = patterns.PATTERNS[entity_type]
                keywords = _CONTEXT_KEYWORDS.get(entity_type, ())
                for match in pattern.finditer(text):
                    start, end = match.start(), match.end()
                    if end <= start:
                        continue
                    candidate = match.group(0)
                    if validator is not None and not validator(candidate):
                        continue
                    if keywords and not _has_context(text, start, end, keywords):
                        continue
                    findings.append(Finding(entity_type=entity_type, start=start, end=end))

            findings.extend(document_fields.detect_labeled_fields(text))
            findings.sort(key=lambda finding: (finding.start, finding.end, finding.entity_type))
            return findings
        except DetectorError:
            raise
        except Exception:
            raise DetectorError("rule detection failed") from None
