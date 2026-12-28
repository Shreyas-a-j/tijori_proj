"""Acceptance tests against the real modules and the mock provider."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import mock_received, write_keys_file
from tijori_lite.app import create_app
from tijori_lite.audit import AuditLog
from tijori_lite.config import Config
from tijori_lite.contracts import Decision, PolicyError
from tijori_lite.detection import build_detector
from tijori_lite.detection.validators import verhoeff_valid
from tijori_lite.masking import Vault

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_POLICY = REPO_ROOT / "config" / "policy.yaml"
RAW_KEY = "key-acceptance-raw"


def _valid_aadhaar(base11: str = "23456789012") -> str:
    for digit in "0123456789":
        candidate = base11 + digit
        if verhoeff_valid(candidate):
            return candidate
    raise AssertionError("no Verhoeff check digit found")


def _invalid_aadhaar(base11: str = "23456789012") -> str:
    valid = _valid_aadhaar(base11)
    return valid[:-1] + str((int(valid[-1]) + 1) % 10)


def _write_policy(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "policy.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def _config(
    tmp_path: Path,
    upstream: str,
    *,
    policy: Path | None = None,
    max_body_bytes: int = 1_000_000,
) -> Config:
    keys = tmp_path / "keys.yaml"
    write_keys_file(keys, "demo", RAW_KEY)
    return Config(
        host="127.0.0.1",
        port=8080,
        keys_file=str(keys),
        policy_path=str(policy or DEFAULT_POLICY),
        audit_db=str(tmp_path / "audit.db"),
        upstream_url=upstream,
        upstream_api_key="",
        max_body_bytes=max_body_bytes,
        neural=False,
        upstream_timeout=30.0,
    )


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {RAW_KEY}"}


def _post(client: TestClient, content: str, **extra: object):
    body = {"model": "mock-model", "messages": [{"role": "user", "content": content}]}
    body.update(extra)
    return client.post("/v1/chat/completions", json=body, headers=_headers())


def test_acceptance_01_401_means_zero_upstream_calls(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/v1/chat/completions",
            json={"model": "mock-model", "messages": [{"role": "user", "content": "hi"}]},
            headers={"Authorization": "Bearer bad-key"},
        )
    assert response.status_code == 401
    assert mock_received(clean_mock) == []


def test_acceptance_02_413_means_zero_upstream_calls(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock, max_body_bytes=200))
    with TestClient(app) as client:
        response = _post(client, "x" * 500)
    assert response.status_code == 413
    assert mock_received(clean_mock) == []


def test_acceptance_03_block_rule_gives_422_and_zero_upstream_calls(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    pem = "-----BEGIN PRIVATE KEY-----\nMIIFAKEBODY\n-----END PRIVATE KEY-----"
    with TestClient(app) as client:
        response = _post(client, f"here is my key {pem}")
    assert response.status_code == 422
    assert response.json()["entity_types"] == ["PEM_PRIVATE_KEY"]
    assert mock_received(clean_mock) == []


def test_acceptance_04_bad_verhoeff_is_not_aadhaar(
    tmp_path: Path, clean_mock: str
) -> None:
    good = _valid_aadhaar()
    bad = _invalid_aadhaar()
    detector = build_detector()
    good_types = [f.entity_type for f in detector.detect(good)]
    bad_types = [f.entity_type for f in detector.detect(bad)]
    assert "AADHAAR" in good_types
    assert "AADHAAR" not in bad_types

    # Also end-to-end: the failing number is not masked and reaches the mock.
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = _post(client, f"number {bad} is not an Aadhaar")
    assert response.status_code == 200
    bodies = mock_received(clean_mock)
    assert len(bodies) == 1
    assert bad in bodies[0]
    assert "<TJ_AADHAAR" not in bodies[0]


def test_acceptance_05_mock_provider_never_receives_originals(
    tmp_path: Path, clean_mock: str
) -> None:
    policy = _write_policy(
        tmp_path,
        """\
version: 1
default_action: mask
entities:
  PEM_PRIVATE_KEY: mask
  GITHUB_TOKEN: mask
  OPENAI_KEY: mask
  AWS_SECRET_KEY: mask
  ANTHROPIC_KEY: mask
""",
    )
    pan = "ABCPE1234F"
    aadhaar = _valid_aadhaar()
    github = "ghp_" + "0123456789abcdef" + "0123456789ABCDEF" + "ghij"
    openai = "sk-" + "A1b2C3d4E5" * 3
    pem = "-----BEGIN PRIVATE KEY-----\nMIIFAKEBODY\n-----END PRIVATE KEY-----"
    text = (
        f"PAN {pan} Aadhaar {aadhaar} token {github} "
        f"openai {openai} key {pem}"
    )
    app = create_app(_config(tmp_path, clean_mock, policy=policy))
    with TestClient(app) as client:
        response = _post(client, text)
    assert response.status_code == 200, response.text
    bodies = mock_received(clean_mock)
    assert len(bodies) == 1
    for original in (pan, aadhaar, github, openai, "MIIFAKEBODY"):
        assert original not in bodies[0]
    assert "<TJ_PAN_" in bodies[0]
    assert "<TJ_AADHAAR_" in bodies[0]
    assert "<TJ_GITHUB_TOKEN_" in bodies[0]
    assert "<TJ_OPENAI_KEY_" in bodies[0]
    assert "<TJ_PEM_PRIVATE_KEY_" in bodies[0]
    restored = response.json()["choices"][0]["message"]["content"]
    for original in (pan, aadhaar, github, openai):
        assert original in restored


def test_acceptance_06_placeholder_never_issued_is_untouched(
    tmp_path: Path, clean_mock: str
) -> None:
    vault = Vault()
    assert vault.restore("<TJ_PAN_1_abcdef>") == "<TJ_PAN_1_abcdef>"

    token = "<TJ_PAN_1_abcdef>"
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = _post(client, f"keep {token} untouched")
    assert response.status_code == 200
    reply = response.json()["choices"][0]["message"]["content"]
    assert token in reply


def test_acceptance_07_request_b_cannot_restore_request_a_placeholder(
    tmp_path: Path, clean_mock: str
) -> None:
    pan = "ABCPE1234F"
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        r1 = _post(client, f"first request PAN {pan}")
        assert r1.status_code == 200
        bodies_a = mock_received(clean_mock)
        assert len(bodies_a) == 1
        placeholder_a = re.search(r"<TJ_PAN_\d+_[0-9a-f]{6}>", bodies_a[0])
        assert placeholder_a is not None
        token_a = placeholder_a.group(0)

        r2 = _post(client, f"second has {token_a} and its own PAN {pan}")
        assert r2.status_code == 200
    bodies_b = mock_received(clean_mock)
    assert len(bodies_b) == 2
    tokens_b = re.findall(r"<TJ_PAN_\d+_[0-9a-f]{6}>", bodies_b[1])
    assert token_a in tokens_b
    assert any(token != token_a for token in tokens_b)
    reply_b = r2.json()["choices"][0]["message"]["content"]
    assert token_a in reply_b
    assert reply_b.count(pan) == 1


def test_acceptance_08_detector_exception_rejects_locally(
    tmp_path: Path, clean_mock: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tijori_lite.app as app_module

    class BoomDetector:
        def detect(self, text: str):
            raise RuntimeError("detector exploded on CANARY_INPUT")

    monkeypatch.setattr(app_module, "build_detector", lambda neural=False: BoomDetector())
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = _post(client, "some text")
    assert response.status_code == 500
    assert response.json()["error"]["message"] == "detection failed"
    assert "CANARY_INPUT" not in response.text
    assert mock_received(clean_mock) == []
    log = AuditLog(str(tmp_path / "audit.db"))
    try:
        rows = log.fetch_recent()
    finally:
        log.close()
    assert len(rows) == 1
    assert rows[0]["decision"] == Decision.REJECTED_DETECTOR_ERROR.value


def test_acceptance_09_no_matched_values_in_logs_audit_or_errors(
    tmp_path: Path, clean_mock: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="tijori_lite")
    pan = "ABCPE1234F"
    aadhaar = _valid_aadhaar()
    github = "ghp_" + "0123456789abcdef" + "0123456789ABCDEF" + "ghij"
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJl"
    values = [pan, aadhaar, github, jwt]
    policy = _write_policy(
        tmp_path,
        """\
version: 1
default_action: mask
entities:
  GITHUB_TOKEN: mask
  JWT: mask
  PEM_PRIVATE_KEY: block
""",
    )

    app = create_app(
        _config(tmp_path, clean_mock, policy=policy, max_body_bytes=4096)
    )
    db_path = tmp_path / "audit.db"
    with TestClient(app) as client:
        ok = _post(client, f"PAN {pan} Aadhaar {aadhaar} token {github} jwt {jwt}")
        assert ok.status_code == 200, ok.text

        oversized = client.post(
            "/v1/chat/completions",
            content=json.dumps(
                {"model": "m", "messages": [{"role": "user", "content": "x" * 5000 + pan}]}
            ).encode(),
            headers={**_headers(), "Content-Type": "application/json"},
        )
        assert oversized.status_code == 413
        bad_json = client.post(
            "/v1/chat/completions",
            content=("{" + pan).encode(),
            headers={**_headers(), "Content-Type": "application/json"},
        )
        assert bad_json.status_code == 400
        stream = _post(client, pan, stream=True)
        assert stream.status_code == 400
        blocked = _post(
            client,
            f"PAN {pan} key -----BEGIN PRIVATE KEY-----MODBODY-----END PRIVATE KEY-----",
        )
        assert blocked.status_code == 422

    logs = "\n".join(record.getMessage() for record in caplog.records)
    # The successful response restores values for the caller by design; the
    # leak requirement covers logs, audit rows and error responses.
    assert pan in ok.text
    for value in values:
        assert value not in logs
        assert value not in oversized.text
        assert value not in bad_json.text
        assert value not in stream.text
        assert value not in blocked.text

    log = AuditLog(str(db_path))
    try:
        rows = log.fetch_recent()
    finally:
        log.close()
    assert rows
    assert any(row["decision"] == "masked" for row in rows)
    assert any(row["decision"] == "blocked" for row in rows)
    rows_text = json.dumps(rows)
    for value in values:
        assert value not in rows_text
    db_bytes = Path(str(db_path)).read_bytes()
    for value in values:
        assert value.encode() not in db_bytes
    for suffix in ("-wal", "-shm"):
        extra = Path(str(db_path) + suffix)
        if extra.exists():
            data = extra.read_bytes()
            for value in values:
                assert value.encode() not in data

    conn = sqlite3.connect(str(db_path))
    try:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(audit)")]
    finally:
        conn.close()
    assert columns == ["id", "ts", "key_id", "entity_counts", "decision", "latency_ms"]


def test_acceptance_10_invalid_policy_file_stops_startup(
    tmp_path: Path, clean_mock: str
) -> None:
    bad = _write_policy(
        tmp_path,
        "version: 1\ndefault_action: mask\nentities:\n  NOT_A_TYPE: mask\n",
    )
    app = create_app(_config(tmp_path, clean_mock, policy=bad))
    with pytest.raises(PolicyError):
        with TestClient(app):
            pass

    missing = tmp_path / "missing-policy.yaml"
    app2 = create_app(_config(tmp_path, clean_mock, policy=missing))
    with pytest.raises(PolicyError):
        with TestClient(app2):
            pass
