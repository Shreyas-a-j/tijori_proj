"""Request pipeline: validate, detect, mask/block, forward, restore, audit."""

from __future__ import annotations

import logging
import math
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from tijori_lite.audit import AuditLog
from tijori_lite.config import Config, load_config
from tijori_lite.contracts import (
    AuditRecord,
    Decision,
    Detector,
    PolicyLike,
)
from tijori_lite.errors import error_payload
from tijori_lite.masking import Vault, apply_policy, resolve_findings
from tijori_lite.masking.vault import StreamRestorer, merge_restore_warnings
from tijori_lite.upstream import UpstreamClient

logger = logging.getLogger("tijori_lite.pipeline")

_ALLOWED_ROLES = frozenset({"system", "user", "assistant"})
_FORWARD_KEYS = ("model", "temperature", "max_tokens", "n")


class RequestError(ValueError):
    """Invalid request schema. Messages are static and never echo input."""


def _extract_content(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if not isinstance(part, dict):
                raise RequestError("message content parts must be objects")
            if part.get("type") != "text":
                raise RequestError("only text content parts are supported")
            text = part.get("text")
            if not isinstance(text, str):
                raise RequestError("text content parts must hold a text string")
            parts.append(text)
        return "\n".join(parts)
    raise RequestError("message content must be a string or a list of text parts")


def normalize_chat_request(body: object) -> dict[str, Any]:
    """Validate the supported request subset and keep only allow-listed fields.

    Unsupported or unscanned fields (``name``, ``user``, ``metadata``, tools,
    and so on) are dropped so they can never reach the upstream provider.
    """
    if not isinstance(body, dict):
        raise RequestError("request body must be a JSON object")

    if body.get("stream"):
        raise RequestError("stream=true is not supported; this proxy is non-streaming")

    for unsupported in ("tools", "functions", "tool_choice"):
        value = body.get(unsupported)
        if value not in (None, [], {}, False):
            raise RequestError(f"{unsupported} are not supported; text only")

    model = body.get("model")
    if not isinstance(model, str) or not model.strip():
        raise RequestError("model must be a non-empty string")

    n = body.get("n")
    if n is not None:
        if isinstance(n, bool) or not isinstance(n, int) or n != 1:
            raise RequestError("only n=1 is supported")

    raw_messages = body.get("messages")
    if not isinstance(raw_messages, list) or not raw_messages:
        raise RequestError("messages must be a non-empty list")

    messages: list[dict[str, str]] = []
    for item in raw_messages:
        if not isinstance(item, dict):
            raise RequestError("each message must be an object")
        role = item.get("role")
        if role not in _ALLOWED_ROLES:
            raise RequestError("message role is not supported")
        if "content" not in item:
            raise RequestError("message content is required")
        text = _extract_content(item.get("content"))
        messages.append({"role": role, "content": text})

    normalized: dict[str, Any] = {"model": model, "messages": messages}

    if "temperature" in body and body["temperature"] is not None:
        temperature = body["temperature"]
        if (
            isinstance(temperature, bool)
            or not isinstance(temperature, (int, float))
            or not math.isfinite(float(temperature))
        ):
            raise RequestError("temperature must be a number")
        normalized["temperature"] = float(temperature)

    if "max_tokens" in body and body["max_tokens"] is not None:
        max_tokens = body["max_tokens"]
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens <= 0:
            raise RequestError("max_tokens must be a positive integer")
        normalized["max_tokens"] = max_tokens

    if n is not None:
        normalized["n"] = 1

    return normalized


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _upstream_failure_message(exc: Exception) -> str:
    """Safe, static guidance based only on the provider HTTP status code."""
    status = getattr(exc, "status_code", None)
    if not isinstance(status, int):
        return "upstream request failed"
    if status in (401, 403):
        detail = f"provider rejected the API key, HTTP {status}"
    elif status == 404:
        detail = "provider returned HTTP 404; check the selected model and base URL"
    elif status == 429:
        detail = "provider rate limit or quota exceeded, HTTP 429"
    else:
        detail = f"provider returned HTTP {status}"
    return "upstream request failed (" + detail + ")"


def _init_trace(trace: dict[str, Any] | None) -> None:
    if trace is not None:
        trace.clear()
        trace.update(
            {
                "messages": [],
                "outbound": None,
                "upstream_reply_raw": None,
                "restored_reply": None,
                "restore_warning": None,
                "decision": None,
                "blocked_types": [],
            }
        )


def _finish_trace(trace: dict[str, Any] | None, record: AuditRecord) -> None:
    if trace is not None:
        trace["decision"] = record.decision.value
        trace["latency_ms"] = record.latency_ms


@dataclass
class _Prepared:
    outbound: dict[str, Any]
    vault: Vault
    totals: Counter[str]
    masked_count: int
    key_id: str | None
    started: float


class Pipeline:
    """One instance per app; detector, policy and audit live for the process."""

    def __init__(
        self,
        detector: Detector,
        policy: PolicyLike,
        audit: AuditLog,
        upstream: UpstreamClient,
        *,
        vault_factory: Callable[[], Vault] = Vault,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._detector = detector
        self._policy = policy
        self._audit = audit
        self._upstream = upstream
        self._vault_factory = vault_factory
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

    def record_rejection(
        self,
        decision: Decision,
        key_id: str | None,
        started: float,
        counts: dict[str, int] | None = None,
    ) -> AuditRecord:
        """Write one audit row for an early rejection (auth/size/invalid)."""
        return self._record(decision, counts or {}, key_id, started)

    def _prepare(
        self,
        request_json: object,
        key_id: str | None,
        trace: dict[str, Any] | None,
        started: float,
    ) -> tuple[_Prepared | None, tuple[int, dict[str, Any], AuditRecord] | None]:
        try:
            normalized = normalize_chat_request(request_json)
        except RequestError as exc:
            record = self._record(Decision.REJECTED_INVALID, {}, key_id, started)
            _finish_trace(trace, record)
            return None, (
                400,
                error_payload(str(exc), "invalid_request_error", "invalid_request"),
                record,
            )

        vault = self._vault_factory()
        totals: Counter[str] = Counter()
        masked_count = 0
        masked_messages: list[dict[str, str]] = []

        for message in normalized["messages"]:
            text = message["content"]
            try:
                findings = self._detector.detect(text)
            except Exception:
                record = self._record(
                    Decision.REJECTED_DETECTOR_ERROR, dict(totals), key_id, started
                )
                _finish_trace(trace, record)
                return None, (
                    500,
                    error_payload("detection failed", "server_error", "detector_error"),
                    record,
                )
            try:
                effective = resolve_findings(text, findings, self._policy)
                finding_trace = []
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
                    text, findings, self._policy, vault, resolved=effective
                )
            except Exception:
                record = self._record(
                    Decision.REJECTED_DETECTOR_ERROR, dict(totals), key_id, started
                )
                _finish_trace(trace, record)
                return None, (
                    500,
                    error_payload(
                        "policy processing failed", "server_error", "policy_error"
                    ),
                    record,
                )

            if trace is not None:
                trace["messages"].append(
                    {
                        "role": message["role"],
                        "masked": "" if result.blocked else result.text,
                        "findings": finding_trace,
                        "entity_counts": dict(result.counts),
                    }
                )
            totals.update(result.counts)
            masked_count += result.masked_count
            if result.blocked:
                if trace is not None:
                    trace["blocked_types"] = list(result.blocked_types)
                record = self._record(Decision.BLOCKED, dict(totals), key_id, started)
                _finish_trace(trace, record)
                return None, (
                    422,
                    error_payload(
                        "request blocked by policy",
                        "policy_error",
                        "blocked",
                        {"entity_types": list(result.blocked_types)},
                    ),
                    record,
                )
            masked_messages.append({"role": message["role"], "content": result.text})

        outbound: dict[str, Any] = {
            key: normalized[key] for key in _FORWARD_KEYS if key in normalized
        }
        outbound["messages"] = masked_messages
        if trace is not None:
            trace["outbound"] = outbound
        return _Prepared(
            outbound=outbound,
            vault=vault,
            totals=totals,
            masked_count=masked_count,
            key_id=key_id,
            started=started,
        ), None

    async def process(
        self,
        request_json: object,
        key_id: str | None,
        *,
        trace: dict[str, Any] | None = None,
        upstream: UpstreamClient | None = None,
    ) -> tuple[int, dict[str, Any], AuditRecord]:
        started = self._clock()
        _init_trace(trace)
        prepared, early = self._prepare(request_json, key_id, trace, started)
        if early is not None:
            return early
        assert prepared is not None

        try:
            client = upstream if upstream is not None else self._upstream
            upstream_response = await client.complete(prepared.outbound)
        except Exception as exc:
            record = self._record(
                Decision.UPSTREAM_ERROR, dict(prepared.totals), key_id, started
            )
            _finish_trace(trace, record)
            return (
                502,
                error_payload(
                    _upstream_failure_message(exc),
                    "upstream_error",
                    "upstream_unavailable",
                ),
                record,
            )

        raw_reply: str | None = None
        restored_reply: str | None = None
        restore_warnings: list[dict[str, Any] | None] = []
        choices = upstream_response.get("choices")
        if isinstance(choices, list):
            for choice in choices:
                if not isinstance(choice, dict):
                    continue
                message = choice.get("message")
                if isinstance(message, dict) and isinstance(message.get("content"), str):
                    raw_content = message["content"]
                    restored_content, warning = prepared.vault.restore_with_report(
                        raw_content
                    )
                    restore_warnings.append(warning)
                    if raw_reply is None:
                        raw_reply = raw_content
                    message["content"] = restored_content
                    if restored_reply is None:
                        restored_reply = restored_content
        restore_warning = merge_restore_warnings(restore_warnings)
        if trace is not None:
            trace["upstream_reply_raw"] = raw_reply
            trace["restored_reply"] = restored_reply
            trace["restore_warning"] = restore_warning

        decision = Decision.MASKED if prepared.masked_count > 0 else Decision.ALLOWED
        record = self._record(decision, dict(prepared.totals), key_id, started)
        _finish_trace(trace, record)
        return 200, upstream_response, record

    async def open_stream(
        self,
        request_json: object,
        key_id: str | None,
        *,
        trace: dict[str, Any] | None = None,
        upstream: UpstreamClient | None = None,
    ) -> tuple[
        tuple[int, dict[str, Any], AuditRecord] | None,
        AsyncIterator[dict[str, Any]] | None,
    ]:
        """Validate, detect and mask, then return an async stream of events.

        Early rejections return the same ``(status, payload, record)`` tuple as
        :meth:`process`. On success the iterator yields ``delta``, ``done`` or
        ``error`` event dicts.
        """
        started = self._clock()
        _init_trace(trace)
        prepared, early = self._prepare(request_json, key_id, trace, started)
        if early is not None:
            return early, None
        assert prepared is not None

        async def _events() -> AsyncIterator[dict[str, Any]]:
            client = upstream if upstream is not None else self._upstream
            restorer = StreamRestorer(prepared.vault)
            raw_parts: list[str] = []
            restored_parts: list[str] = []
            try:
                async for delta in client.complete_stream(prepared.outbound):
                    raw_parts.append(delta)
                    ready = restorer.feed(delta)
                    if ready:
                        restored_parts.append(ready)
                        yield {"type": "delta", "content": ready}
                tail = restorer.flush()
                if tail:
                    restored_parts.append(tail)
                    yield {"type": "delta", "content": tail}
            except Exception as exc:
                restored_so_far = "".join(restored_parts)
                restore_warning = prepared.vault.unrestored_warning(
                    "".join(raw_parts)
                )
                if trace is not None:
                    trace["restore_warning"] = restore_warning
                record = self._record(
                    Decision.UPSTREAM_ERROR, dict(prepared.totals), key_id, started
                )
                _finish_trace(trace, record)
                yield {
                    "type": "error",
                    "status": 502,
                    "payload": error_payload(
                        _upstream_failure_message(exc),
                        "upstream_error",
                        "upstream_unavailable",
                    ),
                    "trace": trace,
                    "reply": restored_so_far,
                    "word_count": len(restored_so_far.split()),
                    "restore_warning": restore_warning,
                }
                return

            raw_reply = "".join(raw_parts)
            restored_reply = "".join(restored_parts)
            restore_warning = prepared.vault.unrestored_warning(raw_reply)
            if trace is not None:
                trace["upstream_reply_raw"] = raw_reply
                trace["restored_reply"] = restored_reply
                trace["restore_warning"] = restore_warning
            decision = (
                Decision.MASKED if prepared.masked_count > 0 else Decision.ALLOWED
            )
            record = self._record(decision, dict(prepared.totals), key_id, started)
            _finish_trace(trace, record)
            yield {
                "type": "done",
                "status": 200,
                "reply": restored_reply,
                "trace": trace,
                "word_count": len(restored_reply.split()),
                "decision": decision.value,
                "restore_warning": restore_warning,
            }

        return None, _events()


_default_pipeline: Pipeline | None = None


def build_pipeline(config: Config | None = None) -> Pipeline:
    """Build the real detector, policy, audit log and upstream client."""
    from tijori_lite.detection import build_detector
    from tijori_lite.policy import load_policy

    cfg = config or load_config()
    detector = build_detector(neural=cfg.neural)
    policy = load_policy(cfg.policy_path)
    audit = AuditLog(cfg.audit_db)
    upstream = UpstreamClient(
        cfg.upstream_url,
        cfg.upstream_api_key,
        timeout=cfg.upstream_timeout,
    )
    return Pipeline(detector, policy, audit, upstream)


def get_default_pipeline() -> Pipeline:
    global _default_pipeline
    if _default_pipeline is None:
        _default_pipeline = build_pipeline()
    return _default_pipeline


async def process(
    request_json: object, key_id: str | None
) -> tuple[int, dict[str, Any], AuditRecord]:
    """Module-level convenience wrapper using the default wiring."""
    return await get_default_pipeline().process(request_json, key_id)
