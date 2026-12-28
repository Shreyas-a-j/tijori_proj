"""Tests for the browser UI support endpoints and document helpers."""

from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from tests.conftest import mock_received, write_keys_file
from tijori_lite.app import create_app
from tijori_lite.config import Config
from tijori_lite.documents import DocumentError, build_docx, extract_text

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY = REPO_ROOT / "config" / "policy.yaml"
RAW_KEY = "key-ui-test-raw-123"
AUTH = {"Authorization": f"Bearer {RAW_KEY}"}
PAN = "ABCPE1234F"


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


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _doc(name: str, text: str) -> dict[str, str]:
    return {"name": name, "data_base64": _b64(text.encode("utf-8"))}


def _chat(content: str, **extra: object) -> dict[str, object]:
    body: dict[str, object] = {
        "model": "mock-model",
        "messages": [{"role": "user", "content": content}],
    }
    body.update(extra)
    return body


def test_extract_text_txt_md_and_docx_roundtrip() -> None:
    result = extract_text("notes.md", "# Title\nPAN ABCPE1234F".encode())
    assert result.kind == "text"
    assert "ABCPE1234F" in result.text

    docx_bytes = build_docx("Report", "Line one\nLine two & <tag>")
    extracted = extract_text("report.docx", docx_bytes)
    assert extracted.kind == "docx"
    assert "Report" in extracted.text
    assert "Line one" in extracted.text
    assert "Line two & <tag>" in extracted.text


def test_extract_text_rejects_unsupported_and_empty() -> None:
    for name, data in [("run.exe", b"x"), ("empty.txt", b""), ("bad.pdf", b"not a pdf")]:
        try:
            extract_text(name, data)
        except DocumentError as exc:
            assert "content" not in str(exc).lower() or "no readable" in str(exc).lower()
        else:  # pragma: no cover
            raise AssertionError(f"{name} should have failed")


def test_ui_document_masks_returns_offsets_and_audits(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/documents/process",
            json=_doc("customer.txt", f"Customer PAN {PAN} for review."),
            headers=AUTH,
        )
        # Original text is returned to the authenticated browser only, never audited.
        rows = app.state.pipeline._audit.fetch_recent()
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "masked"
    assert PAN in body["original_text"]
    assert PAN not in body["masked_text"]
    assert "<TJ_PAN_" in body["masked_text"]
    assert body["entity_counts"] == {"PAN": 1}
    assert any(f["entity_type"] == "PAN" and f["action"] == "mask" for f in body["findings"])
    assert len(rows) == 1
    assert rows[0]["decision"] == "masked"
    assert rows[0]["entity_counts"] == {"PAN": 1}
    assert PAN not in json.dumps(rows)


def test_ui_document_extracts_and_masks_aadhaar_with_all_first_digits(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    aadhaar = "8000 0000 0008"
    with TestClient(app) as client:
        response = client.post(
            "/ui/documents/process",
            json=_doc("aadhaar.txt", f"UIDAI Aadhaar No. {aadhaar}\nName: Synthetic"),
            headers=AUTH,
        )
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "masked"
    assert body["entity_counts"] == {"AADHAAR": 1}
    assert aadhaar in body["original_text"]
    assert aadhaar not in body["masked_text"]
    assert "<TJ_AADHAAR_" in body["masked_text"]
    assert any(
        finding["entity_type"] == "AADHAAR" for finding in body["findings"]
    )


def test_ui_document_blocked_returns_result_without_masked_copy(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    content = "-----BEGIN RSA PRIVATE KEY-----\nMIIBOgIBAAJBAK\n-----END RSA PRIVATE KEY-----"
    with TestClient(app) as client:
        response = client.post(
            "/ui/documents/process",
            json=_doc("key.txt", content),
            headers=AUTH,
        )
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "blocked"
    assert body["blocked_types"] == ["PEM_PRIVATE_KEY"]
    assert body["masked_text"] == ""
    assert body["original_text"]
    assert mock_received(clean_mock) == []


def test_ui_document_rejects_auth_bad_type_and_oversize(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(
        _config(tmp_path, clean_mock, max_upload_bytes=100, max_body_bytes=4096)
    )
    with TestClient(app) as client:
        assert client.post("/ui/documents/process", json=_doc("a.txt", "hi")).status_code == 401
        bad_type = client.post(
            "/ui/documents/process",
            json=_doc("a.exe", "hi"),
            headers=AUTH,
        )
        assert bad_type.status_code == 400
        too_big = client.post(
            "/ui/documents/process",
            json=_doc("a.txt", "x" * 300),
            headers=AUTH,
        )
        assert too_big.status_code == 413
        rows = app.state.pipeline._audit.fetch_recent()
    decisions = sorted(row["decision"] for row in rows)
    assert "rejected_auth" in decisions
    assert "rejected_invalid" in decisions
    assert "rejected_oversize" in decisions
    assert mock_received(clean_mock) == []


def test_ui_chat_trace_shows_masked_payload_and_restored_reply(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/chat",
            json=_chat(f"Mera PAN {PAN} hai. Repeat it."),
            headers=AUTH,
        )
    assert response.status_code == 200
    body = response.json()
    trace = body["tijori_trace"]
    assert trace["decision"] == "masked"
    outbound = trace["outbound"]["messages"][0]["content"]
    assert PAN not in outbound
    assert "<TJ_PAN_" in outbound
    assert trace["upstream_reply_raw"]
    assert "<TJ_PAN_" in trace["upstream_reply_raw"]
    assert PAN in trace["restored_reply"]
    assert body["choices"][0]["message"]["content"] == trace["restored_reply"]
    assert body["word_count"] > 0
    received = mock_received(clean_mock)
    assert len(received) == 1
    assert PAN not in received[0]
    assert "<TJ_PAN_" in received[0]


def test_ui_chat_with_document_context_masks_context_and_reports_budget(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(
        _config(tmp_path, clean_mock, ui_context_chars=1000, max_body_bytes=20000)
    )
    with TestClient(app) as client:
        response = client.post(
            "/ui/chat",
            json=_chat(
                "Summarise the document.",
                document_context=[
                    {"name": "one.txt", "text": f"{PAN} " + "alpha " * 400},
                    {"name": "two.txt", "text": "beta " * 400},
                ],
            ),
            headers=AUTH,
        )
    assert response.status_code == 200
    body = response.json()
    assert len(body["context"]) == 2
    assert all(item["truncated"] for item in body["context"])
    trace = body["tijori_trace"]
    assert trace["outbound"]["messages"][0]["role"] == "system"
    first_masked = trace["outbound"]["messages"][0]["content"]
    assert PAN not in first_masked
    assert "<TJ_PAN_" in first_masked
    assert trace["messages"][0]["masked"] == first_masked


def test_ui_chat_blocked_stops_before_upstream(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/chat",
            json=_chat("-----BEGIN RSA PRIVATE KEY-----\nabc"),
            headers=AUTH,
        )
    assert response.status_code == 422
    body = response.json()
    assert body["entity_types"] == ["PEM_PRIVATE_KEY"]
    assert body["tijori_trace"]["decision"] == "blocked"
    assert body["tijori_trace"]["outbound"] is None
    assert mock_received(clean_mock) == []


def test_ui_chat_long_answer_word_count_and_limits(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock, max_body_bytes=5000))
    text = " ".join(["word"] * 505)
    with TestClient(app) as client:
        no_auth = client.post("/ui/chat", json=_chat("hello"))
        assert no_auth.status_code == 401
        long_reply = client.post("/ui/chat", json=_chat(text), headers=AUTH)
        assert long_reply.status_code == 200
        assert long_reply.json()["word_count"] > 500
        oversize = client.post("/ui/chat", json=_chat("x" * 6000), headers=AUTH)
        assert oversize.status_code == 413
        rows = app.state.pipeline._audit.fetch_recent()
    assert len(mock_received(clean_mock)) == 1
    decisions = [row["decision"] for row in rows]
    assert "rejected_auth" in decisions
    assert "rejected_oversize" in decisions


def test_ui_export_builds_docx_and_requires_auth(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    payload = {
        "title": "Masked report",
        "filename": "masked-report",
        "content": f"PAN is {PAN} & <tag>",
        "format": "docx",
    }
    with TestClient(app) as client:
        assert client.post("/ui/export", json=payload).status_code == 401
        response = client.post("/ui/export", json=payload, headers=AUTH)
        md = client.post(
            "/ui/export",
            json={**payload, "format": "md"},
            headers=AUTH,
        )
        bad = client.post(
            "/ui/export",
            json={**payload, "format": "pdf"},
            headers=AUTH,
        )
        rows = app.state.pipeline._audit.fetch_recent()
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert 'filename="masked-report.docx"' in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "Masked report" in xml
    assert "PAN is" in xml
    assert "&amp;" in xml
    assert "&lt;tag&gt;" in xml
    assert md.status_code == 200
    assert md.text.startswith("# Masked report")
    assert bad.status_code == 400
    # Export does not audit, including auth rejections.
    assert rows == []


def test_ui_page_contains_new_controls(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.get("/")
    assert response.status_code == 200
    html = response.text
    assert "Tijori Lite" in html
    assert "Gateway proof" in html
    assert "/ui/documents/process" in html
    assert "/ui/chat" in html
    assert "/v1/chat/completions" in html
    assert "wordCount > 500" in html


def test_prepare_context_respects_budget(tmp_path: Path, clean_mock: str) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app):
        context, info = app.state.ui.prepare_context(
            [
                {"name": "a.txt", "text": "A" * 2000},
                {"name": "b.txt", "text": "B" * 2000},
            ],
            budget=1200,
        )
    assert context is not None
    assert len(info) == 2
    assert all(item["included_chars"] == 600 for item in info)
    assert all(item["truncated"] for item in info)
