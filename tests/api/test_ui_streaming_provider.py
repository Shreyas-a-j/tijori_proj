"""Tests for streaming UI chat, provider overrides, model lists and key management."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import mock_received, write_keys_file
from tijori_lite.app import create_app
from tijori_lite.config import Config
from tijori_lite.masking import Vault
from tijori_lite.masking.vault import StreamRestorer

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY = REPO_ROOT / "config" / "policy.yaml"
RAW_KEY = "key-ui-test-raw-123"
AUTH = {"Authorization": f"Bearer {RAW_KEY}"}
PAN = "ABCPE1234F"
PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIBOgIBAAJBAK\n-----END RSA PRIVATE KEY-----"


def _config(tmp_path: Path, upstream: str, **over: object) -> Config:
    keys = tmp_path / "keys.yaml"
    write_keys_file(keys, "demo", RAW_KEY)
    base: dict[str, object] = dict(
        host="127.0.0.1",
        port=8080,
        keys_file=str(keys),
        policy_path=str(POLICY),
        audit_db=str(tmp_path / "audit.db"),
        upstream_url=upstream,
        upstream_api_key="",
        max_body_bytes=4096,
        neural=False,
        upstream_timeout=180.0,
    )
    base.update(over)
    return Config(**base)  # type: ignore[arg-type]


def _chat(content: str, **extra: object) -> dict[str, object]:
    body: dict[str, object] = {
        "model": "mock-model",
        "messages": [{"role": "user", "content": content}],
    }
    body.update(extra)
    return body


def _sse_events(raw: str) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    for block in raw.split("\n\n"):
        block = block.strip()
        if not block.startswith("data:"):
            continue
        payload = block[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        events.append(json.loads(payload))
    return events


def test_stream_restorer_handles_split_placeholders_and_partial_literals() -> None:
    vault = Vault()
    token = vault._issue("PAN", PAN)
    restorer = StreamRestorer(vault)
    out = "".join(restorer.feed(chunk) for chunk in [token[:2], token[2:11], token[11:]])
    out += restorer.flush()
    assert out == PAN
    assert token not in out

    restorer = StreamRestorer(vault)
    pieces = [restorer.feed(ch) for ch in f"before {token} after <Test <TJ_UNKNOWN_1_000000>"]
    pieces.append(restorer.flush())
    combined = "".join(pieces)
    assert combined == f"before {PAN} after <Test <TJ_UNKNOWN_1_000000>"

    restorer = StreamRestorer(vault)
    assert restorer.feed("<T") == ""
    assert restorer.feed("est") == "<Test"
    assert restorer.flush() == ""


def test_ui_chat_stream_restores_placeholders_and_hides_them_from_upstream(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/chat",
            json=_chat(f"Mera PAN {PAN} hai. Repeat it.", stream=True),
            headers=AUTH,
        )
        rows = app.state.pipeline._audit.fetch_recent()
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _sse_events(response.text)
    deltas = "".join(
        str(event["content"]) for event in events if event.get("type") == "delta"
    )
    done_events = [event for event in events if event.get("type") == "done"]
    assert done_events
    done = done_events[-1]
    assert deltas
    assert PAN in deltas
    assert "<TJ_" not in deltas
    assert done["reply"] == deltas
    assert done["decision"] == "masked"
    assert done["word_count"] > 0
    trace = done["trace"]
    assert trace["decision"] == "masked"
    assert trace["outbound"]["messages"][0]["content"].count("<TJ_PAN_") == 1
    assert "<TJ_PAN_" in trace["upstream_reply_raw"]
    assert PAN in trace["restored_reply"]
    received = mock_received(clean_mock)
    assert len(received) == 1
    assert PAN not in received[0]
    assert "<TJ_PAN_" in received[0]
    assert len(rows) == 1
    assert rows[0]["decision"] == "masked"
    assert PAN not in json.dumps(rows)


def test_ui_chat_stream_blocked_returns_json_422_without_upstream(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/chat",
            json=_chat(PEM, stream=True),
            headers=AUTH,
        )
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert body["entity_types"] == ["PEM_PRIVATE_KEY"]
    assert body["tijori_trace"]["decision"] == "blocked"
    assert body["tijori_trace"]["outbound"] is None
    assert mock_received(clean_mock) == []


def test_ui_chat_stream_upstream_error_emits_error_event(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/chat",
            json=_chat(
                "hello",
                stream=True,
                provider={"mode": "online", "base_url": "http://127.0.0.1:1", "api_key": ""},
            ),
            headers=AUTH,
        )
        rows = app.state.pipeline._audit.fetch_recent()
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _sse_events(response.text)
    errors = [event for event in events if event.get("type") == "error"]
    assert errors
    error = errors[-1]
    assert error["status"] == 502
    assert error["trace"]["decision"] == "upstream_error"
    assert "upstream request failed" in error["payload"]["error"]["message"]
    assert not any(event.get("type") == "done" for event in events)
    assert rows[-1]["decision"] == "upstream_error"
    assert "hello" not in json.dumps(rows)


def test_ui_chat_upstream_http_error_message_includes_safe_status(
    tmp_path: Path, clean_mock: str
) -> None:
    from tijori_lite.errors import UpstreamError

    class FailingUpstream:
        async def complete(self, payload: dict) -> dict:
            raise UpstreamError("upstream returned an error", status_code=404)

        async def complete_stream(self, payload: dict):
            raise UpstreamError("upstream returned an error", status_code=404)
            yield ""

    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        app.state.pipeline._upstream = FailingUpstream()
        response = client.post(
            "/ui/chat",
            json=_chat("hello"),
            headers=AUTH,
        )
    assert response.status_code == 502
    message = response.json()["error"]["message"]
    assert "upstream request failed" in message
    assert "HTTP 404" in message
    assert "hello" not in message


def test_ui_chat_person_is_absent_from_upstream_error_audit_and_logs(
    tmp_path: Path, clean_mock: str, caplog: pytest.LogCaptureFixture
) -> None:
    from tijori_lite.errors import UpstreamError

    name = "Shreyas Jadhav"
    payloads: list[dict] = []

    class FailingUpstream:
        async def complete(self, payload: dict) -> dict:
            payloads.append(payload)
            raise UpstreamError("upstream returned an error", status_code=404)

        async def complete_stream(self, payload: dict):
            raise UpstreamError("upstream returned an error", status_code=404)
            yield ""

    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        app.state.pipeline._upstream = FailingUpstream()
        response = client.post(
            "/ui/chat",
            json=_chat(f"{name} is a Person."),
            headers=AUTH,
        )
        rows = app.state.pipeline._audit.fetch_recent()

    assert response.status_code == 502
    assert name not in response.text
    assert payloads
    outbound = json.dumps(payloads[0])
    assert name not in outbound
    assert "<TJ_PERSON_" in outbound
    assert rows[-1]["decision"] == "upstream_error"
    assert name not in json.dumps(rows)
    assert name not in caplog.text


def test_ui_chat_provider_override_local_adds_keep_alive_and_online_does_not(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        local = client.post(
            "/ui/chat",
            json=_chat(
                f"PAN {PAN}",
                provider={"mode": "local", "base_url": clean_mock, "api_key": ""},
            ),
            headers=AUTH,
        )
    assert local.status_code == 200
    first = json.loads(mock_received(clean_mock)[0])
    assert first["keep_alive"] == "30m"
    assert "<TJ_PAN_" in json.dumps(first)
    assert PAN not in json.dumps(first)

    with TestClient(app) as client:
        online = client.post(
            "/ui/chat",
            json=_chat(
                "hello online",
                provider={
                    "mode": "online",
                    "base_url": clean_mock + "/v1",
                    "api_key": "provider-secret",
                },
            ),
            headers=AUTH,
        )
    assert online.status_code == 200
    second = json.loads(mock_received(clean_mock)[1])
    assert "keep_alive" not in second
    assert second["model"] == "mock-model"


def test_ui_chat_rejects_invalid_provider_settings(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock, max_body_bytes=20000))
    invalid = [
        {"mode": "other", "base_url": clean_mock},
        {"mode": "local", "base_url": "ftp://example.invalid"},
        {"mode": "online", "base_url": clean_mock, "api_key": "x" * 5000},
        {"mode": "online", "base_url": "http://user:pass@example.com"},
    ]
    with TestClient(app) as client:
        for provider in invalid:
            response = client.post(
                "/ui/chat",
                json=_chat("hello", provider=provider),
                headers=AUTH,
            )
            assert response.status_code == 400
            assert response.json()["error"]["code"] == "invalid_provider"
        rows = app.state.pipeline._audit.fetch_recent()
    assert mock_received(clean_mock) == []
    assert rows and all(row["decision"] == "rejected_invalid" for row in rows)


def test_detect_online_provider_from_key_prefix() -> None:
    from tijori_lite.app import detect_online_provider

    assert detect_online_provider("sk-or-v1-abc") == {
        "preset": "openrouter",
        "base_url": "https://openrouter.ai/api",
        "model": "openai/gpt-4o-mini",
    }
    assert detect_online_provider("  gsk_test  ") == {
        "preset": "groq",
        "base_url": "https://api.groq.com/openai",
        "model": "llama-3.3-70b-versatile",
    }
    assert detect_online_provider("xai-test") == {
        "preset": "xai",
        "base_url": "https://api.x.ai",
        "model": "",
    }
    for key in ("sk-proj-abc", "sk-svcacct-abc", "sk-admin-abc", "sk-abc"):
        assert detect_online_provider(key) == {
            "preset": "openai",
            "base_url": "https://api.openai.com",
            "model": "gpt-4o-mini",
        }
    assert detect_online_provider("sk-ant-api03-abc") is None
    assert detect_online_provider("unknown-key") is None
    assert detect_online_provider("") is None
    assert detect_online_provider(None) is None


def test_build_provider_client_uses_detected_base_url_for_known_prefix(
    tmp_path: Path, clean_mock: str
) -> None:
    from tijori_lite.app import _build_provider_client

    cfg = _config(tmp_path, clean_mock)
    client = _build_provider_client(
        {
            "mode": "online",
            "base_url": "http://127.0.0.1:1",
            "api_key": "sk-or-test",
        },
        cfg,
    )
    assert client._url == "https://openrouter.ai/api/v1/chat/completions"
    with pytest.raises(ValueError):
        _build_provider_client(
            {
                "mode": "online",
                "base_url": "http://127.0.0.1:1",
                "api_key": "sk-ant-test",
            },
            cfg,
        )


def test_ui_models_rejects_unsupported_provider_key_without_network(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/models",
            json={"mode": "online", "api_key": "sk-ant-secret-test"},
            headers=AUTH,
        )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsupported_provider_key"
    assert "sk-ant-secret-test" not in response.text
    assert mock_received(clean_mock) == []


def test_ui_models_lists_local_and_online_models(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        assert (
            client.post("/ui/models", json={"mode": "local", "base_url": clean_mock}).status_code
            == 401
        )
        local = client.post(
            "/ui/models",
            json={"mode": "local", "base_url": clean_mock, "api_key": ""},
            headers=AUTH,
        )
        online = client.post(
            "/ui/models",
            json={"mode": "online", "base_url": clean_mock + "/v1", "api_key": ""},
            headers=AUTH,
        )
        bad_mode = client.post(
            "/ui/models", json={"mode": "other", "base_url": clean_mock}, headers=AUTH
        )
        unreachable = client.post(
            "/ui/models",
            json={"mode": "online", "base_url": "http://127.0.0.1:1"},
            headers=AUTH,
        )
    assert local.status_code == 200
    assert local.json()["models"] == ["mock-model", "qwen2.5:3b"]
    assert online.status_code == 200
    assert online.json()["models"] == ["mock-model", "mock-model-2"]
    assert bad_mode.status_code == 400
    assert unreachable.status_code == 502


def test_ui_key_lifecycle_without_initial_keys(tmp_path: Path, clean_mock: str) -> None:
    keys = tmp_path / "new-keys.yaml"
    app = create_app(_config(tmp_path, clean_mock, keys_file=str(keys)))
    with TestClient(app) as client:
        status = client.get("/ui/status").json()
        assert status["auth_enabled"] is False
        assert "keys_file" not in status
        assert status["ui_context_chars"] == 12000

        created = client.post("/ui/keys", json={"id": "laptop"})
        assert created.status_code == 201
        body = created.json()
        raw_key = body["key"]
        assert raw_key.startswith("key-")
        assert body["keys"] == [{"id": "laptop"}]
        saved = keys.read_text(encoding="utf-8")
        assert raw_key not in saved
        assert "sha256" in saved

        assert client.get("/ui/status").json()["auth_enabled"] is True
        assert client.get("/ui/keys").status_code == 401
        headers = {"Authorization": f"Bearer {raw_key}"}
        listed = client.get("/ui/keys", headers=headers)
        assert listed.status_code == 200
        listed_body = listed.json()
        assert listed_body["current_key_id"] == "laptop"
        assert listed_body["keys_file"] == str(keys)

        duplicate = client.post("/ui/keys", json={"id": "laptop"}, headers=headers)
        assert duplicate.status_code == 409
        bad_id = client.post("/ui/keys", json={"id": "bad id"}, headers=headers)
        assert bad_id.status_code == 400
        second = client.post("/ui/keys", json={"id": "desktop"}, headers=headers)
        assert second.status_code == 201
        second_key = second.json()["key"]
        saved = keys.read_text(encoding="utf-8")
        assert raw_key not in saved and second_key not in saved

        revoked = client.delete("/ui/keys/laptop", headers=headers)
        assert revoked.status_code == 200
        assert revoked.json()["keys"] == [{"id": "desktop"}]
        assert client.get("/ui/keys", headers=headers).status_code == 401
        second_headers = {"Authorization": f"Bearer {second_key}"}
        assert client.get("/ui/keys", headers=second_headers).json()["current_key_id"] == (
            "desktop"
        )

        revoked_last = client.delete("/ui/keys/desktop", headers=second_headers)
        assert revoked_last.status_code == 200
        assert revoked_last.json()["auth_enabled"] is False
        assert client.get("/ui/status").json()["auth_enabled"] is False
        assert client.get("/ui/keys").status_code == 200


def test_ui_keys_cannot_remove_last_key_on_non_localhost(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock, host="0.0.0.0"))
    with TestClient(app) as client:
        response = client.delete("/ui/keys/demo", headers=AUTH)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "last_key_required"
        still = client.get("/ui/keys", headers=AUTH)
        assert still.status_code == 200
        assert still.json()["auth_enabled"] is True
        assert [item["id"] for item in still.json()["keys"]] == ["demo"]


class _ContextEchoStreamingUpstream:
    """Fake streaming upstream that echoes the masked context one char at a time."""

    def __init__(self) -> None:
        self.payloads: list[dict] = []

    async def complete_stream(self, payload: dict):
        self.payloads.append(payload)
        messages = payload.get("messages") or []
        reply = messages[0]["content"] if messages else ""
        for index in range(len(reply)):
            yield reply[index : index + 1]


class _TokenStreamingUpstream:
    """Fake streaming upstream that reuses issued placeholders and adds a bad token."""

    async def complete_stream(self, payload: dict):
        content = payload["messages"][-1]["content"]
        tokens = list(
            dict.fromkeys(re.findall(r"<TJ_[A-Z_]+_\d+_[0-9a-f]{6}>", content))
        )
        altered = tokens[0][:-7] + ("0" if tokens[0][-7] != "0" else "1") + tokens[0][-6:]
        reply = (
            f"first {tokens[0]} again {tokens[0]} second {tokens[1]} bad {altered}"
        )
        for char in reply:
            yield char


def test_ui_chat_stream_restores_document_context_placeholder_split_across_chunks(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(
        _config(tmp_path, clean_mock, ui_context_chars=4000, max_body_bytes=20000)
    )
    upstream = _ContextEchoStreamingUpstream()
    with TestClient(app) as client:
        app.state.pipeline._upstream = upstream
        response = client.post(
            "/ui/chat",
            json=_chat(
                "Summarise the document.",
                document_context=[
                    {"name": "note.txt", "text": f"Customer PAN {PAN} is listed."}
                ],
                stream=True,
            ),
            headers=AUTH,
        )
    assert response.status_code == 200
    events = _sse_events(response.text)
    deltas = "".join(
        str(event["content"]) for event in events if event.get("type") == "delta"
    )
    done_events = [event for event in events if event.get("type") == "done"]
    assert done_events
    done = done_events[-1]
    assert PAN in deltas
    assert "<TJ_" not in deltas
    assert done["reply"] == deltas
    assert PAN in done["reply"]
    assert done.get("restore_warning") is None
    trace = done["trace"]
    assert "<TJ_PAN_" in trace["upstream_reply_raw"]
    assert PAN not in trace["upstream_reply_raw"]
    assert PAN in trace["restored_reply"]
    outbound = upstream.payloads[0]["messages"]
    assert outbound[0]["role"] == "system"
    assert "<TJ_PAN_" in outbound[0]["content"]
    assert PAN not in json.dumps(outbound)


def test_ui_chat_stream_restores_repeated_placeholders_and_warns_safely(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(
        _config(tmp_path, clean_mock, ui_context_chars=4000, max_body_bytes=20000)
    )
    aadhaar = "8000 0000 0008"
    prompt = f"PAN {PAN} twice {PAN}. Aadhaar {aadhaar} again {aadhaar}."
    with TestClient(app) as client:
        app.state.pipeline._upstream = _TokenStreamingUpstream()
        response = client.post(
            "/ui/chat",
            json=_chat(prompt, stream=True),
            headers=AUTH,
        )
    assert response.status_code == 200
    events = _sse_events(response.text)
    deltas = "".join(
        str(event["content"]) for event in events if event.get("type") == "delta"
    )
    done = [event for event in events if event.get("type") == "done"][-1]
    assert done["reply"] == deltas
    assert deltas.count(PAN) == 2
    assert deltas.count(aadhaar) == 1
    trace = done["trace"]
    raw = trace["upstream_reply_raw"]
    outbound = trace["outbound"]["messages"][-1]["content"]
    issued = list(dict.fromkeys(re.findall(r"<TJ_[A-Z_]+_\d+_[0-9a-f]{6}>", outbound)))
    assert issued
    for token in issued:
        assert token not in deltas
        assert token in raw
    altered = issued[0][:-7] + ("0" if issued[0][-7] != "0" else "1") + issued[0][-6:]
    assert altered in deltas
    warning = done["restore_warning"]
    assert warning is not None
    assert warning["unrestored_count"] == 1
    assert warning["entity_types"] == {"PAN": 1}
    dumped = json.dumps(warning)
    assert PAN not in dumped
    assert aadhaar not in dumped
    for token in issued:
        assert token not in dumped
    assert altered not in dumped
