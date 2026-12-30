"""Tests for the browser UI support endpoints and document helpers."""

from __future__ import annotations

import base64
import io
import json
import subprocess
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from tests.conftest import mock_received, write_keys_file
from tijori_lite import documents as documents_module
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


def test_image_ocr_uses_page_layout_mode(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name == "tesseract" else None

    def fake_run(args: list[str], timeout: int) -> subprocess.CompletedProcess[bytes]:
        calls.append(list(args))
        return subprocess.CompletedProcess(
            args, 0, b"GOVERNMENT OF INDIA\nRamesh Kumar\nDOB: 01/01/1990\n"
        )

    monkeypatch.setattr(documents_module.shutil, "which", fake_which)
    monkeypatch.setattr(documents_module, "_run_tool", fake_run)

    extracted = extract_text("card.png", b"fake-image")

    assert len(calls) == 1
    assert calls[0][-2:] == ["--psm", "3"]
    assert "Ramesh Kumar" in extracted.text


def test_image_ocr_falls_back_to_block_mode_when_layout_mode_is_empty(
    monkeypatch,
) -> None:
    calls: list[list[str]] = []

    def fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name == "tesseract" else None

    def fake_run(args: list[str], timeout: int) -> subprocess.CompletedProcess[bytes]:
        calls.append(list(args))
        if args[-1] == "3":
            return subprocess.CompletedProcess(args, 0, b"")
        return subprocess.CompletedProcess(args, 0, b"Name: Ramesh Kumar\n")

    monkeypatch.setattr(documents_module.shutil, "which", fake_which)
    monkeypatch.setattr(documents_module, "_run_tool", fake_run)

    extracted = extract_text("card.png", b"fake-image")

    assert [call[-1] for call in calls] == ["3", "6"]
    assert "Ramesh Kumar" in extracted.text


def _write_ocr_output(outbase: str, text: str, confidence: float) -> None:
    Path(outbase + ".txt").write_text(text, encoding="utf-8")
    words = text.split()
    rows = [
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
        "left\ttop\twidth\theight\tconf\ttext"
    ]
    for index, word in enumerate(words):
        rows.append(
            f"5\t1\t1\t1\t1\t{index + 1}\t{100 + index * 80}\t100\t60\t24\t"
            f"{confidence}\t{word}"
        )
    Path(outbase + ".tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")


def test_image_ocr_preprocessing_picks_higher_confidence_result(
    monkeypatch,
) -> None:
    tesseract_calls: list[list[str]] = []
    ffmpeg_calls: list[list[str]] = []

    def fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in {"tesseract", "ffmpeg"} else None

    def fake_run(args: list[str], timeout: int) -> subprocess.CompletedProcess[bytes]:
        if args[0].endswith("ffmpeg"):
            ffmpeg_calls.append(list(args))
            Path(args[-1]).write_bytes(b"processed-image")
            return subprocess.CompletedProcess(args, 0, b"")
        tesseract_calls.append(list(args))
        path = args[1]
        outbase = args[2]
        if "normalized" in path:
            _write_ocr_output(
                outbase,
                "GOVERNMENT OF INDIA\nName: Ramesh Kumar\nDOB: 01/01/1990\n",
                80.0,
            )
        else:
            _write_ocr_output(
                outbase,
                "GOVERNMENT OF INDIA\nName: Ramesh Kumar\n"
                "DOB: 01/01/1990\nPAN: ABCPE 1234 F\n",
                96.0,
            )
        return subprocess.CompletedProcess(args, 0, b"")

    monkeypatch.setattr(documents_module.shutil, "which", fake_which)
    monkeypatch.setattr(documents_module, "_run_tool", fake_run)

    extracted = extract_text("scan.png", b"fake-image")

    assert "ABCPE 1234 F" in extracted.text
    assert ffmpeg_calls
    assert any("normalized" in call[-1] for call in ffmpeg_calls)
    assert any("binary" in call[-1] for call in ffmpeg_calls)
    assert any("--dpi" in call and "300" in call for call in tesseract_calls)
    assert not any(call[-1] == "0" for call in tesseract_calls)


def test_image_ocr_corrects_orientation_and_selects_script_language(
    monkeypatch,
) -> None:
    rotated = False
    tesseract_calls: list[list[str]] = []
    ffmpeg_filters: list[str] = []

    def fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in {"tesseract", "ffmpeg"} else None

    def fake_run(args: list[str], timeout: int) -> subprocess.CompletedProcess[bytes]:
        nonlocal rotated
        if args[0].endswith("ffmpeg"):
            filter_chain = args[args.index("-vf") + 1]
            ffmpeg_filters.append(filter_chain)
            if "transpose=1" in filter_chain:
                rotated = True
            Path(args[-1]).write_bytes(b"image")
            return subprocess.CompletedProcess(args, 0, b"")
        tesseract_calls.append(list(args))
        if "stdout" in args:
            return subprocess.CompletedProcess(
                args,
                0,
                b"Rotate: 90\nScript: Devanagari\nScript confidence: 5.0\n",
            )
        if rotated and "corrected" in args[1]:
            _write_ocr_output(
                args[2],
                "Name: Ramesh Kumar\nDOB: 01/01/1990\nAadhaar No. : 8000 0000 0008\n",
                96.0,
            )
        else:
            _write_ocr_output(args[2], "unreadable scrambled text", 30.0)
        return subprocess.CompletedProcess(args, 0, b"")

    monkeypatch.setattr(documents_module.shutil, "which", fake_which)
    monkeypatch.setattr(documents_module, "_run_tool", fake_run)

    extracted = extract_text("rotated-card.png", b"fake-image")

    assert "Ramesh Kumar" in extracted.text
    assert "8000 0000 0008" in extracted.text
    assert any("transpose=1" in chain for chain in ffmpeg_filters)
    assert any(
        call[3:5] == ["-l", "eng+hin+mar"] for call in tesseract_calls
    )
    assert any("0" in call and "osd" in call for call in tesseract_calls)


def test_tsv_metrics_estimates_skew_angle() -> None:
    rows = [
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
        "left\ttop\twidth\theight\tconf\ttext",
        "5\t1\t1\t1\t1\t1\t100\t100\t60\t24\t95\tGOVERNMENT",
        "5\t1\t1\t1\t1\t2\t200\t112\t60\t24\t95\tOF",
    ]
    confidence, words, skew = documents_module._parse_tsv_metrics(
        "\n".join(rows) + "\n"
    )
    assert confidence == 95.0
    assert words == 2
    assert skew is not None
    assert 6.0 < skew < 7.5


def test_extract_pdf_ocrs_only_untexted_pages_in_mixed_pdf(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_which(name: str) -> str | None:
        if name in {"pdftotext", "pdfinfo", "pdftoppm", "tesseract"}:
            return f"/usr/bin/{name}"
        return None

    def fake_run(args: list[str], timeout: int) -> subprocess.CompletedProcess[bytes]:
        calls.append(list(args))
        tool = args[0]
        if tool.endswith("pdfinfo"):
            return subprocess.CompletedProcess(args, 0, b"Pages: 2\n")
        if tool.endswith("pdftotext"):
            return subprocess.CompletedProcess(
                args, 0, b"Digital page one has readable text\f\f"
            )
        if tool.endswith("pdftoppm"):
            page_no = args[args.index("-f") + 1]
            prefix = args[-1]
            Path(f"{prefix}-{page_no}.png").write_bytes(b"rendered-page")
            return subprocess.CompletedProcess(args, 0, b"")
        if "stdout" in args:
            return subprocess.CompletedProcess(args, 0, b"Rotate: 0\nScript: Latin\n")
        _write_ocr_output(
            args[2],
            "OCR page two Aadhaar No. 8000 0000 0008",
            95.0,
        )
        return subprocess.CompletedProcess(args, 0, b"")

    monkeypatch.setattr(documents_module.shutil, "which", fake_which)
    monkeypatch.setattr(documents_module, "_run_tool", fake_run)

    extracted = extract_text("mixed.pdf", b"%PDF-fake")

    assert "Digital page one has readable text" in extracted.text
    assert "OCR page two" in extracted.text
    assert "8000 0000 0008" in extracted.text
    assert any("OCR" in warning for warning in extracted.warnings)
    render_calls = [call for call in calls if call[0].endswith("pdftoppm")]
    assert len(render_calls) == 1
    assert render_calls[0][render_calls[0].index("-r") + 1] == "300"
    assert render_calls[0][render_calls[0].index("-f") + 1] == "2"
    assert render_calls[0][render_calls[0].index("-l") + 1] == "2"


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
    assert body["entity_counts"] == {"AADHAAR": 1, "PERSON": 1}
    assert aadhaar in body["original_text"]
    assert "Synthetic" in body["original_text"]
    assert aadhaar not in body["masked_text"]
    assert "Synthetic" not in body["masked_text"]
    assert "<TJ_AADHAAR_" in body["masked_text"]
    assert "<TJ_PERSON_" in body["masked_text"]
    assert any(
        finding["entity_type"] == "AADHAAR" for finding in body["findings"]
    )
    assert any(
        finding["entity_type"] == "PERSON" for finding in body["findings"]
    )


def test_ui_document_masks_all_identity_fields_and_reports_offsets(
    tmp_path: Path, clean_mock: str, caplog
) -> None:
    caplog.set_level("DEBUG", logger="tijori_lite")
    text = (
        "Government of India\n"
        "Name: Ramesh Kumar\n"
        "Father's Name: Suresh Kumar\n"
        "Date of Birth: 01/01/1990\n"
        "Gender: Male\n"
        "Address: 12 Sample Street,\n"
        "Bengaluru, Karnataka 560001\n"
        "PAN: ABCPE 1234 F\n"
        "Aadhaar No. : 8000 0000 0008\n"
    )
    sensitive = [
        "Ramesh Kumar",
        "Suresh Kumar",
        "01/01/1990",
        "Male",
        "12 Sample Street,\nBengaluru, Karnataka 560001",
        "ABCPE 1234 F",
        "8000 0000 0008",
    ]
    expected_counts = {
        "PERSON": 2,
        "DOB": 1,
        "GENDER": 1,
        "ADDRESS": 1,
        "PAN": 1,
        "AADHAAR": 1,
    }
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/documents/process",
            json=_doc("identity.txt", text),
            headers=AUTH,
        )
        rows = app.state.pipeline._audit.fetch_recent()
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "masked"
    assert body["entity_counts"] == expected_counts
    for finding in body["findings"]:
        span = text[finding["start"] : finding["end"]]
        assert span
        assert finding["action"] == "mask"
    assert len(body["findings"]) == sum(expected_counts.values())
    for value in sensitive:
        assert value in body["original_text"]
        assert value not in body["masked_text"]
    for placeholder in (
        "<TJ_PERSON_",
        "<TJ_DOB_",
        "<TJ_GENDER_",
        "<TJ_ADDRESS_",
        "<TJ_PAN_",
        "<TJ_AADHAAR_",
    ):
        assert placeholder in body["masked_text"]
    assert body["findings"] == sorted(
        body["findings"], key=lambda item: (item["start"], item["end"])
    )
    assert rows and rows[0]["entity_counts"] == expected_counts
    audit_text = json.dumps(rows)
    log_text = "\n".join(record.getMessage() for record in caplog.records)
    for value in sensitive:
        assert value not in audit_text
        assert value not in log_text


def test_ui_document_masks_unlabelled_card_name_and_standalone_gender(
    tmp_path: Path, clean_mock: str
) -> None:
    text = (
        "GOVERNMENT OF INDIA\n"
        "PHOTO\n"
        "Ramesh Kumar\n"
        "DOB: 01/01/1990\n"
        "Male\n"
        "Aadhaar No. : 8000 0000 0008\n"
        "Address: 12 Sample Street, Bengaluru, Karnataka 560001\n"
    )
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        response = client.post(
            "/ui/documents/process",
            json=_doc("aadhaar-card.txt", text),
            headers=AUTH,
        )
    assert response.status_code == 200
    body = response.json()
    assert body["entity_counts"] == {
        "PERSON": 1,
        "DOB": 1,
        "GENDER": 1,
        "AADHAAR": 1,
        "ADDRESS": 1,
    }
    for value in (
        "Ramesh Kumar",
        "01/01/1990",
        "Male",
        "8000 0000 0008",
        "12 Sample Street, Bengaluru, Karnataka 560001",
    ):
        assert value in body["original_text"]
        assert value not in body["masked_text"]
    for placeholder in (
        "<TJ_PERSON_",
        "<TJ_DOB_",
        "<TJ_GENDER_",
        "<TJ_AADHAAR_",
        "<TJ_ADDRESS_",
    ):
        assert placeholder in body["masked_text"]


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


def test_ui_chat_trace_masks_prose_identity_fields_in_outbound_payload(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock))
    prompt = (
        "My name is Rahul Sharma and my father's name is Suresh Sharma. "
        "My DOB is 12/03/1990 and my address is 12 MG Road, Pune 411001. "
        f"Gender: Male. PAN: {PAN}."
    )
    sensitive = [
        "Rahul Sharma",
        "Suresh Sharma",
        "12/03/1990",
        "12 MG Road, Pune 411001",
        "Male",
        PAN,
    ]
    with TestClient(app) as client:
        response = client.post("/ui/chat", json=_chat(prompt), headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    trace = body["tijori_trace"]
    outbound = trace["outbound"]["messages"][-1]["content"]
    assert trace["decision"] == "masked"
    for value in sensitive:
        assert value not in outbound
    for placeholder in (
        "<TJ_PERSON_",
        "<TJ_DOB_",
        "<TJ_ADDRESS_",
        "<TJ_GENDER_",
        "<TJ_PAN_",
    ):
        assert placeholder in outbound
    assert trace["messages"][-1]["masked"] == outbound
    received = mock_received(clean_mock)
    assert len(received) == 1
    for value in sensitive:
        assert value not in received[0]
    for value in sensitive:
        assert value in trace["restored_reply"]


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


def test_ui_chat_long_reply_and_answer_exports_contain_restored_values(
    tmp_path: Path, clean_mock: str
) -> None:
    app = create_app(_config(tmp_path, clean_mock, max_body_bytes=20000))
    prompt = f"PAN {PAN} " + " ".join(["word"] * 505)
    with TestClient(app) as client:
        chat = client.post("/ui/chat", json=_chat(prompt), headers=AUTH)
        assert chat.status_code == 200
        body = chat.json()
        reply = body["choices"][0]["message"]["content"]
        assert body["word_count"] > 500
        assert PAN in reply
        assert "<TJ_PAN_" not in reply
        trace = body["tijori_trace"]
        assert "<TJ_PAN_" in trace["upstream_reply_raw"]
        assert PAN not in trace["upstream_reply_raw"]
        assert body.get("restore_warning") is None
        md = client.post(
            "/ui/export",
            json={
                "title": "Tijori Lite answer",
                "filename": "answer-1",
                "content": reply,
                "format": "md",
            },
            headers=AUTH,
        )
        docx = client.post(
            "/ui/export",
            json={
                "title": "Tijori Lite answer",
                "filename": "answer-1",
                "content": reply,
                "format": "docx",
            },
            headers=AUTH,
        )
    assert md.status_code == 200
    assert PAN in md.text
    assert "<TJ_PAN_" not in md.text
    assert docx.status_code == 200
    with zipfile.ZipFile(io.BytesIO(docx.content)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert PAN in xml
    assert "&lt;TJ_PAN_" not in xml


def test_ui_chat_masks_free_prose_person_proof_restore_and_no_leak(
    tmp_path: Path, clean_mock: str, caplog
) -> None:
    import logging

    caplog.set_level(logging.DEBUG)
    name = "Shreyas Jadhav"
    prompt = f"{name} is a Person."
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        resp = client.post("/ui/chat", json=_chat(prompt), headers=AUTH)
        assert resp.status_code == 200
        body = resp.json()
        trace = body["tijori_trace"]
        assert trace["decision"] == "masked"
        finding = trace["messages"][0]["findings"][0]
        assert finding["entity_type"] == "PERSON"
        assert prompt[finding["start"] : finding["end"]] == name
        # Gateway proof shows Before masking (original) and After masking (placeholder).
        outbound = trace["outbound"]["messages"][-1]["content"]
        assert outbound != prompt
        assert trace["messages"][0]["masked"] == outbound
        assert name not in outbound
        assert "<TJ_PERSON_" in outbound
        assert name not in trace["upstream_reply_raw"]
        assert "<TJ_PERSON_" in trace["upstream_reply_raw"]
        assert name in trace["restored_reply"]
        # Reply returned to the browser restores the placeholder.
        reply = body["choices"][0]["message"]["content"]
        assert name in reply
        assert "<TJ_PERSON_" not in reply
        # Upstream provider never received the raw name.
        received = mock_received(clean_mock)
        assert received
        assert all(name not in item for item in received)
        assert any("<TJ_PERSON_" in item for item in received)
        rows = app.state.pipeline._audit.fetch_recent()
    assert len(rows) == 1
    assert rows[0]["decision"] == "masked"
    assert rows[0]["entity_counts"] == {"PERSON": 1}
    assert name not in json.dumps(rows)
    assert name not in caplog.text


def test_ui_chat_masks_person_in_ordinary_sentence_to_placeholder(
    tmp_path: Path, clean_mock: str
) -> None:
    name = "Shreyas Jadhav"
    prompt = f"{name} is a human."
    app = create_app(_config(tmp_path, clean_mock))
    with TestClient(app) as client:
        resp = client.post("/ui/chat", json=_chat(prompt), headers=AUTH)
    assert resp.status_code == 200
    trace = resp.json()["tijori_trace"]
    assert trace["decision"] == "masked"
    outbound = trace["outbound"]["messages"][-1]["content"]
    assert name not in outbound
    assert "<TJ_PERSON_" in outbound
    assert outbound.endswith(" is a human.")
    received = mock_received(clean_mock)
    assert received
    assert all(name not in item for item in received)
    assert any("<TJ_PERSON_" in item for item in received)
