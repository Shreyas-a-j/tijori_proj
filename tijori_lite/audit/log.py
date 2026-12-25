"""Append-only audit log for tijori_lite.

The audit table stores metadata only. It never stores prompts, responses or
matched values: `entity_counts` holds counts per canonical entity type, and
no column can hold detected text.

Public API
----------
AuditLog(db_path)
    .record(rec: AuditRecord) -> None
    .fetch_recent(limit: int = 50) -> list[dict]
    .close() -> None

CLI
---
python -m tijori_lite.audit --db data/audit.db --tail 20
"""
from __future__ import annotations

import json
import math
import sqlite3
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from tijori_lite.contracts import ENTITY_TYPES, Decision

# Decision is the frozen contract enum stored in the audit.decision column.
_DECISIONS: frozenset[str] = frozenset(decision.value for decision in Decision)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    key_id TEXT,
    entity_counts TEXT NOT NULL,
    decision TEXT NOT NULL,
    latency_ms REAL NOT NULL
)
"""

_INSERT = (
    "INSERT INTO audit (ts, key_id, entity_counts, decision, latency_ms) "
    "VALUES (?, ?, ?, ?, ?)"
)

_SELECT_RECENT = (
    "SELECT id, ts, key_id, entity_counts, decision, latency_ms "
    "FROM audit ORDER BY id DESC LIMIT ?"
)

_COLUMNS = ("id", "ts", "key_id", "entity_counts", "decision", "latency_ms")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class AuditRecord:
    """One audit row. Holds counts only, never detected values."""

    decision: Decision
    entity_counts: Mapping[str, int] = field(default_factory=dict)
    latency_ms: float = 0.0
    ts: str | None = None
    key_id: str | None = None


# --- validation -------------------------------------------------------------
# Error messages are static. They never include the offending value, because
# that value may be detected text or a secret.


def _check_decision(decision: object) -> str:
    if isinstance(decision, Decision):
        return decision.value
    if isinstance(decision, str) and decision in _DECISIONS:
        return decision
    raise ValueError("decision is not a valid Decision")


def _check_key_id(key_id: object) -> str | None:
    if key_id is None:
        return None
    if not isinstance(key_id, str):
        raise ValueError("key_id must be a string or None")
    return key_id


def _check_ts(ts: object) -> str:
    if ts is None:
        return _now_iso()
    if isinstance(ts, datetime):
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace(
            "+00:00", "Z"
        )
    if not isinstance(ts, str) or not ts.strip():
        raise ValueError("ts must be a non-empty ISO-8601 string or a datetime")
    return ts


def _check_latency(latency_ms: object) -> float:
    if isinstance(latency_ms, bool) or not isinstance(latency_ms, (int, float)):
        raise ValueError("latency_ms must be a number")
    value = float(latency_ms)
    if not math.isfinite(value) or value < 0:
        raise ValueError("latency_ms must be a finite non-negative number")
    return value


def _check_entity_counts(counts: object) -> dict[str, int]:
    if not isinstance(counts, Mapping):
        raise ValueError("entity_counts must be a mapping of entity type to count")
    clean: dict[str, int] = {}
    for key, value in counts.items():
        if not isinstance(key, str) or key not in ENTITY_TYPES:
            raise ValueError("entity_counts has a key that is not a known entity type")
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("entity_counts values must be non-negative integers")
        clean[key] = value
    return clean


# --- log --------------------------------------------------------------------


class AuditLog:
    """Thread-safe SQLite audit log. One connection, guarded by a lock."""

    def __init__(self, db_path: str) -> None:
        self._db_path = str(db_path)
        self._lock = threading.Lock()
        self._closed = False
        self._prepare_directory()
        self._conn = sqlite3.connect(
            self._db_path, check_same_thread=False, timeout=30.0
        )
        self._conn.execute("PRAGMA busy_timeout = 30000")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        with self._lock:
            self._conn.execute(_SCHEMA)
            self._conn.commit()

    def _prepare_directory(self) -> None:
        if self._db_path == ":memory:" or self._db_path.startswith("file:"):
            return
        parent = Path(self._db_path).expanduser().parent
        parent.mkdir(parents=True, exist_ok=True)

    # -- public API ---------------------------------------------------------

    def record(self, rec: AuditRecord) -> None:
        if self._closed:
            raise RuntimeError("AuditLog is closed")
        if not isinstance(rec, AuditRecord):
            raise ValueError("rec must be an AuditRecord")

        # Validate fully before touching the database.
        decision = _check_decision(rec.decision)
        counts = _check_entity_counts(rec.entity_counts)
        latency_ms = _check_latency(rec.latency_ms)
        ts = _check_ts(rec.ts)
        key_id = _check_key_id(rec.key_id)

        payload = json.dumps(counts, sort_keys=True, separators=(",", ":"))
        with self._lock:
            self._conn.execute(_INSERT, (ts, key_id, payload, decision, latency_ms))
            self._conn.commit()

    def fetch_recent(self, limit: int = 50) -> list[dict]:
        if self._closed:
            raise RuntimeError("AuditLog is closed")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ValueError("limit must be an integer")
        if limit <= 0:
            return []
        with self._lock:
            cursor = self._conn.execute(_SELECT_RECENT, (limit,))
            rows = cursor.fetchall()
        out: list[dict] = []
        for row in rows:
            item = dict(zip(_COLUMNS, row, strict=True))
            item["entity_counts"] = json.loads(item["entity_counts"])
            out.append(item)
        return out

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            self._conn.close()


# --- CLI --------------------------------------------------------------------


def _format_table(rows: Sequence[Mapping[str, object]]) -> str:
    headers = list(_COLUMNS)
    cells: list[list[str]] = []
    for row in rows:
        line: list[str] = []
        for name in headers:
            if name == "id":
                line.append(str(row.get("id", "")))
            elif name == "ts":
                line.append(str(row.get("ts", "")))
            elif name == "key_id":
                value = row.get("key_id")
                line.append("-" if value is None else str(value))
            elif name == "entity_counts":
                value = row.get("entity_counts")
                line.append(json.dumps(value if isinstance(value, Mapping) else {}))
            elif name == "decision":
                line.append(str(row.get("decision", "")))
            else:
                try:
                    line.append(str(float(row.get("latency_ms", 0.0))))  # type: ignore[arg-type]
                except (TypeError, ValueError):
                    line.append("")
        cells.append(line)

    widths = [len(h) for h in headers]
    for line in cells:
        for i, cell in enumerate(line):
            widths[i] = max(widths[i], len(cell))

    def fmt(values: Sequence[str]) -> str:
        return "  ".join(
            v.ljust(widths[i]) if i < len(values) - 1 else v
            for i, v in enumerate(values)
        ).rstrip()

    sep = "  ".join("-" * w for w in widths)
    out = [fmt(headers), sep]
    out.extend(fmt(line) for line in cells)
    return "\n".join(out)


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m tijori_lite.audit",
        description="Print recent audit rows as a table.",
    )
    parser.add_argument("--db", default="data/audit.db", help="path to the audit DB")
    parser.add_argument(
        "--tail", type=int, default=20, help="number of recent rows (default: 20)"
    )
    args = parser.parse_args(argv)

    if args.tail < 1:
        parser.error("--tail must be >= 1")

    log = AuditLog(args.db)
    try:
        rows = log.fetch_recent(limit=args.tail)
    finally:
        log.close()

    if not rows:
        print(f"No audit records in {args.db}.")
        return 0

    print(_format_table(rows))
    print(f"\n{len(rows)} row(s) from {args.db} (newest first).")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
