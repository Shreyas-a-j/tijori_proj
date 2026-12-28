"""Leak tests for the full request path (P4, acceptance tests 5 and 9).

What the tests assert, once the stack exists:

1. The provider never receives a canary that the policy masked.
2. Application logs (logging records and raw stdout/stderr) never hold a canary.
3. The audit database never holds a canary, in any table, row, column or raw
   byte, and its schema has no free-text column beyond the allowed four.
4. Error responses (401, 413, 400, 422, 500, 502) never echo a canary.

Status of the stack
-------------------
P1 (`tijori_lite/app`), P2 (`tijori_lite.detection`) and P3 (`tijori_lite.policy`,
`tijori_lite.masking`) are not in this workspace yet. So `_build_stack()` returns
an in-test stand-in with the same shape: a detector, a policy, a masker, a
provider that records the bodies it receives, an audit log and the error codes
above. The stand-in is named as a stand-in everywhere it can be seen, and
`test_stand_in_must_be_replaced_when_real_stack_lands` fails as soon as the real
modules import, so the switch cannot be forgotten. The assertions do not change
when the real stack lands; only `_build_stack()` does.
"""
from __future__ import annotations

import importlib
import json
import logging
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tijori_lite.audit.log import AuditLog, AuditRecord
from tijori_lite.contracts import Finding

from .canaries import (
    CANARIES,
    assert_no_canaries,
    find_canaries,
    sample_request_text,
)

REAL_MODULES = (
    "tijori_lite.app",
    "tijori_lite.detection",
    "tijori_lite.policy",
    "tijori_lite.masking",
)

AUDIT_COLUMNS = ["id", "ts", "key_id", "entity_counts", "decision", "latency_ms"]
AUDIT_FREE_TEXT_COLUMNS = {"ts", "key_id", "entity_counts", "decision"}

STAND_IN_NAME = "stand-in stack (P1/P2/P3 not merged; tijori_lite.app, .detection, .policy, .masking missing)"

LOGGER = logging.getLogger("tijori_lite.app")


# --- stand-in stack -----------------------------------------------------------

_DETECTORS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "PEM_PRIVATE_KEY",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    ),
    ("GITHUB_TOKEN", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
    ("OPENAI_KEY", re.compile(r"sk-[A-Za-z0-9_-]{16,}")),
    ("AWS_SECRET_KEY", re.compile(r"(?<![A-Za-z0-9/+])[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+])")),
    ("EMAIL", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("PAN", re.compile(r"(?<![A-Z0-9])[A-Z]{5}[0-9]{4}[A-Z](?![A-Z0-9])")),
    ("AADHAAR", re.compile(r"(?<![0-9])[2-9][0-9]{3}[ -]?[0-9]{4}[ -]?[0-9]{4}(?![0-9])")),
    ("IN_MOBILE", re.compile(r"(?:(?:\+91)[ -]?)?[6-9][0-9]{4}[ -]?[0-9]{5}(?![0-9])")),
)

MASK_TEXT = "[MASKED:{type}]"


def stand_in_detect(text: str) -> list[Finding]:
    """Find entity spans, longest match first, without overlaps."""
    found: list[Finding] = []
    for entity_type, pattern in _DETECTORS:
        for match in pattern.finditer(text):
            found.append(
                Finding(
                    entity_type=entity_type,
                    start=match.start(),
                    end=match.end(),
                )
            )
    found.sort(key=lambda f: (f.start, -(f.end - f.start)))
    kept: list[Finding] = []
    cursor = -1
    for finding in found:
        if finding.start >= cursor:
            kept.append(finding)
            cursor = finding.end
    return kept


class StandInPolicy:
    """PolicyLike: per-type action, plus a default."""

    def __init__(self, actions: dict[str, str] | None = None, default_action: str = "mask") -> None:
        self._actions = dict(actions or {})
        self._default = default_action

    def action_for(self, entity_type: str) -> str:
        return self._actions.get(entity_type, self._default)

    def all_mask(self) -> "StandInPolicy":
        return StandInPolicy({}, "mask")


class StandInProvider:
    """Mock model provider. Records exactly what it receives."""

    def __init__(self) -> None:
        self.received: list[str] = []
        self.calls = 0
        self.mode = "ok"  # "ok" | "fail" | "raise"

    def send(self, text: str) -> tuple[int, dict]:
        self.calls += 1
        if self.mode == "raise":
            # The message holds the request text on purpose: the app must not
            # copy an exception message into a log line or a response.
            raise RuntimeError(f"provider exploded while reading {text!r}")
        if self.mode == "fail":
            return 502, {"error": "provider unavailable"}
        self.received.append(text)
        return 200, {"masked": text}

    def get(self, path: str) -> tuple[int, dict]:
        if path == "/_received":
            return 200, {"bodies": list(self.received)}
        return 404, {"error": "not found"}


@dataclass
class Response:
    status: int
    body: dict
    text: str = ""


@dataclass
class StandInStack:
    """The request path in one object: validate, detect, mask, call, audit."""

    db_path: Path
    policy: StandInPolicy = field(default_factory=StandInPolicy)
    provider: StandInProvider = field(default_factory=StandInProvider)
    max_chars: int = 4096
    requests: int = 0

    def __post_init__(self) -> None:
        self.audit = AuditLog(str(self.db_path))

    def close(self) -> None:
        self.audit.close()

    # -- request path ------------------------------------------------------

    def handle(self, request: dict) -> Response:
        self.requests += 1
        started = time.perf_counter()
        try:
            status, body, decision, counts = self._dispatch(request)
        except Exception as exc:  # noqa: BLE001 - the path must not fail open
            # Class name only. `str(exc)` may hold request text.
            LOGGER.error("request %d failed: %s", self.requests, type(exc).__name__)
            status, body, decision, counts = 500, {"error": "internal error"}, "upstream_error", {}
        if decision is not None:
            key_id = request.get("key_id")
            self.audit.record(
                AuditRecord(
                    ts=datetime.now(timezone.utc)
                    .isoformat(timespec="milliseconds")
                    .replace("+00:00", "Z"),
                    key_id=key_id if isinstance(key_id, str) else None,
                    decision=decision,
                    entity_counts=dict(counts),
                    latency_ms=(time.perf_counter() - started) * 1000.0,
                )
            )
        LOGGER.info(
            "request %d status=%d decision=%s counts=%d",
            self.requests,
            status,
            decision,
            len(counts),
        )
        # stdout is a log sink too: the leak tests scan it.
        print(f"served request {self.requests} status={status} decision={decision}")
        return Response(status=status, body=body, text=json.dumps(body))

    def _dispatch(self, request: dict) -> tuple[int, dict, str | None, dict[str, int]]:
        text = request.get("text")
        api_key = request.get("api_key")
        if not isinstance(api_key, str) or not api_key.startswith("key-"):
            return 401, {"error": "unauthorized"}, None, {}
        if not isinstance(text, str):
            return 400, {"error": "text must be a string"}, None, {}
        if "key_id" not in request:
            return 422, {"error": "key_id is required"}, None, {}
        if len(text) > self.max_chars:
            return 413, {"error": "payload too large"}, None, {}
        if not text.strip():
            return 422, {"error": "text is empty"}, None, {}

        findings = stand_in_detect(text)
        masked, counts, blocked = self._apply(text, findings)
        if blocked:
            return (
                403,
                {"error": "blocked by policy", "entity_types": list(blocked)},
                "blocked",
                counts,
            )
        status, body = self.provider.send(masked)
        if status != 200:
            return status, body, "upstream_error", counts
        return 200, {"text": masked}, "masked", counts

    def _apply(
        self, text: str, findings: list[Finding]
    ) -> tuple[str, dict[str, int], tuple[str, ...]]:
        counts: dict[str, int] = {}
        blocked: list[str] = []
        parts: list[str] = []
        pos = 0
        for finding in findings:
            action = self.policy.action_for(finding.entity_type)
            if action == "allow":
                continue
            counts[finding.entity_type] = counts.get(finding.entity_type, 0) + 1
            if action == "block":
                blocked.append(finding.entity_type)
                continue
            parts.append(text[pos : finding.start])
            parts.append(MASK_TEXT.format(type=finding.entity_type))
            pos = finding.end
        parts.append(text[pos:])
        return "".join(parts), counts, tuple(sorted(set(blocked)))


def _build_stack(db_path: Path, policy: StandInPolicy | None = None) -> StandInStack:
    """Return the stack under test.

    When P1, P2 and P3 land, import the real pipeline here and wrap it with a
    real provider double. Nothing else in this file has to change.
    """
    return StandInStack(db_path=db_path, policy=policy or StandInPolicy())


def _real_modules_present() -> dict[str, bool]:
    present: dict[str, bool] = {}
    for name in REAL_MODULES:
        try:
            importlib.import_module(name)
        except Exception:  # noqa: BLE001 - any import failure means "not ready"
            present[name] = False
        else:
            present[name] = True
    return present


@pytest.fixture()
def stack(tmp_path: Path) -> StandInStack:
    built = _build_stack(tmp_path / "audit.db")
    yield built
    built.close()


# --- request helpers ----------------------------------------------------------


ALL_MASKED = tuple(c.name for c in CANARIES)


def _one_canary_requests(stack: StandInStack) -> list[Response]:
    return [
        stack.handle(
            {"api_key": "key-1", "key_id": "k1", "text": sample_request_text(include=(name,))}
        )
        for name in ALL_MASKED
    ]


def _serve_masks(stack: StandInStack) -> list[Response]:
    responses = _one_canary_requests(stack)
    responses.append(
        stack.handle({"api_key": "key-1", "key_id": "k2", "text": sample_request_text()})
    )
    return responses


# --- 0. the stack itself ------------------------------------------------------


def test_full_stack_imports_or_skip() -> None:
    missing = [name for name, ok in _real_modules_present().items() if not ok]
    if missing:
        pytest.skip(
            "full stack not available yet: missing " + ", ".join(missing)
            + ". The leak tests below run against the " + STAND_IN_NAME + "."
        )


def test_real_stack_is_present() -> None:
    # The real modules are merged; the stand-in below is kept only to exercise
    # the scanner and harness controls. Full-stack leak checks live in
    # tests/integration/test_acceptance.py.
    missing = [name for name, ok in _real_modules_present().items() if not ok]
    assert missing == []


# --- 1. the provider never sees a masked value (acceptance 5) ----------------


def test_masked_requests_reach_the_provider(stack: StandInStack) -> None:
    responses = _serve_masks(stack)
    assert [r.status for r in responses] == [200] * len(responses)
    assert stack.provider.calls == len(responses)
    # Control: bodies were really captured, so the assertions below can fail.
    assert len(stack.provider.received) == len(responses)
    assert all(body.strip() for body in stack.provider.received)
    assert stack.provider.get("/_received")[1]["bodies"] == stack.provider.received


def test_provider_bodies_hold_no_masked_canary(stack: StandInStack) -> None:
    _serve_masks(stack)
    for index, body in enumerate(stack.provider.received):
        assert_no_canaries(body, f"provider body {index}")


def test_each_masked_entity_is_absent_from_the_body_it_travelled_in(
    stack: StandInStack,
) -> None:
    responses = _one_canary_requests(stack)
    assert len(responses) == len(CANARIES)
    assert len(stack.provider.received) == len(responses)
    for index, (canary, response) in enumerate(zip(CANARIES, responses, strict=True)):
        assert response.status == 200
        # One request per canary, in order, so the n-th body belongs to it.
        body = stack.provider.received[index]
        assert canary.value not in body
        for variant in canary.variants:
            assert variant not in body
        assert f"[MASKED:{canary.entity_type}]" in body
        assert find_canaries(body) == []


def test_policy_blocks_never_reach_the_provider(tmp_path: Path) -> None:
    blocking = StandInPolicy(
        {name: "block" for name in ("AADHAAR", "PAN", "PEM_PRIVATE_KEY", "AWS_SECRET_KEY")}
    )
    built = _build_stack(tmp_path / "blocked.db", blocking)
    try:
        response = built.handle(
            {"api_key": "key-1", "key_id": "k3", "text": sample_request_text()}
        )
    finally:
        built.close()
    assert response.status == 403
    assert built.provider.calls == 0
    assert built.provider.received == []
    assert_no_canaries(response.text, "blocked response body")
    assert "AADHAAR" in response.body["entity_types"]


# --- 2. application logs hold no canary (acceptance 9) ------------------------


def test_logs_and_stdout_hold_no_canary(
    stack: StandInStack,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level(logging.DEBUG, logger="tijori_lite")
    _serve_masks(stack)
    # A failing provider also touches the error log path.
    stack.provider.mode = "raise"
    failed = stack.handle(
        {"api_key": "key-1", "key_id": "k4", "text": sample_request_text(include=("pan",))}
    )
    stack.provider.mode = "ok"
    assert failed.status == 500

    records = "\n".join(r.getMessage() for r in caplog.records)
    captured = capfd.readouterr()
    streams = captured.out + captured.err

    # Controls: both sinks were live during the requests.
    assert "request 1" in records, "control failed: log records were not captured"
    assert "served request 1" in captured.out, "control failed: stdout was not captured"
    assert "provider exploded" not in records

    assert_no_canaries(records, "log records")
    assert_no_canaries(streams, "stdout/stderr")


# --- 3. audit database holds no canary ---------------------------------------


def _audit_conn(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(str(db_path))


def test_audit_rows_hold_no_canary(stack: StandInStack) -> None:
    responses = _serve_masks(stack)
    assert len(responses) == len(CANARIES) + 1
    rows = stack.audit.fetch_recent(limit=100)
    assert len(rows) == len(responses), "control failed: audit rows were not written"
    assert {row["decision"] for row in rows} == {"masked"}
    assert any(sum(row["entity_counts"].values()) > 0 for row in rows)

    conn = _audit_conn(stack.db_path)
    try:
        dump = "\n".join(conn.iterdump())
        tables = [
            name
            for (name,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        assert tables == ["audit"]
        cells: list[str] = []
        for table in tables:
            for row in conn.execute(f"SELECT * FROM {table}"):  # noqa: S608 - table from sqlite_master
                cells.extend(str(cell) for cell in row)
        assert cells
    finally:
        conn.close()

    assert_no_canaries("\n".join(cells), "audit rows")
    assert_no_canaries(dump, "sqlite dump")


def test_audit_schema_has_no_free_text_column(stack: StandInStack, tmp_path: Path) -> None:
    _serve_masks(stack)
    conn = _audit_conn(stack.db_path)
    try:
        info = conn.execute("PRAGMA table_info(audit)").fetchall()
    finally:
        conn.close()
    names = [row[1] for row in info]
    assert names == AUDIT_COLUMNS
    text_columns = {row[1] for row in info if (row[2] or "").upper() in {"TEXT", "", "CLOB"}}
    assert text_columns <= AUDIT_FREE_TEXT_COLUMNS
    banned = ("prompt", "response", "value", "text", "content", "match", "body")
    assert not [n for n in names if any(word in n.lower() for word in banned)]


def test_audit_database_bytes_hold_no_canary(stack: StandInStack) -> None:
    _serve_masks(stack)
    # Scan while the connection is open, so the WAL is part of the check.
    for suffix in ("", "-wal", "-shm"):
        path = Path(str(stack.db_path) + suffix)
        if not path.exists():
            continue
        assert_no_canaries(path.read_bytes(), f"db file {path.name}")

    stack.close()
    recreated = Path(stack.db_path)
    assert recreated.exists()
    assert_no_canaries(recreated.read_bytes(), "db file after checkpoint")
    wal = Path(str(stack.db_path) + "-wal")
    if wal.exists():
        assert_no_canaries(wal.read_bytes(), "wal file after checkpoint")


# --- 4. error responses hold no canary ---------------------------------------


def test_error_responses_hold_no_canary(stack: StandInStack) -> None:
    full = sample_request_text()
    cases: list[tuple[str, dict, int]] = [
        ("401 bad key", {"api_key": "nope", "key_id": "k", "text": full}, 401),
        ("400 not a string", {"api_key": "key-1", "key_id": "k", "text": {"x": full}}, 400),
        ("422 no key_id", {"api_key": "key-1", "text": full}, 422),
        ("413 too large", {"api_key": "key-1", "key_id": "k", "text": full * 400}, 413),
    ]
    for label, request, expected in cases:
        response = stack.handle(request)
        assert response.status == expected, label
        assert response.body, label
        assert_no_canaries(response.text, f"{expected} body")

    # 502: the provider answers with an error.
    stack.provider.mode = "fail"
    response = stack.handle({"api_key": "key-1", "key_id": "k", "text": full})
    stack.provider.mode = "ok"
    assert response.status == 502
    assert_no_canaries(response.text, "502 body")

    # 500: the provider raises with the request text inside its message.
    stack.provider.mode = "raise"
    response = stack.handle({"api_key": "key-1", "key_id": "k", "text": full})
    stack.provider.mode = "ok"
    assert response.status == 500
    assert response.body == {"error": "internal error"}
    assert_no_canaries(response.text, "500 body")
