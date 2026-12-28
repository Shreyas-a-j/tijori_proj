"""Tests for PWA assets, launcher helpers and the extension build."""

from __future__ import annotations

import importlib.util
import json
import os
import socket
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from tests.conftest import write_keys_file
from tijori_lite import launcher
from tijori_lite.app import create_app
from tijori_lite.config import Config

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY = REPO_ROOT / "config" / "policy.yaml"
RAW_KEY = "key-packaging-test-123"


def _config(tmp_path: Path, upstream: str) -> Config:
    keys = tmp_path / "keys.yaml"
    write_keys_file(keys, "demo", RAW_KEY)
    return Config(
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


def _load_build_module():
    path = REPO_ROOT / "scripts" / "build_extension.py"
    spec = importlib.util.spec_from_file_location("build_extension", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pwa_manifest_service_worker_and_icons_served(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        page = client.get("/")
        manifest_response = client.get("/manifest.webmanifest")
        worker = client.get("/sw.js")
        icon = client.get("/static/icons/icon-192.png")
    assert page.status_code == 200
    assert 'rel="manifest"' in page.text
    assert 'id="install-app"' in page.text
    assert "navigator.serviceWorker.register" in page.text

    assert manifest_response.status_code == 200
    assert manifest_response.headers["content-type"].startswith("application/manifest+json")
    manifest = manifest_response.json()
    assert manifest["name"] == "Tijori Lite"
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "/"
    sizes = {item["sizes"] for item in manifest["icons"]}
    assert {"192x192", "512x512"} <= sizes

    assert worker.status_code == 200
    assert worker.headers["content-type"].startswith("text/javascript")
    assert worker.headers["service-worker-allowed"] == "/"
    assert "fetch" in worker.text

    assert icon.status_code == 200
    assert icon.headers["content-type"].startswith("image/png")
    assert icon.content.startswith(b"\x89PNG\r\n\x1a\n")


def test_extension_build_produces_publishable_zip(tmp_path: Path) -> None:
    module = _load_build_module()
    output = tmp_path / "tijori-extension.zip"
    result = module.build_extension(out_path=output)
    assert result == output
    assert output.exists()
    with zipfile.ZipFile(output) as archive:
        names = set(archive.namelist())
        assert {
            "manifest.json",
            "background.js",
            "sidepanel.html",
            "sidepanel.css",
            "sidepanel.js",
            "icons/icon-128.png",
            "fonts/manrope-latin.woff2",
        } <= names
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["manifest_version"] == 3
        assert manifest["version"] == "0.2.0"
        assert manifest["side_panel"]["default_path"] == "sidepanel.html"
        assert manifest["background"]["service_worker"] == "background.js"
        assert set(manifest["permissions"]) >= {"storage", "sidePanel"}
        assert "http://localhost/*" in manifest["host_permissions"]
        assert "http://127.0.0.1/*" in manifest["host_permissions"]
        for source in manifest["icons"].values():
            assert source in names
        panel_html = archive.read("sidepanel.html").decode("utf-8")
        assert '<script src="sidepanel.js"></script>' in panel_html
        assert "<script>" not in panel_html
        assert 'id="workspace-gate"' in panel_html
        assert 'id="gate-generate"' in panel_html
        assert 'id="tray"' in panel_html
        assert 'id="tray-export"' in panel_html
        assert "Nothing exports automatically." in panel_html
        panel_js = archive.read("sidepanel.js").decode("utf-8")
        assert "/ui/workspaces" in panel_js
        assert "/ui/export" in panel_js
        assert "maskedPromptFromTrace" in panel_js
    second = tmp_path / "second.zip"
    module.build_extension(out_path=second)
    assert output.read_bytes() == second.read_bytes()


def test_launcher_picks_a_free_port_and_prepares_environment(
    monkeypatch,
) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        busy_port = int(sock.getsockname()[1])
        picked = launcher._pick_port("127.0.0.1", busy_port, attempts=10)
        assert picked != busy_port
        assert busy_port < picked <= busy_port + 9

    monkeypatch.setenv("TIJORI_HOST", "localhost")
    monkeypatch.setenv("TIJORI_PORT", "9999")
    launcher._prepare_environment("127.0.0.1", 8123)
    assert os.environ["TIJORI_HOST"] == "127.0.0.1"
    assert os.environ["TIJORI_PORT"] == "8123"
