"""Tests for /ui/preflight and /ui/scope."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from tests.api.test_ui_features import PAN, _config
from tijori_lite.app import create_app

RAW_KEY = "key-ui-test-raw-123"
AUTH = {"Authorization": f"Bearer {RAW_KEY}"}
PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIBOgIBAAJBAK\n-----END RSA PRIVATE KEY-----"


def test_preflight_masked_no_audit_no_upstream(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/preflight",
            json={"messages": [{"role": "user", "content": f"PAN {PAN}"}]},
            headers=AUTH,
        )
        rows = app.state.pipeline._audit.fetch_recent()
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "masked"
    assert body["blocked"] is False
    assert body["entity_counts"] == {"PAN": 1}
    assert PAN not in body["masked_text"]
    assert "<TJ_PAN_" in body["masked_text"]
    assert "session_id" not in body
    assert rows == []


def test_preflight_blocked_returns_422(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/preflight",
            json={"messages": [{"role": "user", "content": PEM}]},
            headers=AUTH,
        )
        rows = app.state.pipeline._audit.fetch_recent()
    assert response.status_code == 422
    body = response.json()
    assert body["blocked"] is True
    assert body["blocked_types"] == ["PEM_PRIVATE_KEY"]
    assert "BEGIN RSA PRIVATE KEY" not in json.dumps(body)
    assert rows == []


def test_preflight_no_findings(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/preflight",
            json={"text": "hello plain text"},
            headers=AUTH,
        )
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "allowed"
    assert body["findings"] == []
    assert body["masked_text"] == "hello plain text"
    assert not any(
        finding["action"] in {"mask", "block"} for finding in body["findings"]
    )


def test_preflight_masks_person_context_name(tmp_path: Path, clean_mock: str) -> None:
    original = "Shreyas Jadhav is a Person."
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/preflight",
            json={"text": original},
            headers=AUTH,
        )

    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "masked"
    assert body["entity_types"] == ["PERSON"]
    assert body["original_text"] == original
    assert body["masked_text"] != original
    assert re.fullmatch(r"<TJ_PERSON_1_[0-9a-f]{6}> is a Person\.", body["masked_text"])
    assert body["findings"] == [
        {
            "message_index": 0,
            "role": "user",
            "entity_type": "PERSON",
            "start": 0,
            "end": len("Shreyas Jadhav"),
            "action": "mask",
        }
    ]


def test_preflight_masks_general_free_prose_person(
    tmp_path: Path, clean_mock: str
) -> None:
    original = "Shreyas Jadhav is a human."
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/preflight",
            json={"text": original},
            headers=AUTH,
        )

    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "masked"
    assert body["entity_types"] == ["PERSON"]
    assert body["original_text"] == original
    assert body["masked_text"] != original
    assert re.fullmatch(
        r"<TJ_PERSON_1_[0-9a-f]{6}> is a human\.", body["masked_text"]
    )


def test_preflight_allowed_findings_have_no_mask_or_block_action(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/preflight",
            json={"text": "Contact me at shreyas@example.com."},
            headers=AUTH,
        )

    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "allowed"
    assert any(finding["entity_type"] == "EMAIL" for finding in body["findings"])
    assert all(finding["action"] == "allow" for finding in body["findings"])
    assert body["masked_text"] == body["original_text"]


def test_preflight_auth_required(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/preflight",
            json={"messages": [{"role": "user", "content": "hi"}]},
        )
    assert response.status_code == 401


def test_scope_returns_lists() -> None:
    import tempfile
    from pathlib import Path

    tmp = Path(tempfile.mkdtemp())
    from tests.conftest import write_keys_file

    keys = tmp / "keys.yaml"
    write_keys_file(keys, "demo", RAW_KEY)
    from tijori_lite.config import Config

    POLICY = Path("/home/shreyas/Documents/mini_proj/tijori_lite/config/policy.yaml")
    app = create_app(
        Config(
            host="127.0.0.1",
            port=8080,
            keys_file=str(keys),
            policy_path=str(POLICY),
            audit_db=str(tmp / "audit.db"),
            upstream_url="http://127.0.0.1:9000",
            upstream_api_key="",
            max_body_bytes=4096,
            neural=False,
            upstream_timeout=180.0,
        )
    )
    with TestClient(app) as client:
        response = client.get("/ui/scope")
    assert response.status_code == 200
    body = response.json()
    assert "PAN" in body["in_scope"]["masked"]
    assert "PEM_PRIVATE_KEY" in body["in_scope"]["blocked"]
    assert "EMAIL" in body["in_scope"]["allowed"]
    assert body["out_of_scope"]
    assert "compliance" in body["note"].lower() or "guarantee" in body["note"].lower()
