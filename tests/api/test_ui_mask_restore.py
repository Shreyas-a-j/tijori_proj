"""Tests for /ui/mask and /ui/restore: local masking plus key-bound restore."""

from __future__ import annotations

import base64
import json
import logging
import re
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from tests.api.test_ui_features import PAN, _config
from tijori_lite.app import create_app
from tijori_lite.contracts import Finding
from tijori_lite.masking.vault import Vault
from tijori_lite.ui_service import MaskSessionStore

RAW_KEY = "key-ui-test-raw-123"
AUTH = {"Authorization": f"Bearer {RAW_KEY}"}
PEM_BLOCK = "-----BEGIN RSA PRIVATE KEY-----\nMIIBOgIBAAJBAK\n-----END RSA PRIVATE KEY-----"


def _mock_received(url: str) -> list[str]:
    response = httpx.get(url + "/_received", timeout=5.0)
    response.raise_for_status()
    return list(response.json()["bodies"])


def test_mask_masks_without_model_call_and_restore_is_key_bound(
    tmp_path: Path, clean_mock: str, caplog
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    caplog.set_level(logging.DEBUG)
    with TestClient(app) as client:
        created = client.post("/ui/keys", json={"id": "second"}, headers=AUTH)
        assert created.status_code == 201
        second_key = created.json()["key"]
        keys_text = (tmp_path / "keys.yaml").read_text(encoding="utf-8")
        assert second_key not in keys_text
        second_auth = {"Authorization": f"Bearer {second_key}"}
        response = client.post(
            "/ui/mask",
            json={
                "messages": [
                    {"role": "user", "content": f"Mera PAN {PAN} aur {PAN} hai."},
                    {"role": "assistant", "content": "Noted, no identifier here."},
                ]
            },
            headers=AUTH,
        )
        assert response.status_code == 200
        body = response.json()
        session_id = body["session_id"]
        assert isinstance(session_id, str) and session_id
        assert body["decision"] == "masked"
        assert body["entity_counts"] == {"PAN": 2}
        assert body["expires_in_seconds"] > 0
        assert len(body["messages"]) == 2
        masked_prompt = body["messages"][0]["content"]
        assert PAN not in masked_prompt
        assert "<TJ_PAN_" in masked_prompt
        assert body["messages"][0]["role"] == "user"
        assert body["messages"][1]["content"] == "Noted, no identifier here."
        assert body["findings"]
        assert body["findings"][0]["entity_type"] == "PAN"
        assert "entity_type" in body["findings"][0]
        assert PAN not in json.dumps(body)
        # No model/provider call happened.
        assert _mock_received(clean_mock) == []

        # Same key restores placeholders; an unknown placeholder is untouched.
        placeholder = masked_prompt.split()[2]
        restore = client.post(
            "/ui/restore",
            json={"session_id": session_id, "text": f"Echo: {placeholder} / <TJ_PAN_9_ffffff>"},
            headers=AUTH,
        )
        assert restore.status_code == 200
        assert restore.json()["session_id"] == session_id
        assert restore.json()["text"] == f"Echo: {PAN} / <TJ_PAN_9_ffffff>"

        # A different key cannot use the session.
        wrong = client.post(
            "/ui/restore",
            json={"session_id": session_id, "text": placeholder},
            headers=second_auth,
        )
        assert wrong.status_code == 404
        assert PAN not in wrong.text

        # Unknown session is rejected.
        unknown = client.post(
            "/ui/restore",
            json={"session_id": "not-a-session", "text": placeholder},
            headers=AUTH,
        )
        assert unknown.status_code == 404

        rows = app.state.pipeline._audit.fetch_recent()
    assert len(rows) == 1
    assert rows[0]["decision"] == "masked"
    assert rows[0]["key_id"] == "demo"
    assert rows[0]["entity_counts"] == {"PAN": 2}
    assert PAN not in json.dumps(rows)
    assert PAN not in caplog.text
    assert "<TJ_PAN_" not in caplog.text


def test_mask_blocked_returns_422_without_session_and_audits_metadata(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/mask",
            json={"messages": [{"role": "user", "content": PEM_BLOCK}]},
            headers=AUTH,
        )
        rows = app.state.pipeline._audit.fetch_recent()
    assert response.status_code == 422
    body = response.json()
    assert body["entity_types"] == ["PEM_PRIVATE_KEY"]
    assert body["decision"] == "blocked"
    assert "session_id" not in body
    assert "BEGIN RSA PRIVATE KEY" not in response.text
    assert len(rows) == 1
    assert rows[0]["decision"] == "blocked"
    assert rows[0]["entity_counts"] == {"PEM_PRIVATE_KEY": 1}
    assert "BEGIN RSA PRIVATE KEY" not in json.dumps(rows)


def test_mask_rejects_auth_invalid_and_oversize_without_forwarding(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock, max_body_bytes=1500))
    with TestClient(app) as client:
        assert (
            client.post(
                "/ui/mask", json={"messages": [{"role": "user", "content": "hi"}]}
            ).status_code
            == 401
        )
        bad = client.post(
            "/ui/mask",
            json={"messages": [{"role": "tool", "content": "hi"}]},
            headers=AUTH,
        )
        assert bad.status_code == 400
        not_object = client.post("/ui/mask", json=["hi"], headers=AUTH)
        assert not_object.status_code == 400
        oversize = client.post(
            "/ui/mask",
            json={"messages": [{"role": "user", "content": "x" * 2000}]},
            headers=AUTH,
        )
        assert oversize.status_code == 413
        restore_unauth = client.post(
            "/ui/restore", json={"session_id": "x", "text": "hello"}
        )
        assert restore_unauth.status_code == 401
        restore_bad = client.post(
            "/ui/restore", json={"session_id": "", "text": 5}, headers=AUTH
        )
        assert restore_bad.status_code == 400
        rows = app.state.pipeline._audit.fetch_recent()
    decisions = sorted(row["decision"] for row in rows)
    assert decisions == [
        "rejected_auth",
        "rejected_invalid",
        "rejected_invalid",
        "rejected_oversize",
    ]
    assert _mock_received(clean_mock) == []


def test_mask_expired_session_is_rejected(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        now = [100.0]
        app.state.ui._mask_sessions = MaskSessionStore(
            ttl_seconds=30.0, clock=lambda: now[0]
        )
        masked = client.post(
            "/ui/mask",
            json={
                "messages": [
                    {"role": "user", "content": f"PAN {PAN} stays local until restore."}
                ]
            },
            headers=AUTH,
        )
        assert masked.status_code == 200
        session_id = masked.json()["session_id"]
        masked_text = masked.json()["messages"][0]["content"]
        assert PAN not in masked_text
        now[0] += 31.0
        expired = client.post(
            "/ui/restore",
            json={"session_id": session_id, "text": masked_text},
            headers=AUTH,
        )
        assert expired.status_code == 410
        assert PAN not in expired.text


def test_mask_allowed_creates_restorable_session_without_counts(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/mask",
            json={"messages": [{"role": "user", "content": "Hello plain text."}]},
            headers=AUTH,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["decision"] == "allowed"
        assert body["entity_counts"] == {}
        assert body["messages"][0]["content"] == "Hello plain text."
        restore = client.post(
            "/ui/restore",
            json={"session_id": body["session_id"], "text": "Hello plain text."},
            headers=AUTH,
        )
        assert restore.status_code == 200
        assert restore.json()["text"] == "Hello plain text."


class _FirstOnlyDetector:
    """Detects only the first occurrence of a value, like a field detector."""

    def __init__(self, value: str, entity_type: str) -> None:
        self.value = value
        self.entity_type = entity_type

    def detect(self, text: str) -> list[Finding]:
        index = text.find(self.value)
        if index == -1:
            return []
        return [
            Finding(
                entity_type=self.entity_type,
                start=index,
                end=index + len(self.value),
            )
        ]


def test_mask_and_chat_trace_include_propagated_occurrences(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    detector = _FirstOnlyDetector("Asha Rao", "PERSON")
    text = "Name: Asha Rao.\nAsha Rao called today."
    with TestClient(app) as client:
        app.state.ui._detector = detector
        app.state.pipeline._detector = detector
        masked = client.post(
            "/ui/mask",
            json={"messages": [{"role": "user", "content": text}]},
            headers=AUTH,
        )
        assert masked.status_code == 200
        mask_body = masked.json()
        masked_text = mask_body["messages"][0]["content"]
        mask_placeholders = re.findall(
            r"<TJ_PERSON_\d+_[0-9a-f]{6}>", masked_text
        )
        assert len(mask_placeholders) == 2
        assert mask_placeholders[0] == mask_placeholders[1]
        assert "Asha Rao" not in masked_text
        assert mask_body["entity_counts"] == {"PERSON": 2}
        assert [item["action"] for item in mask_body["findings"]] == [
            "mask",
            "mask",
        ]
        assert len(mask_body["findings"]) == 2
        assert "Asha Rao" not in json.dumps(mask_body)

        chat = client.post(
            "/ui/chat",
            json={
                "model": "mock-model",
                "messages": [{"role": "user", "content": text}],
            },
            headers=AUTH,
        )
        assert chat.status_code == 200
        trace = chat.json()["tijori_trace"]
        trace_findings = trace["messages"][0]["findings"]
        assert len(trace_findings) == 2
        assert all(item["entity_type"] == "PERSON" for item in trace_findings)
        assert all(item["action"] == "mask" for item in trace_findings)
        outbound = trace["outbound"]["messages"][0]["content"]
        outbound_placeholders = re.findall(
            r"<TJ_PERSON_\d+_[0-9a-f]{6}>", outbound
        )
        assert len(outbound_placeholders) == 2
        assert outbound_placeholders[0] == outbound_placeholders[1]
        assert trace["messages"][0]["entity_counts"] == {"PERSON": 2}
        received = _mock_received(clean_mock)
        assert len(received) == 1
        assert "Asha Rao" not in received[0]
        assert received[0].count(outbound_placeholders[0]) == 2


def test_document_findings_include_propagated_occurrences(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    detector = _FirstOnlyDetector("Asha Rao", "PERSON")
    text = "Name: Asha Rao.\nAsha Rao called today."
    with TestClient(app) as client:
        app.state.ui._detector = detector
        response = client.post(
            "/ui/documents/process",
            json={
                "name": "note.txt",
                "data_base64": base64.b64encode(text.encode("utf-8")).decode(
                    "ascii"
                ),
            },
            headers=AUTH,
        )
    assert response.status_code == 200
    body = response.json()
    assert body["entity_counts"] == {"PERSON": 2}
    assert len(body["findings"]) == 2
    assert all(item["action"] == "mask" for item in body["findings"])
    placeholders = re.findall(
        r"<TJ_PERSON_\d+_[0-9a-f]{6}>", body["masked_text"]
    )
    assert len(placeholders) == 2
    assert placeholders[0] == placeholders[1]
    assert "Asha Rao" not in body["masked_text"]


def test_mask_session_store_caps_old_sessions() -> None:
    store = MaskSessionStore(ttl_seconds=60.0, max_sessions=2, clock=lambda: 0.0)
    first = store.create("demo", Vault())
    store.create("demo", Vault())
    store.create("demo", Vault())
    # First session was evicted; only the two newest remain.
    try:
        store.restore(first, "text", "demo")
    except Exception as exc:
        assert getattr(exc, "code", "") == "session_not_found"
    else:  # pragma: no cover
        raise AssertionError("evicted session should be missing")


class _ContextEchoUpstream:
    """Fake upstream that echoes the masked document context message."""

    def __init__(self) -> None:
        self.payloads: list[dict] = []

    async def complete(self, payload: dict) -> dict:
        self.payloads.append(payload)
        messages = payload.get("messages") or []
        content = messages[0]["content"] if messages else ""
        return {
            "choices": [{"message": {"role": "assistant", "content": content}}]
        }


class _TokenReplyUpstream:
    """Fake upstream that reuses issued placeholders and adds bad tokens."""

    def __init__(self) -> None:
        self.payloads: list[dict] = []

    async def complete(self, payload: dict) -> dict:
        self.payloads.append(payload)
        content = payload["messages"][-1]["content"]
        tokens = list(
            dict.fromkeys(re.findall(r"<TJ_[A-Z_]+_\d+_[0-9a-f]{6}>", content))
        )
        altered = tokens[0][:-7] + ("0" if tokens[0][-7] != "0" else "1") + tokens[0][-6:]
        reply = (
            f"first {tokens[0]} again {tokens[0]} second {tokens[1]} "
            f"bad {altered} <TJ_PERSON_99_ffffff> broken <TJ_PAN_1_abc"
        )
        return {
            "choices": [{"message": {"role": "assistant", "content": reply}}]
        }


def test_ui_chat_restores_placeholders_from_document_context(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock, ui_context_chars=4000))
    upstream = _ContextEchoUpstream()
    with TestClient(app) as client:
        app.state.pipeline._upstream = upstream
        response = client.post(
            "/ui/chat",
            json={
                "model": "mock-model",
                "messages": [
                    {"role": "user", "content": "Summarise the document."}
                ],
                "document_context": [
                    {"name": "note.txt", "text": f"Customer PAN {PAN} is listed."}
                ],
            },
            headers=AUTH,
        )
    assert response.status_code == 200
    body = response.json()
    assert upstream.payloads
    outbound = upstream.payloads[0]["messages"]
    assert outbound[0]["role"] == "system"
    assert PAN not in json.dumps(outbound)
    assert "<TJ_PAN_" in outbound[0]["content"]
    trace = body["tijori_trace"]
    assert trace["messages"][0]["masked"] == outbound[0]["content"]
    assert "<TJ_PAN_" in trace["upstream_reply_raw"]
    assert PAN not in trace["upstream_reply_raw"]
    reply = body["choices"][0]["message"]["content"]
    assert PAN in reply
    assert "<TJ_PAN_" not in reply
    assert PAN in trace["restored_reply"]
    assert body.get("restore_warning") is None


def test_ui_chat_restores_repeated_placeholders_and_warns_safely(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock, ui_context_chars=4000))
    upstream = _TokenReplyUpstream()
    aadhaar = "8000 0000 0008"
    prompt = (
        f"PAN {PAN} twice {PAN}. Aadhaar {aadhaar} again {aadhaar}."
    )
    with TestClient(app) as client:
        app.state.pipeline._upstream = upstream
        response = client.post(
            "/ui/chat",
            json={
                "model": "mock-model",
                "messages": [{"role": "user", "content": prompt}],
            },
            headers=AUTH,
        )
    assert response.status_code == 200
    body = response.json()
    reply = body["choices"][0]["message"]["content"]
    assert reply.count(PAN) == 2
    assert reply.count(aadhaar) == 1
    trace = body["tijori_trace"]
    raw = trace["upstream_reply_raw"]
    outbound = trace["outbound"]["messages"][-1]["content"]
    issued = list(dict.fromkeys(re.findall(r"<TJ_[A-Z_]+_\d+_[0-9a-f]{6}>", outbound)))
    assert issued
    altered = issued[0][:-7] + ("0" if issued[0][-7] != "0" else "1") + issued[0][-6:]
    for token in issued:
        assert token not in reply
        assert token in raw
    assert altered in reply
    assert "<TJ_PERSON_99_ffffff>" in reply
    assert "<TJ_PAN_1_abc" in reply
    warning = body["restore_warning"]
    assert warning is not None
    assert warning["unrestored_count"] == 3
    assert warning["entity_types"] == {"PAN": 2, "PERSON": 1}
    dumped = json.dumps(warning)
    assert PAN not in dumped
    assert aadhaar not in dumped
    for token in issued:
        assert token not in dumped
    assert altered not in dumped


def test_restore_leaves_altered_placeholder_and_reports_safe_warning(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        masked = client.post(
            "/ui/mask",
            json={"messages": [{"role": "user", "content": f"PAN {PAN}"}]},
            headers=AUTH,
        )
        assert masked.status_code == 200
        mask_body = masked.json()
        token = re.search(
            r"<TJ_PAN_\d+_[0-9a-f]{6}>", mask_body["messages"][0]["content"]
        )
        assert token is not None
        issued = token.group(0)
        altered = issued[:-7] + ("0" if issued[-7] != "0" else "1") + issued[-6:]
        restore = client.post(
            "/ui/restore",
            json={
                "session_id": mask_body["session_id"],
                "text": f"ok {issued} bad {altered}",
            },
            headers=AUTH,
        )
    assert restore.status_code == 200
    body = restore.json()
    assert body["text"] == f"ok {PAN} bad {altered}"
    warning = body["restore_warning"]
    assert warning is not None
    assert warning["unrestored_count"] == 1
    assert warning["entity_types"] == {"PAN": 1}
    dumped = json.dumps(warning)
    assert PAN not in dumped
    assert issued not in dumped
    assert altered not in dumped
