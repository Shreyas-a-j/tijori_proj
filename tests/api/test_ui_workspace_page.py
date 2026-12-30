"""Static/contract tests for the workspace-first web UI shell."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from tests.conftest import write_keys_file
from tijori_lite.app import create_app
from tijori_lite.config import Config

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY = REPO_ROOT / "config" / "policy.yaml"
RAW_KEY = "key-ui-page-test-raw-123"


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


def _html(tmp_path: Path, clean_mock: str) -> str:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.get("/")
    assert response.status_code == 200
    return response.text


def test_ui_page_has_welcome_and_workspace_controls(tmp_path: Path, clean_mock: str) -> None:
    html = _html(tmp_path, clean_mock)
    for marker in [
        'id="welcome-screen"',
        'id="welcome-enter-form"',
        'id="welcome-key"',
        'id="welcome-generate"',
        "New workspace",
        'id="workspace-switcher"',
        'id="workspace-new"',
        'id="workspace-switch"',
        'id="new-chat-btn"',
        'id="conversation-list"',
        'id="sidebar-toggle"',
    ]:
        assert marker in html
    assert 'id="lock-screen"' not in html
    assert "Tijori Lite" in html


def test_ui_page_has_navigation_tray_theme_and_removal_controls(
    tmp_path: Path, clean_mock: str
) -> None:
    html = _html(tmp_path, clean_mock)
    for view in ["chat", "documents", "outputs", "keys", "provider"]:
        assert f'data-view="{view}"' in html
    for theme in ["light", "dark", "system"]:
        assert f'data-theme-choice="{theme}"' in html
    for marker in [
        "Select &amp; export tray",
        'id="tray-toggle"',
        'id="tray-select-all"',
        'id="tray-select-none"',
        'id="tray-export"',
        "Select all",
        "Select none",
        "Export selected (.docx)",
        'id="clear-docs-btn"',
        'id="clear-outputs-btn"',
        "Clear all documents",
        "Clear all outputs",
        'id="composer-model"',
        'name="theme-color"',
        "prefers-color-scheme: dark",
    ]:
        assert marker in html
    # Per-document and per-output removal buttons are created in JS.
    assert '"Remove"' in html
    assert "Remove this document" in html
    assert "Remove this output" in html


def test_ui_floating_panels_support_horizontal_resize(
    tmp_path: Path, clean_mock: str
) -> None:
    html = _html(tmp_path, clean_mock)
    for marker in [
        'id="workspace-menu-resize"',
        'id="reveal-resize-left"',
        'id="reveal-resize-right"',
        'id="toast-resize"',
        'role="separator"',
        'aria-orientation="vertical"',
        "cursor: ew-resize",
        "bindHorizontalResize",
        "positionWorkspaceMenu",
        "tijori_workspace_menu_width_v1",
        "tijori_modal_width_v1",
        "tijori_toast_width_v1",
    ]:
        assert marker in html
    assert html.count('id="workspace-menu"') == 1
    assert html.count('id="workspace-menu-resize"') == 1


def test_ui_document_highlights_use_actions_and_entity_titles(
    tmp_path: Path, clean_mock: str
) -> None:
    html = _html(tmp_path, clean_mock)
    assert '"hl-allow"' in html
    assert "mark.title = range.entityType" in html
    assert "return a.start - b.start || b.end - a.end;" in html


def test_ui_gateway_proof_highlights_masked_placeholders(
    tmp_path: Path, clean_mock: str
) -> None:
    html = _html(tmp_path, clean_mock)
    assert 'fillPlaceholders(maskedPre, maskedContent || "(no content)")' in html
    assert "fillPlaceholders(pre, stringifyMessageContent(message.content))" in html
    assert 'fillPlaceholders(pre, typeof rawReply === "string"' in html
    assert 'mark.title = tagged ? "Masked " + tagged[1] : "Masked placeholder"' in html
    assert 'el("mark", "ph", placeholder)' in html
    assert "masked tokens highlighted" in html
    assert "Before masking" in html
    assert "After masking" in html
    assert "original message" in html


def test_ui_provider_auto_selects_loaded_model_when_current_is_stale(
    tmp_path: Path, clean_mock: str
) -> None:
    html = _html(tmp_path, clean_mock)
    assert "pickFetchedModel(models)" in html
    assert "currentMissing" in html
    assert '" · selected " + cfg.model' in html
    assert "nonChat" in html
    assert "gpt-4o-mini" in html
    assert "scheduleOnlineModelFetch(350)" in html
    assert "scheduleOnlineModelFetch(50)" in html
    assert "modelFetchSerial" in html
    assert "gpt-4.1-mini" in html


def test_ui_online_provider_is_key_only_and_auto_detected(
    tmp_path: Path, clean_mock: str
) -> None:
    html = _html(tmp_path, clean_mock)
    start = html.index('id="provider-online-card"')
    end = html.index('</div>\n        </div>', start)
    online_card = html[start:end]
    # Only the API key input and an auto-status line remain.
    assert 'id="online-key"' in online_card
    assert 'id="online-key-toggle"' in online_card
    assert 'id="online-models-status"' in online_card
    for removed in [
        "online-preset",
        "online-url",
        'id="online-model"',
        "online-model-select",
        "online-model-list",
        "online-refresh",
        "Load models",
        "Provider preset",
        "Base URL",
    ]:
        assert removed not in online_card
    # Local provider controls stay intact.
    local_start = html.index('id="provider-local-card"')
    local_card = html[local_start:start]
    assert 'id="local-url"' in local_card
    assert 'id="local-model"' in local_card
    assert 'id="local-refresh"' in local_card
    assert "Load models" in local_card
    # Provider detection helper, base URLs, models and safe statuses.
    for marker in [
        "function detectOnlineProvider(apiKey)",
        "function applyDetectedOnlineProvider(key)",
        "function setOnlineStatus(message, kind)",
        "ONLINE_PROVIDERS",
        "UNSUPPORTED_KEY_PREFIXES",
        "sk-or-",
        "https://openrouter.ai/api",
        "openai/gpt-4o-mini",
        "gsk_",
        "https://api.groq.com/openai",
        "llama-3.3-70b-versatile",
        "xai-",
        "https://api.x.ai",
        "sk-proj-",
        "sk-svcacct-",
        "sk-admin-",
        "https://api.openai.com",
        "sk-ant-",
        "Anthropic API keys are not supported",
        "API key rejected.",
        "Could not reach provider.",
        'Connected · ',
        'state.provider.mode = "online"',
        "scheduleOnlineModelFetch(350)",
        "base_url: detected.baseUrl",
        "api_key: String(cfg.apiKey || \"\").trim()",
    ]:
        assert marker in html
    # Stale saved online base URL/model values are overridden on load.
    assert "base.online.preset = detected.preset" in html
    assert "base.online.baseUrl = detected.baseUrl" in html
    assert "base.online.model = detected.model" in html
    # No visible manual model-loading control in the online card.
    assert 'id="online-model-select"' not in html
    assert '"Paste an API key to load models."' not in html


def test_ui_script_persists_workspaces_locally_and_masks_tray(
    tmp_path: Path, clean_mock: str
) -> None:
    html = _html(tmp_path, clean_mock)
    for marker in [
        "/ui/workspaces",
        "indexedDB",
        "tijori_lite_workspaces_v1",
        "tijori_client_key_v1",
        "tijori_theme_v1",
        "tijori_online_key_v1::",
        "workspaceSessionKey",
        "maskedPromptFromTrace",
        "maskedReplyFromTrace",
        "Masked prompt sent upstream",
        "Masked upstream reply",
        "/ui/export",
        "wordCount > 500",
        "Gateway proof",
    ]:
        assert marker in html
    # Provider settings now live in the workspace record, never global storage.
    assert "tijori_provider_v1" not in html
    # Tray construction/export must never touch restored or raw document text.
    tray_start = html.index("/* Masked-only select and export tray */")
    tray_source = html[tray_start : html.index("/* Chat */", tray_start)]
    assert "restored_reply" not in tray_source
    assert "original_text" not in tray_source
    assert "upstream_reply_raw" in tray_source


def test_ui_document_upload_does_not_create_masked_output_entry(
    tmp_path: Path, clean_mock: str
) -> None:
    html = _html(tmp_path, clean_mock)
    assert 'addOutput(doc.name + " — masked"' not in html
    assert "Download pre-send masked ." in html
    assert "Answer documents from model replies appear here when ready." in html
    # Answer outputs still come from the restored reply variable.
    assert "const answerOutput = addOutput(" in html
    assert '"Tijori Lite answer",\n        reply,' in html
    # Document inspection still shows extracted original and masked text.
    assert 'fillPlaceholders(pre, doc.masked_text || "")' in html
    assert "Before masking — extracted text" in html
    assert "Masked text that can be forwarded" in html
    # Restore warnings are safe, non-blocking metadata.
    assert "restore_warning" in html
    assert "restoreWarningMessage" in html
    assert "showRestoreWarning" in html
    assert "proof-warning" in html


def test_ui_preflight_card_visibility_and_mask_preview(
    tmp_path: Path, clean_mock: str
) -> None:
    html = _html(tmp_path, clean_mock)
    start = html.index("function renderPreflightCard")
    end = html.index("\n  async function runPreflight()", start)
    renderer = html[start:end]
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the inline UI renderer"

    script = f"""
const card = {{ hidden: true, children: [], content: "" }};
card.classList = {{
  add(name) {{ if (name === "hidden") card.hidden = true; }},
  remove(name) {{ if (name === "hidden") card.hidden = false; }}
}};
Object.defineProperty(card, "textContent", {{
  get() {{ return card.content; }},
  set(value) {{ card.content = value; card.children = []; }}
}});
card.appendChild = function (child) {{ card.children.push(child); }};
const dollar = function () {{ return card; }};
const element = function (tag, className, text) {{
  return {{ tag, className, textContent: text }};
}};
const renderPreflightCard = new Function(
  "$", "el", {json.dumps(renderer + "; return renderPreflightCard;")}
)(dollar, element);
const cases = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const results = cases.map(function (data) {{
  renderPreflightCard(data);
  return {{ hidden: card.hidden, lines: card.children.map(function (child) {{
    return child.textContent;
  }}) }};
}});
process.stdout.write(JSON.stringify(results));
"""
    cases = [
        {"decision": "allowed", "findings": [], "original_text": "hello"},
        {
            "decision": "allowed",
            "findings": [{"entity_type": "EMAIL", "action": "allow"}],
            "original_text": "a@example.com",
            "masked_text": "a@example.com",
        },
        {
            "decision": "masked",
            "entity_types": ["PERSON"],
            "findings": [{"entity_type": "PERSON", "action": "mask"}],
            "original_text": "Shreyas Jadhav is a Person.",
            "masked_text": "<TJ_PERSON_1_abcdef> is a Person.",
        },
        {
            "decision": "masked",
            "entity_types": ["PERSON"],
            "findings": [{"entity_type": "PERSON", "action": "mask"}],
            "original_text": "same text",
            "masked_text": "same text",
        },
        {
            "decision": "blocked",
            "blocked": True,
            "entity_types": ["PEM_PRIVATE_KEY"],
            "findings": [{"entity_type": "PEM_PRIVATE_KEY", "action": "block"}],
        },
    ]
    result = subprocess.run(
        [node, "-e", script],
        check=False,
        capture_output=True,
        input=json.dumps(cases),
        text=True,
    )
    assert result.returncode == 0, "UI preflight renderer failed to execute"
    rendered = json.loads(result.stdout)
    assert rendered[0] == {"hidden": True, "lines": []}
    assert rendered[1] == {"hidden": True, "lines": []}
    assert rendered[2] == {
        "hidden": False,
        "lines": [
            "Sensitive data detected",
            "PERSON",
            "Before masking: Shreyas Jadhav is a Person.",
            "After masking: <TJ_PERSON_1_abcdef> is a Person.",
        ],
    }
    assert rendered[3] == {
        "hidden": False,
        "lines": ["Sensitive data detected", "PERSON"],
    }
    assert rendered[4] == {
        "hidden": False,
        "lines": ["Blocked - nothing will be sent", "PEM_PRIVATE_KEY"],
    }


def test_ui_chat_renders_safe_markdown_output(
    tmp_path: Path, clean_mock: str
) -> None:
    html = _html(tmp_path, clean_mock)
    for marker in [
        "renderMarkdownInto",
        "renderMarkdownNodes",
        "appendMarkdownInline",
        "safeMarkdownUrl",
        "md-table-wrap",
        "renderMarkdownInto(streamNode.bubble, streamText)",
        "renderMarkdownInto(node.bubble, reply)",
    ]:
        assert marker in html
    # Assistant replies are rendered structurally, not as raw markdown text.
    start = html.index("function normalizeMarkdown")
    end = html.index("function addMessage", start)
    markdown_source = html[start:end]
    assert "innerHTML" not in markdown_source
    assert "textContent" in markdown_source
    assert 'link.rel = "noopener noreferrer"' in markdown_source
    assert "javascript:" not in markdown_source
    # Chat output uses compact, readable spacing and typography.
    assert ".md p { margin: 0 0 12px; }" in html
    assert ".md pre {" in html
    assert ".md table {" in html
    assert ".long-summary" in html
    # Assistant output adapts to its content and available width.
    assert "width: auto; max-width: min(72ch, 100%);" in html
    assert "max-width: 100%;" in html
