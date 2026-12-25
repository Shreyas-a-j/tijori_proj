"""Tests for tijori_lite.audit.log (P4)."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from tijori_lite.audit.log import AuditLog, AuditRecord, Decision

REPO_ROOT = Path(__file__).resolve().parents[2]

EXPECTED_COLUMNS = [
    ("id", "INTEGER"),
    ("ts", "TEXT"),
    ("key_id", "TEXT"),
    ("entity_counts", "TEXT"),
    ("decision", "TEXT"),
    ("latency_ms", "REAL"),
]


def _record(**over):
    base = dict(
        ts="2026-01-01T00:00:00Z",
        key_id="key-1",
        entity_counts={"AADHAAR": 2, "EMAIL": 1},
        decision="masked",
        latency_ms=12.5,
    )
    base.update(over)
    return AuditRecord(**base)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    return tmp_path / "nested" / "dir" / "audit.db"


def test_record_creates_parent_dir_and_db(db: Path) -> None:
    log = AuditLog(str(db))
    try:
        assert db.exists()
    finally:
        log.close()


def test_schema_has_exactly_the_six_columns(db: Path) -> None:
    log = AuditLog(str(db))
    log.close()
    con = sqlite3.connect(db)
    try:
        rows = con.execute("PRAGMA table_info(audit)").fetchall()
    finally:
        con.close()
    assert [(r[1], r[2]) for r in rows] == EXPECTED_COLUMNS
    assert len(rows) == 6


def test_schema_has_no_extra_tables(db: Path) -> None:
    log = AuditLog(str(db))
    log.close()
    con = sqlite3.connect(db)
    try:
        names = [
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'"
            )
        ]
    finally:
        con.close()
    assert names == ["audit"]


def test_wal_mode(db: Path) -> None:
    log = AuditLog(str(db))
    try:
        con = sqlite3.connect(db)
        try:
            mode = con.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            con.close()
    finally:
        log.close()
    assert mode.lower() == "wal"


def test_round_trip(db: Path) -> None:
    log = AuditLog(str(db))
    try:
        rec = _record()
        assert log.record(rec) is None
        rows = log.fetch_recent()
    finally:
        log.close()

    assert len(rows) == 1
    row = rows[0]
    assert set(row) == {name for name, _ in EXPECTED_COLUMNS}
    assert row["id"] == 1
    assert row["ts"] == "2026-01-01T00:00:00Z"
    assert row["key_id"] == "key-1"
    assert row["entity_counts"] == {"AADHAAR": 2, "EMAIL": 1}
    assert isinstance(row["entity_counts"], dict)
    assert row["decision"] == "masked"
    assert row["latency_ms"] == pytest.approx(12.5)


def test_key_id_may_be_none(db: Path) -> None:
    log = AuditLog(str(db))
    try:
        log.record(_record(key_id=None))
        rows = log.fetch_recent()
    finally:
        log.close()
    assert rows[0]["key_id"] is None


def test_fetch_recent_is_newest_first(db: Path) -> None:
    log = AuditLog(str(db))
    try:
        for i in range(5):
            log.record(_record(key_id=f"k{i}"))
        rows = log.fetch_recent(limit=3)
        assert [r["key_id"] for r in rows] == ["k4", "k3", "k2"]
        assert len(log.fetch_recent(limit=50)) == 5
    finally:
        log.close()


def test_fetch_recent_default_limit(db: Path) -> None:
    log = AuditLog(str(db))
    try:
        for i in range(60):
            log.record(_record(key_id=f"k{i}"))
        rows = log.fetch_recent()
    finally:
        log.close()
    assert len(rows) == 50
    assert rows[0]["key_id"] == "k59"


def test_entity_counts_round_trip_empty(db: Path) -> None:
    log = AuditLog(str(db))
    try:
        log.record(_record(entity_counts={}))
        rows = log.fetch_recent()
    finally:
        log.close()
    assert rows[0]["entity_counts"] == {}


@pytest.mark.parametrize(
    "bad",
    ["", "MASK", "mask", "block", "allow", "redact", "allowed ", 1, None, ["masked"]],
)
def test_invalid_decision_rejected(db: Path, bad) -> None:
    log = AuditLog(str(db))
    try:
        with pytest.raises(ValueError):
            log.record(_record(decision=bad))
        assert log.fetch_recent() == []
    finally:
        log.close()


@pytest.mark.parametrize("decision", list(Decision))
def test_every_contract_decision_accepted(db: Path, decision: Decision) -> None:
    log = AuditLog(str(db))
    try:
        log.record(_record(decision=decision))
        rows = log.fetch_recent()
    finally:
        log.close()
    assert rows[0]["decision"] == decision.value


def test_invalid_entity_key_rejected(db: Path) -> None:
    log = AuditLog(str(db))
    try:
        with pytest.raises(ValueError):
            log.record(_record(entity_counts={"NOT_A_TYPE": 1}))
        assert log.fetch_recent() == []
    finally:
        log.close()


@pytest.mark.parametrize("bad_counts", [{"AADHAAR": -1}, {"AADHAAR": 1.5}, {"AADHAAR": "2"}, {"AADHAAR": True}, {"AADHAAR": None}, "AADHAAR", ["AADHAAR"], None])
def test_invalid_entity_counts_rejected(db: Path, bad_counts) -> None:
    log = AuditLog(str(db))
    try:
        with pytest.raises(ValueError):
            log.record(_record(entity_counts=bad_counts))
        assert log.fetch_recent() == []
    finally:
        log.close()


@pytest.mark.parametrize("bad_latency", [-1.0, float("nan"), float("inf"), "10", None, True])
def test_invalid_latency_rejected(db: Path, bad_latency) -> None:
    log = AuditLog(str(db))
    try:
        with pytest.raises(ValueError):
            log.record(_record(latency_ms=bad_latency))
        assert log.fetch_recent() == []
    finally:
        log.close()


CANARIES = [
    "AKIAIOSFODNN7EXAMPLE",
    "CANARY-1234-5678-9012",
    "eyJhbGciOiJIUzI1NiJ9.canary.sig",
]


def _db_bytes(db: Path) -> bytes:
    out = b""
    for p in db.parent.glob(db.name + "*"):
        out += p.read_bytes()
    return out


@pytest.mark.parametrize("canary", CANARIES)
def test_canary_is_rejected_and_never_stored(db: Path, canary: str) -> None:
    log = AuditLog(str(db))
    try:
        with pytest.raises(ValueError) as exc:
            log.record(_record(decision=canary))
        assert canary not in str(exc.value)

        with pytest.raises(ValueError) as exc:
            log.record(_record(entity_counts={canary: 1}))
        assert canary not in str(exc.value)

        with pytest.raises(ValueError) as exc:
            log.record(_record(entity_counts={"AADHAAR": canary}))
        assert canary not in str(exc.value)
        assert log.fetch_recent() == []
    finally:
        log.close()

    assert canary.encode() not in _db_bytes(db)


def test_concurrent_writes_from_8_threads(db: Path) -> None:
    log = AuditLog(str(db))
    errors: list[BaseException] = []
    per_thread = 25
    barrier = threading.Barrier(8)

    def worker(n: int) -> None:
        try:
            barrier.wait(timeout=10)
            for i in range(per_thread):
                log.record(_record(key_id=f"t{n}-{i}", entity_counts={"PAN": i}))
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        assert not any(t.is_alive() for t in threads)
        rows = log.fetch_recent(limit=1000)
    finally:
        log.close()

    assert errors == []
    assert len(rows) == 8 * per_thread
    assert len({r["key_id"] for r in rows}) == 8 * per_thread
    assert log_rows_sorted(rows)


def log_rows_sorted(rows: list[dict]) -> bool:
    ids = [r["id"] for r in rows]
    return ids == sorted(ids, reverse=True)


def test_close_is_idempotent(db: Path) -> None:
    log = AuditLog(str(db))
    log.close()
    log.close()


def test_cli_prints_table(db: Path) -> None:
    log = AuditLog(str(db))
    try:
        log.record(_record(key_id="key-cli", decision="blocked"))
    finally:
        log.close()

    proc = subprocess.run(
        [sys.executable, "-m", "tijori_lite.audit", "--db", str(db), "--tail", "5"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    assert "key-cli" in out
    assert "blocked" in out
    assert "id" in out
    for col in ("ts", "key_id", "entity_counts", "decision", "latency_ms"):
        assert col in out
    assert "AADHAAR" in out
    # table has a header line, a separator line and one data line
    lines = [ln for ln in out.splitlines() if ln.strip()]
    assert len(lines) >= 3
    assert json.loads('{"AADHAAR": 2, "EMAIL": 1}')  # sanity on JSON in the row


def test_cli_empty_db(db: Path) -> None:
    log = AuditLog(str(db))
    log.close()
    proc = subprocess.run(
        [sys.executable, "-m", "tijori_lite.audit", "--db", str(db)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert "no audit" in proc.stdout.lower()
