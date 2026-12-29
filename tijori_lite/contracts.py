# tijori_lite/contracts.py  — FROZEN v1
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol, runtime_checkable

ENTITY_TYPES = (
    # Indian identifiers
    "AADHAAR", "PAN", "GSTIN", "IFSC", "UPI_ID", "IN_MOBILE",
    # generic
    "EMAIL",
    # personal / document fields
    "PERSON", "ADDRESS", "DOB", "GENDER",
    # secrets
    "AWS_ACCESS_KEY", "AWS_SECRET_KEY", "GITHUB_TOKEN",
    "OPENAI_KEY", "ANTHROPIC_KEY", "JWT", "PEM_PRIVATE_KEY",
)

class Action(str, Enum):
    MASK = "mask"
    BLOCK = "block"
    ALLOW = "allow"

class Decision(str, Enum):          # value stored in audit.decision
    ALLOWED = "allowed"             # nothing found, or everything found was `allow`
    MASKED = "masked"
    BLOCKED = "blocked"
    REJECTED_AUTH = "rejected_auth"
    REJECTED_INVALID = "rejected_invalid"
    REJECTED_OVERSIZE = "rejected_oversize"
    REJECTED_DETECTOR_ERROR = "rejected_detector_error"
    UPSTREAM_ERROR = "upstream_error"

@dataclass(frozen=True)
class Finding:
    entity_type: str                # one of ENTITY_TYPES
    start: int                      # char offset, inclusive
    end: int                        # char offset, exclusive
    score: float = 1.0
    source: str = "rules"           # "rules" | "presidio" | "gliner"
    # NOTE: deliberately NO field holding the matched text.

class DetectorError(Exception): ...   # message must never contain matched text
class PolicyError(Exception): ...     # raised for invalid / unreadable policy

@runtime_checkable
class Detector(Protocol):
    def detect(self, text: str) -> list[Finding]: ...   # raises DetectorError on failure

@runtime_checkable
class PolicyLike(Protocol):
    default_action: Action
    def action_for(self, entity_type: str) -> Action: ...

@dataclass
class MaskResult:
    text: str                       # text to forward (masked)
    counts: dict[str, int]          # entity_type -> number of findings seen (incl. allow)
    blocked: bool                   # True if ANY finding's action is BLOCK
    blocked_types: list[str]        # entity types that triggered the block
    masked_count: int = 0           # number of replacements made

@dataclass
class AuditRecord:
    ts: str                         # ISO-8601 UTC, e.g. 2026-12-15T10:21:03Z
    key_id: str | None              # API key id, None if unauthenticated
    entity_counts: dict[str, int]   # entity_type -> count (metadata only)
    decision: Decision
    latency_ms: float

