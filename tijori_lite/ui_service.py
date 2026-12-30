"""Helpers for the browser UI: document masking, context building and exports.

Nothing here logs or audits document text. Findings are returned as entity
types and offsets only; the original text is returned to the authenticated UI
caller so the browser can highlight and reuse it as chat context.
"""

from __future__ import annotations

import base64
import binascii
import logging
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any

from tijori_lite.audit import AuditLog
from tijori_lite.config import Config
from tijori_lite.contracts import ENTITY_TYPES, Action, AuditRecord, Decision, Detector, PolicyLike
from tijori_lite.documents import (
    ALLOWED_EXTENSIONS,
    DocumentError,
    build_docx,
    extract_text,
)
from tijori_lite.masking import Vault, apply_policy, resolve_findings

logger = logging.getLogger("tijori_lite.ui")


class UiError(Exception):
    """UI request failure with a safe, static message."""

    def __init__(
        self,
        status_code: int,
        message: str,
        error_type: str,
        code: str,
        *,
        extra: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.error_type = error_type
        self.code = code
        self.extra = extra or {}


@dataclass(frozen=True)
class _MaskSession:
    key_id: str | None
    vault: Vault
    expires_at: float


class MaskSessionStore:
    """Short-lived, key-bound in-memory vaults for /ui/mask + /ui/restore.

    Only an opaque session id is returned to the caller. The mapping from
    placeholders to original values stays in process memory and is dropped on
    expiry or eviction. Nothing here is logged, audited or written to disk.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = 600.0,
        max_sessions: int = 256,
        clock: Any = time.monotonic,
    ) -> None:
        self.ttl_seconds = float(ttl_seconds)
        self._max_sessions = max(1, int(max_sessions))
        self._clock = clock
        self._sessions: OrderedDict[str, _MaskSession] = OrderedDict()
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        expired = [
            sid
            for sid, item in self._sessions.items()
            if now >= item.expires_at
        ]
        for sid in expired:
            self._sessions.pop(sid, None)

    def create(self, key_id: str | None, vault: Vault) -> str:
        now = float(self._clock())
        with self._lock:
            self._prune(now)
            while len(self._sessions) >= self._max_sessions:
                self._sessions.popitem(last=False)
            session_id = secrets.token_urlsafe(24)
            while session_id in self._sessions:
                session_id = secrets.token_urlsafe(24)
            self._sessions[session_id] = _MaskSession(
                key_id=key_id,
                vault=vault,
                expires_at=now + self.ttl_seconds,
            )
            return session_id

    def restore_with_report(
        self, session_id: str, text: str, key_id: str | None
    ) -> tuple[str, dict[str, Any] | None]:
        now = float(self._clock())
        with self._lock:
            item = self._sessions.get(session_id)
            if item is None:
                raise UiError(
                    404,
                    "mask session not found",
                    "invalid_request_error",
                    "session_not_found",
                )
            if now >= item.expires_at:
                self._sessions.pop(session_id, None)
                raise UiError(
                    410,
                    "mask session expired",
                    "invalid_request_error",
                    "session_expired",
                )
            if item.key_id != key_id:
                # Same response as an unknown session: do not reveal existence.
                raise UiError(
                    404,
                    "mask session not found",
                    "invalid_request_error",
                    "session_not_found",
                )
            return item.vault.restore_with_report(text)

    def restore(self, session_id: str, text: str, key_id: str | None) -> str:
        restored, _warning = self.restore_with_report(session_id, text, key_id)
        return restored


_MASK_ROLES = frozenset({"system", "user", "assistant"})


def _mask_content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if not isinstance(part, dict) or part.get("type") != "text":
                raise UiError(
                    400,
                    "only text message content is supported",
                    "invalid_request_error",
                    "invalid_mask_request",
                )
            text = part.get("text")
            if not isinstance(text, str):
                raise UiError(
                    400,
                    "text content parts must hold a text string",
                    "invalid_request_error",
                    "invalid_mask_request",
                )
            parts.append(text)
        return "\n".join(parts)
    raise UiError(
        400,
        "message content must be a string or text parts",
        "invalid_request_error",
        "invalid_mask_request",
    )


def _normalize_mask_messages(raw_messages: object) -> list[dict[str, str]]:
    if not isinstance(raw_messages, list) or not raw_messages:
        raise UiError(
            400,
            "messages must be a non-empty list",
            "invalid_request_error",
            "invalid_mask_request",
        )
    messages: list[dict[str, str]] = []
    for item in raw_messages:
        if not isinstance(item, dict):
            raise UiError(
                400,
                "each message must be an object",
                "invalid_request_error",
                "invalid_mask_request",
            )
        role = item.get("role")
        if role not in _MASK_ROLES:
            raise UiError(
                400,
                "message role is not supported",
                "invalid_request_error",
                "invalid_mask_request",
            )
        if "content" not in item:
            raise UiError(
                400,
                "message content is required",
                "invalid_request_error",
                "invalid_mask_request",
            )
        messages.append(
            {"role": role, "content": _mask_content_text(item.get("content"))}
        )
    return messages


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
        self._mask_sessions = MaskSessionStore(clock=clock)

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

    def mask_messages(
        self,
        raw_messages: object,
        key_id: str | None,
        started: float,
    ) -> dict[str, Any]:
        """Mask chat messages without calling a model or forwarding anything.

        Returns masked messages, a session id for same-key restoration, and
        metadata only (entity types, counts, offsets/actions, latency).
        """
        try:
            messages = _normalize_mask_messages(raw_messages)
        except UiError:
            self._record(Decision.REJECTED_INVALID, {}, key_id, started)
            raise

        vault = Vault()
        totals: dict[str, int] = {}
        masked_count = 0
        masked_messages: list[dict[str, str]] = []
        finding_trace: list[dict[str, Any]] = []

        for index, message in enumerate(messages):
            text = message["content"]
            try:
                findings = self._detector.detect(text)
            except Exception:
                self._record(Decision.REJECTED_DETECTOR_ERROR, totals, key_id, started)
                raise UiError(
                    500, "detection failed", "server_error", "detector_error"
                ) from None
            try:
                effective = resolve_findings(text, findings, self._policy)
                message_findings: list[dict[str, Any]] = []
                for finding, action in effective:
                    action_value = action.value if hasattr(action, "value") else str(action)
                    message_findings.append(
                        {
                            "message_index": index,
                            "role": message["role"],
                            "entity_type": finding.entity_type,
                            "start": finding.start,
                            "end": finding.end,
                            "action": action_value,
                        }
                    )
                result = apply_policy(
                    text, findings, self._policy, vault, resolved=effective
                )
            except Exception:
                self._record(Decision.REJECTED_DETECTOR_ERROR, totals, key_id, started)
                raise UiError(
                    500,
                    "policy processing failed",
                    "server_error",
                    "policy_error",
                ) from None

            finding_trace.extend(message_findings)
            for entity_type, count in result.counts.items():
                totals[entity_type] = totals.get(entity_type, 0) + count
            masked_count += result.masked_count
            if result.blocked:
                self._record(Decision.BLOCKED, totals, key_id, started)
                raise UiError(
                    422,
                    "request blocked by policy",
                    "policy_error",
                    "blocked",
                    extra={
                        "entity_types": list(result.blocked_types),
                        "entity_counts": totals,
                        "decision": Decision.BLOCKED.value,
                        "findings": finding_trace,
                    },
                )
            masked_messages.append({"role": message["role"], "content": result.text})

        decision = Decision.MASKED if masked_count > 0 else Decision.ALLOWED
        record = self._record(decision, totals, key_id, started)
        session_id = self._mask_sessions.create(key_id, vault)
        return {
            "session_id": session_id,
            "messages": masked_messages,
            "decision": decision.value,
            "entity_counts": totals,
            "findings": finding_trace,
            "expires_in_seconds": int(self._mask_sessions.ttl_seconds),
            "latency_ms": record.latency_ms,
        }

    def restore_text(
        self,
        session_id: object,
        text: object,
        key_id: str | None,
    ) -> dict[str, Any]:
        if (
            not isinstance(session_id, str)
            or not session_id.strip()
            or not isinstance(text, str)
        ):
            raise UiError(
                400,
                "session_id and text are required",
                "invalid_request_error",
                "invalid_restore_request",
            )
        restored, restore_warning = self._mask_sessions.restore_with_report(
            session_id, text, key_id
        )
        return {
            "session_id": session_id,
            "text": restored,
            "restore_warning": restore_warning,
        }

    def preflight(
        self,
        raw: object,
        key_id: str | None,
        started: float,
    ) -> dict[str, Any]:
        """Scan a draft chat message without model, session or audit.

        Runs the same detector and policy as ``/ui/chat``. Returns metadata
        only; no audit row is written and no mask session is created.
        """
        # Accept a plain string, a {text} object, or {messages: [...]}.
        if isinstance(raw, str):
            raw_messages: object = [{"role": "user", "content": raw}]
        elif isinstance(raw, dict):
            if "messages" in raw:
                raw_messages = raw.get("messages")
            elif "text" in raw:
                raw_messages = [{"role": "user", "content": raw.get("text")}]
            elif "message" in raw:
                raw_messages = [{"role": "user", "content": raw.get("message")}]
            else:
                raw_messages = raw.get("messages")
        else:
            raw_messages = raw

        try:
            messages = _normalize_mask_messages(raw_messages)
        except UiError:
            raise

        vault = Vault()
        totals: dict[str, int] = {}
        masked_count = 0
        masked_messages: list[dict[str, str]] = []
        finding_trace: list[dict[str, Any]] = []

        original_text = "\n".join(m["content"] for m in messages)

        for index, message in enumerate(messages):
            text = message["content"]
            try:
                findings = self._detector.detect(text)
            except Exception:
                raise UiError(
                    500, "detection failed", "server_error", "detector_error"
                ) from None
            try:
                effective = resolve_findings(text, findings, self._policy)
                message_findings: list[dict[str, Any]] = []
                for finding, action in effective:
                    action_value = (
                        action.value if hasattr(action, "value") else str(action)
                    )
                    message_findings.append(
                        {
                            "message_index": index,
                            "role": message["role"],
                            "entity_type": finding.entity_type,
                            "start": finding.start,
                            "end": finding.end,
                            "action": action_value,
                        }
                    )
                result = apply_policy(
                    text, findings, self._policy, vault, resolved=effective
                )
            except Exception:
                raise UiError(
                    500,
                    "policy processing failed",
                    "server_error",
                    "policy_error",
                ) from None

            finding_trace.extend(message_findings)
            for entity_type, count in result.counts.items():
                totals[entity_type] = totals.get(entity_type, 0) + count
            masked_count += result.masked_count
            if result.blocked:
                blocked_types = list(result.blocked_types)
                raise UiError(
                    422,
                    "request blocked by policy",
                    "policy_error",
                    "blocked",
                    extra={
                        "decision": Decision.BLOCKED.value,
                        "blocked": True,
                        "blocked_types": blocked_types,
                        "entity_types": blocked_types,
                        "findings": finding_trace,
                        "entity_counts": dict(totals),
                        "counts": dict(totals),
                        "masked_text": "",
                        "masked_preview": "",
                        "masked_preview_text": "",
                        "messages": [],
                        "restore_safe": False,
                        "restore_safe_metadata": {
                            "creates_session": False,
                            "placeholder_count": 0,
                            "restorable": False,
                        },
                    },
                )
            masked_messages.append(
                {"role": message["role"], "content": result.text}
            )

        decision = Decision.MASKED if masked_count > 0 else Decision.ALLOWED
        masked_text = "\n".join(m["content"] for m in masked_messages)
        blocked_types_list: list[str] = []
        placeholder_count = masked_count
        return {
            "decision": decision.value,
            "blocked": False,
            "blocked_types": blocked_types_list,
            "entity_types": sorted(totals.keys()),
            "findings": finding_trace,
            "entity_counts": dict(totals),
            "counts": dict(totals),
            "original_text": original_text,
            "original": original_text,
            "masked_text": masked_text,
            "masked_preview": masked_text,
            "masked_preview_text": masked_text,
            "messages": masked_messages,
            "restore_safe": False,
            "restore_safe_metadata": {
                "creates_session": False,
                "placeholder_count": placeholder_count,
                "restorable": False,
            },
            "latency_ms": max(0.0, (self._clock() - started) * 1000.0),
        }

    def scope(self) -> dict[str, Any]:
        """Return in-scope and out-of-scope entity lists."""
        masked: list[str] = []
        blocked: list[str] = []
        allowed: list[str] = []
        policy_map: dict[str, str] = {}
        for entity in ENTITY_TYPES:
            action = self._policy.action_for(entity)
            action_value = (
                action.value if hasattr(action, "value") else str(action)
            )
            policy_map[entity] = action_value
            if action == Action.MASK:
                masked.append(entity)
            elif action == Action.BLOCK:
                blocked.append(entity)
            else:
                allowed.append(entity)

        out_of_scope = [
            "credit/debit card numbers",
            "bank account numbers",
            "passport, voter ID and driving licence numbers",
            "PIN codes",
            "IP and device identifiers",
            "arbitrary passwords or passphrases that do not match a pattern",
            "single-word names without an explicit cue phrase, unlabelled "
            "addresses, dates of birth or gender in free prose",
            "non-Indian phone numbers",
            "adversarial obfuscation",
            "image content outside the document/OCR workflow",
        ]
        in_scope = {
            "masked": masked,
            "blocked": blocked,
            "allowed": allowed,
        }
        note = (
            "This is what the policy and detector cover. It is not a legal "
            "compliance guarantee."
        )
        return {
            "in_scope": in_scope,
            "out_of_scope": out_of_scope,
            "masked": masked,
            "blocked": blocked,
            "allowed": allowed,
            "in_scope_masked": masked,
            "in_scope_blocked": blocked,
            "in_scope_allowed": allowed,
            "policy": policy_map,
            "detector": {
                "neural": bool(getattr(self._config, "neural", False)),
                "entities": list(ENTITY_TYPES),
            },
            "note": note,
        }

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
            effective = resolve_findings(text, findings, self._policy)
            finding_trace: list[dict[str, Any]] = []
            for finding, action in effective:
                action_value = action.value if hasattr(action, "value") else str(action)
                finding_trace.append(
                    {
                        "entity_type": finding.entity_type,
                        "start": finding.start,
                        "end": finding.end,
                        "action": action_value,
                    }
                )
            result = apply_policy(
                text, findings, self._policy, Vault(), resolved=effective
            )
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
