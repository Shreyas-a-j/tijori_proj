"""Tests for self-service workspace creation."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from tests.conftest import write_keys_file
from tijori_lite.app import create_app
from tijori_lite.config import Config

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY = REPO_ROOT / "config" / "policy.yaml"
RAW_KEY = "key-workspace-test-raw-123"
AUTH = {"Authorization": f"Bearer {RAW_KEY}"}


def _config(tmp_path: Path, upstream: str, **over: object) -> Config:
    keys = tmp_path / "keys.yaml"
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


def test_localhost_workspace_creation_is_self_service_and_hash_only(
    tmp_path: Path, clean_mock: str
) -> None:
    keys = tmp_path / "workspace-keys.yaml"
    app = create_app(_config(tmp_path, clean_mock, keys_file=str(keys)))
    with TestClient(app) as client:
        first = client.post("/ui/workspaces")
        assert first.status_code == 201
        first_body = first.json()
        raw_key = first_body["key"]
        workspace_id = first_body["workspace_id"]
        assert raw_key.startswith("key-")
        assert workspace_id == first_body["id"]
        assert workspace_id.startswith("workspace-")
        assert first_body["keys"] == [{"id": workspace_id}]
        saved = keys.read_text(encoding="utf-8")
        assert raw_key not in saved
        assert "sha256" in saved

        assert client.get("/ui/keys").status_code == 401
        listed = client.get(
            "/ui/keys", headers={"Authorization": f"Bearer {raw_key}"}
        )
        assert listed.status_code == 200
        assert listed.json()["current_key_id"] == workspace_id

        # Localhost stays self-service after keys exist.
        second = client.post("/ui/workspaces")
        assert second.status_code == 201
        second_body = second.json()
        assert second_body["workspace_id"] != workspace_id
        assert second_body["key"] != raw_key
        assert {item["id"] for item in second_body["keys"]} == {
            workspace_id,
            second_body["workspace_id"],
        }
        saved = keys.read_text(encoding="utf-8")
        assert raw_key not in saved and second_body["key"] not in saved

        rows = app.state.pipeline._audit.fetch_recent()
    assert rows
    assert {row["key_id"] for row in rows} == {
        workspace_id,
        second_body["workspace_id"],
    }
    assert all(row["decision"] == "allowed" for row in rows)
    assert all(row["entity_counts"] == {} for row in rows)
    assert raw_key not in json.dumps(rows)
    assert second_body["key"] not in json.dumps(rows)


def test_non_localhost_workspace_creation_requires_existing_key(
    tmp_path: Path, clean_mock: str
) -> None:
    keys = tmp_path / "keys.yaml"
    write_keys_file(keys, "demo", RAW_KEY)
    app = create_app(_config(tmp_path, clean_mock, host="0.0.0.0", keys_file=str(keys)))
    with TestClient(app) as client:
        missing = client.post("/ui/workspaces")
        bad = client.post(
            "/ui/workspaces", headers={"Authorization": "Bearer key-not-valid"}
        )
        created = client.post("/ui/workspaces", headers=AUTH)
    assert missing.status_code == 401
    assert bad.status_code == 401
    assert created.status_code == 201
    body = created.json()
    assert body["key"].startswith("key-")
    assert body["workspace_id"].startswith("workspace-")
    saved = keys.read_text(encoding="utf-8")
    assert body["key"] not in saved
    assert "demo" in saved
    assert body["workspace_id"] in saved


def test_workspace_creation_write_failure_does_not_add_key(
    tmp_path: Path, clean_mock: str, monkeypatch
) -> None:
    keys = tmp_path / "keys.yaml"
    app = create_app(_config(tmp_path, clean_mock, keys_file=str(keys)))

    def fail_save(path, entries):
        raise OSError("disk full")

    monkeypatch.setattr("tijori_lite.app.save_keys", fail_save)
    with TestClient(app) as client:
        response = client.post("/ui/workspaces")
        status = client.get("/ui/status").json()
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "keys_write_failed"
    assert status["auth_enabled"] is False
    assert status["key_count"] == 0
    assert not keys.exists()
