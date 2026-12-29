"""API tests: auth, size limit, validation, startup rules, forwarding."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.conftest import mock_received, write_keys_file
from tijori_lite.app import create_app
from tijori_lite.auth import (
    hash_key,
    load_keys,
    parse_bearer,
    requires_keys,
    verify_key,
)
from tijori_lite.config import Config, load_config
from tijori_lite.errors import ConfigError, UpstreamError
from tijori_lite.upstream import UpstreamClient

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY = REPO_ROOT / "config" / "policy.yaml"
RAW_KEY = "key-test-raw-123"


def _config(tmp_path: Path, upstream: str, **over) -> Config:
    keys = tmp_path / "keys.yaml"
    write_keys_file(keys, "demo", RAW_KEY)
    base = dict(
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
    return Config(**base)


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {RAW_KEY}"}


def _chat(content: object, **extra: object) -> dict:
    body = {"model": "mock-model", "messages": [{"role": "user", "content": content}]}
    body.update(extra)
    return body


def test_missing_or_invalid_key_gives_401_and_zero_upstream(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        r1 = client.post("/v1/chat/completions", json=_chat("hello"))
        r2 = client.post(
            "/v1/chat/completions", json=_chat("hello"), headers={"Authorization": "Bearer wrong"}
        )
    assert r1.status_code == 401
    assert r2.status_code == 401
    assert mock_received(clean_mock) == []
    body = r1.json()
    assert set(body["error"]) >= {"message", "type", "code"}


def test_oversized_body_gives_413_and_zero_upstream(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock, max_body_bytes=200))
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=_chat("x" * 500), headers=_auth())
    assert response.status_code == 413
    assert mock_received(clean_mock) == []


def test_oversized_body_without_content_length_gives_413(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock, max_body_bytes=200))
    payload = json.dumps(_chat("y" * 500)).encode()
    with TestClient(app) as client:
        response = client.post(
            "/v1/chat/completions",
            content=iter([payload]),
            headers={**_auth(), "Content-Type": "application/json"},
        )
    assert response.status_code == 413
    assert mock_received(clean_mock) == []


@pytest.mark.parametrize(
    "body",
    [
        _chat("hi", stream=True),
        _chat([{"type": "image_url", "image_url": {"url": "http://x"}}]),
        _chat("hi", tools=[{"type": "function", "function": {"name": "x"}}]),
        _chat("hi", n=2),
        {"model": "m", "messages": []},
        {"messages": [{"role": "user", "content": "hi"}]},
    ],
)
def test_invalid_schema_and_unsupported_features_give_400(
    tmp_path: Path, clean_mock: str, body: dict
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=body, headers=_auth())
    assert response.status_code == 400
    assert mock_received(clean_mock) == []


def test_invalid_json_gives_400_without_echo(tmp_path: Path, clean_mock: str) -> None:
    canary = "CANARY_ABCDE1234F_TEXT"
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/v1/chat/completions",
            content=("{" + canary).encode(),
            headers={**_auth(), "Content-Type": "application/json"},
        )
    assert response.status_code == 400
    assert canary not in response.text
    assert mock_received(clean_mock) == []


def test_validation_error_does_not_echo_input(tmp_path: Path, clean_mock: str) -> None:
    canary = "CANARY_VALUE_DO_NOT_ECHO"
    app = create_app(_config(tmp_path, clean_mock))
    body = {"model": canary, "messages": [{"role": canary, "content": canary}]}
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=body, headers=_auth())
    assert response.status_code == 400
    assert canary not in response.text


def test_valid_request_masks_and_restores_and_scans_all_roles(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    pan = "ABCPE1234F"
    body = {
        "model": "mock-model",
        "messages": [
            {"role": "system", "content": f"system PAN {pan}"},
            {"role": "assistant", "content": f"assistant PAN {pan}"},
            {
                "role": "user",
                "content": [{"type": "text", "text": f"user PAN {pan}"}],
            },
        ],
    }
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=body, headers=_auth())
    assert response.status_code == 200
    received = mock_received(clean_mock)
    assert len(received) == 1
    assert pan not in received[0]
    sent = json.loads(received[0])
    assert set(sent) <= {"model", "messages", "temperature", "max_tokens", "n"}
    contents = [m["content"] for m in sent["messages"]]
    assert all(pan not in text and "<TJ_PAN_" in text for text in contents)
    reply = response.json()
    # The mock echoes the last user message, so its restored PAN appears once.
    assert pan in reply["choices"][0]["message"]["content"]


def test_unscanned_fields_are_not_forwarded(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    body = {
        "model": "mock-model",
        "messages": [
            {
                "role": "user",
                "content": "hello",
                "name": "UNSCANNED_NAME_FIELD",
            }
        ],
        "user": "UNSCANNED_USER_FIELD",
        "metadata": {"secret": "UNSCANNED_METADATA_FIELD"},
        "temperature": 0.2,
        "max_tokens": 32,
    }
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=body, headers=_auth())
    assert response.status_code == 200
    received = mock_received(clean_mock)[0]
    assert "UNSCANNED" not in received
    sent = json.loads(received)
    assert set(sent) == {"model", "messages", "temperature", "max_tokens"}
    assert sent["messages"] == [{"role": "user", "content": "hello"}]


def test_block_returns_422_types_only_and_zero_upstream(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    pem = "-----BEGIN PRIVATE KEY-----\nMIIFAKE\n-----END PRIVATE KEY-----"
    with TestClient(app) as client:
        response = client.post(
            "/v1/chat/completions", json=_chat(f"key {pem}"), headers=_auth()
        )
    assert response.status_code == 422
    assert response.json()["entity_types"] == ["PEM_PRIVATE_KEY"]
    assert "MIIFAKE" not in response.text
    assert mock_received(clean_mock) == []


def test_rejected_requests_are_audited(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock, max_body_bytes=200))
    with TestClient(app) as client:
        client.post("/v1/chat/completions", json=_chat("hello"))
        client.post("/v1/chat/completions", json=_chat("x" * 500), headers=_auth())
        client.post("/v1/chat/completions", json={"bad": "schema"}, headers=_auth())
        rows = app.state.pipeline._audit.fetch_recent()
    decisions = sorted(row["decision"] for row in rows)
    assert decisions == ["rejected_auth", "rejected_invalid", "rejected_oversize"]


def test_healthz(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_ui_page_is_served_without_a_key(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "Tijori Lite" in response.text
    assert "/v1/chat/completions" in response.text


def test_server_refuses_non_localhost_without_keys(tmp_path: Path, clean_mock: str) -> None:
    cfg = _config(tmp_path, clean_mock, host="0.0.0.0", keys_file=str(tmp_path / "missing.yaml"))
    app = create_app(cfg)
    with pytest.raises(RuntimeError):
        with TestClient(app):
            pass


def test_server_refuses_empty_keys_on_non_localhost(tmp_path: Path, clean_mock: str) -> None:
    empty = tmp_path / "empty.yaml"
    empty.write_text("", encoding="utf-8")
    cfg = _config(tmp_path, clean_mock, host="0.0.0.0", keys_file=str(empty))
    app = create_app(cfg)
    with pytest.raises(RuntimeError):
        with TestClient(app):
            pass


def test_invalid_policy_stops_startup(tmp_path: Path, clean_mock: str) -> None:
    bad = tmp_path / "policy.yaml"
    bad.write_text("version: 1\ndefault_action: nope\n", encoding="utf-8")
    from tijori_lite.contracts import PolicyError

    cfg = _config(tmp_path, clean_mock, policy_path=str(bad))
    app = create_app(cfg)
    with pytest.raises(PolicyError):
        with TestClient(app):
            pass


def test_upstream_failure_gives_502(tmp_path: Path) -> None:
    dead_url = "http://127.0.0.1:1"
    app = create_app(_config(tmp_path, dead_url, upstream_timeout=1.0))
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=_chat("hello"), headers=_auth())
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_unavailable"


def test_auth_helpers_and_genkey_cli(tmp_path: Path) -> None:
    raw = "key-demo-secret"
    entries = load_keys(tmp_path / "missing.yaml")
    assert entries == []
    assert parse_bearer(f"Bearer {raw}") == raw
    assert parse_bearer("Bearer ") is None
    assert parse_bearer(None) is None
    assert requires_keys("0.0.0.0") is True
    assert requires_keys("127.0.0.1") is False
    from tijori_lite.auth import KeyEntry

    entries = [KeyEntry(id="a", sha256=hash_key("key-a")), KeyEntry(id="b", sha256=hash_key("key-b"))]
    assert verify_key("key-a", entries) == "a"
    assert verify_key("key-b", entries) == "b"
    assert verify_key("key-c", entries) is None

    out = tmp_path / "keys.yaml"
    proc = subprocess.run(
        [sys.executable, "-m", "tijori_lite.auth", "genkey", "--id", "demo", "--out", str(out)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    generated = [line for line in proc.stdout.splitlines() if line.startswith("key-")]
    assert len(generated) == 1
    loaded = load_keys(out)
    assert len(loaded) == 1
    assert loaded[0].id == "demo"
    assert verify_key(generated[0], loaded) == "demo"
    assert generated[0] not in out.read_text(encoding="utf-8")


def test_upstream_empty_api_key_sends_no_authorization_header() -> None:
    client = UpstreamClient("http://localhost:9000", "")
    assert "Authorization" not in client.headers()
    client2 = UpstreamClient("http://localhost:9000", "key-up")
    assert client2.headers()["Authorization"] == "Bearer key-up"


async def test_upstream_maps_errors_and_sends_expected_payload() -> None:
    seen: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"choices": []})

    transport = httpx.MockTransport(handler)
    client = UpstreamClient("http://localhost:9000", "", transport=transport)
    result = await client.complete({"model": "m", "messages": []})
    assert result == {"choices": []}
    assert seen[0].url.path == "/v1/chat/completions"
    assert "authorization" not in {k.lower() for k in seen[0].headers}

    async def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="CANARY_BODY")

    client = UpstreamClient("http://localhost:9000", "", transport=httpx.MockTransport(failing))
    with pytest.raises(UpstreamError) as exc:
        await client.complete({"model": "m", "messages": []})
    assert "CANARY_BODY" not in str(exc.value)
    assert exc.value.status_code == 500


async def test_upstream_stream_falls_back_to_non_stream_when_stream_is_rejected() -> None:
    seen: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if body.get("stream") is True:
            return httpx.Response(
                400,
                json={"error": {"message": "CANARY_STREAM_REJECTED"}},
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"role": "assistant", "content": "fallback reply"}}
                ]
            },
        )

    client = UpstreamClient(
        "http://localhost:9000", "", transport=httpx.MockTransport(handler)
    )
    chunks = [
        chunk
        async for chunk in client.complete_stream(
            {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
        )
    ]
    assert "".join(chunks) == "fallback reply"
    assert len(seen) == 2
    assert seen[0].get("stream") is True
    assert "stream" not in seen[1]


async def test_upstream_stream_does_not_fall_back_on_auth_error() -> None:
    calls: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return httpx.Response(401, json={"error": {"message": "CANARY_AUTH"}})

    client = UpstreamClient(
        "http://localhost:9000", "", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(UpstreamError) as exc:
        async for _chunk in client.complete_stream(
            {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
        ):
            pass
    assert len(calls) == 1
    assert exc.value.status_code == 401
    assert "CANARY_AUTH" not in str(exc.value)


def test_config_defaults_and_invalid_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TIJORI_NEURAL", raising=False)
    monkeypatch.delenv("TIJORI_UPSTREAM_TIMEOUT", raising=False)
    cfg = load_config()
    assert cfg.host == "127.0.0.1"
    assert cfg.upstream_timeout >= 180.0
    monkeypatch.setenv("TIJORI_NEURAL", "maybe")
    with pytest.raises(ConfigError):
        load_config()
