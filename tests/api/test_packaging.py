"""Tests for PWA assets, launcher helpers and the extension build."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import socket
import zipfile
from pathlib import Path

import pytest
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
            "chatgpt-bridge.js",
            "sidepanel.html",
            "sidepanel.css",
            "sidepanel.js",
            "icons/icon-128.png",
            "fonts/manrope-latin.woff2",
        } <= names
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["manifest_version"] == 3
        assert manifest["version"] == "0.3.0"
        assert len(manifest["description"]) <= 132
        assert "ChatGPT" in manifest["description"]
        assert manifest["side_panel"]["default_path"] == "sidepanel.html"
        assert manifest["background"]["service_worker"] == "background.js"
        assert set(manifest["permissions"]) >= {"storage", "sidePanel"}
        assert "http://localhost/*" in manifest["host_permissions"]
        assert "http://127.0.0.1/*" in manifest["host_permissions"]
        content_scripts = manifest["content_scripts"]
        assert len(content_scripts) == 1
        entry = content_scripts[0]
        assert set(entry["matches"]) == {"https://chatgpt.com/*", "https://chat.openai.com/*"}
        assert entry["js"] == ["chatgpt-bridge.js"]
        assert entry["run_at"] == "document_idle"
        assert entry.get("all_frames") is not True
        for source in manifest["icons"].values():
            assert source in names
        panel_html = archive.read("sidepanel.html").decode("utf-8")
        assert '<script src="sidepanel.js"></script>' in panel_html
        assert "<script>" not in panel_html
        assert 'id="workspace-gate"' in panel_html
        assert 'id="gate-generate"' in panel_html
        assert 'id="online-key"' in panel_html
        assert 'id="online-models-status"' in panel_html
        assert 'id="online-model-select"' not in panel_html
        assert 'id="online-preset"' not in panel_html
        online_start = panel_html.index('id="provider-online"')
        online_end = panel_html.index("</section>", online_start)
        online_panel = panel_html[online_start:online_end]
        assert "Load models" not in online_panel
        assert 'id="online-url"' not in online_panel
        assert 'id="online-model"' not in online_panel
        assert 'id="local-url"' in panel_html
        assert 'id="local-refresh"' in panel_html
        assert 'id="tray"' in panel_html
        assert 'id="tray-export"' in panel_html
        assert "Nothing exports automatically." in panel_html
        panel_js = archive.read("sidepanel.js").decode("utf-8")
        assert "/ui/workspaces" in panel_js
        assert "/ui/export" in panel_js
        assert "maskedPromptFromTrace" in panel_js
        assert "scheduleOnlineModelFetch" in panel_js
        assert "pickFetchedModel" in panel_js
        assert "function detectOnlineProvider(apiKey)" in panel_js
        assert "function applyDetectedOnlineProvider(key)" in panel_js
        assert "ONLINE_PROVIDERS" in panel_js
        assert "sk-or-" in panel_js
        assert "https://openrouter.ai/api" in panel_js
        assert "openai/gpt-4o-mini" in panel_js
        assert "gsk_" in panel_js
        assert "https://api.groq.com/openai" in panel_js
        assert "llama-3.3-70b-versatile" in panel_js
        assert "xai-" in panel_js
        assert "https://api.x.ai" in panel_js
        assert "sk-ant-" in panel_js
        assert "state.provider.mode = \"online\"" in panel_js
        assert "base_url: detected.baseUrl" in panel_js
        assert "Paste an API key to load models." not in panel_js
        assert 'id="online-model-select"' not in panel_js
        assert "fillPlaceholders(maskedPre, message.content || \"\")" in panel_js
        assert "fillPlaceholders(rawPre, typeof rawReply === \"string\"" in panel_js
        panel_css = archive.read("sidepanel.css").decode("utf-8")
        assert "mark.ph" in panel_css
        background_js = archive.read("background.js").decode("utf-8")
        assert "/ui/mask" in background_js
        assert "/ui/restore" in background_js
        assert "senderAllowed" in background_js
        assert "sender.id !== chrome.runtime.id" in background_js
        assert "sender.frameId === 0" in background_js
        assert "chrome.runtime.onMessage.addListener" in background_js
        assert "findings" not in background_js
        assert "console.log" not in background_js
        bridge_js = archive.read("chatgpt-bridge.js").decode("utf-8")
        assert "tijori.mask" in bridge_js
        assert "tijori.restore" in bridge_js
        assert "chrome.runtime.sendMessage" in bridge_js
        assert "preventDefault" in bridge_js
        assert "stopImmediatePropagation" in bridge_js
        assert 'attachShadow({ mode: "closed" })' in bridge_js
        assert "innerHTML" not in bridge_js
        assert "console.log" not in bridge_js
        assert "localStorage" not in bridge_js
        assert "document.cookie" not in bridge_js
        assert "fetch(" not in bridge_js
        assert "The prompt was not sent" in bridge_js
    second = tmp_path / "second.zip"
    module.build_extension(out_path=second)
    assert output.read_bytes() == second.read_bytes()


def test_extension_build_rejects_missing_content_script(tmp_path: Path) -> None:
    module = _load_build_module()
    source = REPO_ROOT / "extension"
    copied = tmp_path / "extension"
    shutil.copytree(source, copied)
    (copied / "chatgpt-bridge.js").unlink()
    with pytest.raises(module.ExtensionBuildError, match="chatgpt-bridge.js"):
        module.build_extension(out_path=tmp_path / "out.zip", extension_dir=copied)


def test_extension_restores_model_replies_and_avoids_masked_outputs() -> None:
    panel_js = (REPO_ROOT / "extension" / "sidepanel.js").read_text(encoding="utf-8")
    panel_css = (REPO_ROOT / "extension" / "sidepanel.css").read_text(encoding="utf-8")
    background_js = (REPO_ROOT / "extension" / "background.js").read_text(encoding="utf-8")
    bridge_js = (REPO_ROOT / "extension" / "chatgpt-bridge.js").read_text(encoding="utf-8")
    # The masked pre-send document draft is not a user-facing output entry.
    assert "addOutput" not in panel_js
    assert "Pre-send masked ." in panel_js
    # Long answers, chat replies and warnings use the restored reply data.
    assert "content: reply," in panel_js
    assert "restore_warning" in panel_js
    assert "restoreWarningMessage" in panel_js
    assert "showRestoreWarning" in panel_js
    assert "proof-warning" in panel_css
    # The bridge forwards safe restore warnings without tokens or originals.
    assert "safeRestoreWarning" in background_js
    assert "restore_warning" in background_js
    assert "restore_warning" in bridge_js
    assert "showRestored(result.text, result.warning)" in bridge_js
    assert "showUnrestored(text, result.warning)" in bridge_js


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
