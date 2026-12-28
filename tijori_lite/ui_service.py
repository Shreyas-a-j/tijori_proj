"""Helpers for the browser UI: document masking, context building and exports.

Nothing here logs or audits document text. Findings are returned as entity
types and offsets only; the original text is returned to the authenticated UI
caller so the browser can highlight and reuse it as chat context.
"""

from __future__ import annotations

import base64
import binascii
import logging
import time
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any

from tijori_lite.audit import AuditLog
from tijori_lite.config import Config
from tijori_lite.contracts import AuditRecord, Decision, Detector, PolicyLike
from tijori_lite.documents import (
    ALLOWED_EXTENSIONS,
    DocumentError,
    build_docx,
    extract_text,
)
from tijori_lite.masking import Vault, apply_policy

logger = logging.getLogger("tijori_lite.ui")


class UiError(Exception):
    """UI request failure with a safe, static message."""

    def __init__(self, status_code: int, message: str, error_type: str, code: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.error_type = error_type
        self.code = code


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _safe_name(name: str) -> str:
    base = PurePosixPath(name.replace("\\", "/")).name.strip()
    return base[:200] or "upload"


class UiService:
    def __init__(
        self,
        detector: Detector,
        policy: PolicyLike,
        audit: AuditLog,
        config: Config,
        *,
        clock: Any = time.perf_counter,
    ) -> None:
        self._detector = detector
        self._policy = policy
        self._audit = audit
        self._config = config
        self._clock = clock

    def _record(
        self,
        decision: Decision,
        counts: dict[str, int],
        key_id: str | None,
        started: float,
    ) -> AuditRecord:
        latency_ms = max(0.0, (self._clock() - started) * 1000.0)
        record = AuditRecord(
            ts=_now_iso(),
            key_id=key_id,
            entity_counts=dict(counts),
            decision=decision,
            latency_ms=latency_ms,
        )
        try:
            self._audit.record(record)
        except Exception:
            logger.warning("audit write failed")
        return record

    def process_document(
        self,
        name: object,
        data_base64: object,
        key_id: str | None,
        started: float,
    ) -> dict[str, Any]:
        if not isinstance(name, str) or not name.strip():
            self._record(Decision.REJECTED_INVALID, {}, key_id, started)
            raise UiError(400, "document name is required", "invalid_request_error", "invalid_document")
        if not isinstance(data_base64, str):
            self._record(Decision.REJECTED_INVALID, {}, key_id, started)
            raise UiError(400, "document data is required", "invalid_request_error", "invalid_document")

        safe_name = _safe_name(name)
        ext = PurePosixPath(safe_name).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            self._record(Decision.REJECTED_INVALID, {}, key_id, started)
            raise UiError(
                400,
                "unsupported file type",
                "invalid_request_error",
                "unsupported_file_type",
            )

        try:
            data = base64.b64decode(data_base64, validate=True)
        except (binascii.Error, ValueError):
            self._record(Decision.REJECTED_INVALID, {}, key_id, started)
            raise UiError(
                400,
                "document data must be valid base64",
                "invalid_request_error",
                "invalid_document",
            ) from None

        if len(data) > self._config.max_upload_bytes:
            self._record(Decision.REJECTED_OVERSIZE, {}, key_id, started)
            raise UiError(
                413,
                "document is too large",
                "invalid_request_error",
                "payload_too_large",
            )

        try:
            extraction = extract_text(safe_name, data)
        except DocumentError as exc:
            self._record(Decision.REJECTED_INVALID, {}, key_id, started)
            raise UiError(
                400,
                str(exc),
                "invalid_request_error",
                "document_extraction_failed",
            ) from None

        text = extraction.text
        warnings = list(extraction.warnings)
        truncated = False
        cap = self._config.ui_max_extracted_chars
        if len(text) > cap:
            text = text[:cap]
            truncated = True
            warnings.append(
                f"Text was truncated to {cap} characters before scanning and masking."
            )

        try:
            findings = self._detector.detect(text)
        except Exception:
            self._record(Decision.REJECTED_DETECTOR_ERROR, {}, key_id, started)
            raise UiError(500, "detection failed", "server_error", "detector_error") from None

        try:
            finding_trace: list[dict[str, Any]] = []
            for finding in findings:
                action = self._policy.action_for(finding.entity_type)
                action_value = action.value if hasattr(action, "value") else str(action)
                finding_trace.append(
                    {
                        "entity_type": finding.entity_type,
                        "start": finding.start,
                        "end": finding.end,
                        "action": action_value,
                    }
                )
            result = apply_policy(text, findings, self._policy, Vault())
        except Exception:
            self._record(Decision.REJECTED_DETECTOR_ERROR, {}, key_id, started)
            raise UiError(500, "policy processing failed", "server_error", "policy_error") from None

        if result.blocked:
            decision = Decision.BLOCKED
        elif result.masked_count > 0:
            decision = Decision.MASKED
        else:
            decision = Decision.ALLOWED
        record = self._record(decision, dict(result.counts), key_id, started)

        return {
            "name": safe_name,
            "kind": extraction.kind,
            "original_text": text,
            "masked_text": "" if result.blocked else result.text,
            "findings": finding_trace,
            "entity_counts": dict(result.counts),
            "decision": decision.value,
            "blocked_types": list(result.blocked_types),
            "warnings": warnings,
            "truncated": truncated,
            "latency_ms": record.latency_ms,
        }

    def prepare_context(
        self, documents: object, budget: int | None = None
    ) -> tuple[str | None, list[dict[str, Any]]]:
        if not isinstance(documents, list) or not documents:
            return None, []
        usable: list[dict[str, str]] = []
        for item in documents:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            text = item.get("text")
            if isinstance(name, str) and isinstance(text, str) and text.strip():
                usable.append({"name": _safe_name(name), "text": text})
        if not usable:
            return None, []

        total_budget = budget if budget is not None else self._config.ui_context_chars
        per_doc = max(500, total_budget // len(usable))
        remaining = total_budget
        info: list[dict[str, Any]] = []
        sections: list[str] = []
        for doc in usable:
            original_len = len(doc["text"])
            allowance = max(0, min(per_doc, remaining))
            included = doc["text"][:allowance]
            remaining = max(0, remaining - len(included))
            was_truncated = len(included) < original_len
            info.append(
                {
                    "name": doc["name"],
                    "original_chars": original_len,
                    "included_chars": len(included),
                    "truncated": was_truncated,
                }
            )
            section = f"--- FILE: {doc['name']} ---\n{included}"
            if was_truncated:
                section += "\n...[document truncated to fit context budget]"
            sections.append(section)

        header = (
            "Uploaded document context follows. The gateway masks sensitive values "
            "before this context reaches the model."
        )
        return header + "\n\n" + "\n\n".join(sections), info


def export_document(payload: object) -> tuple[bytes, str, str]:
    """Build an exportable document. Returns (content, media_type, filename)."""
    if not isinstance(payload, dict):
        raise UiError(400, "export body must be an object", "invalid_request_error", "invalid_export")
    content = payload.get("content")
    if not isinstance(content, str):
        raise UiError(400, "content must be a string", "invalid_request_error", "invalid_export")
    title = payload.get("title", "Tijori Lite document")
    if not isinstance(title, str):
        title = "Tijori Lite document"
    fmt = str(payload.get("format", "docx")).lower()
    if fmt not in {"docx", "md", "txt"}:
        raise UiError(400, "unsupported export format", "invalid_request_error", "invalid_export")
    raw_name = payload.get("filename", "tijori-document")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raw_name = "tijori-document"
    base = _safe_name(raw_name)
    stem = PurePosixPath(base).stem or "tijori-document"
    safe_stem = "".join(
        ch for ch in stem if ch.isalnum() or ch in "._- " 
    ).strip(" .") or "tijori-document"

    if fmt == "docx":
        return (
            build_docx(title, content),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            f"{safe_stem}.docx",
        )
    if fmt == "md":
        body = f"# {title}\n\n{content}\n"
    else:
        body = f"{title}\n\n{content}\n"
    return body.encode("utf-8"), "text/plain; charset=utf-8", f"{safe_stem}.{fmt}"
