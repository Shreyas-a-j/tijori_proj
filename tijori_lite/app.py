"""FastAPI app for Tijori Lite: API, health, UI and document endpoints."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from tijori_lite.audit import AuditLog
from tijori_lite.auth import (
    KeyEntry,
    load_keys,
    parse_bearer,
    requires_keys,
    verify_key,
)
from tijori_lite.config import Config, load_config
from tijori_lite.contracts import Decision
from tijori_lite.detection import build_detector
from tijori_lite.errors import error_response
from tijori_lite.pipeline import Pipeline
from tijori_lite.policy import load_policy
from tijori_lite.ui_service import UiError, UiService, export_document
from tijori_lite.upstream import UpstreamClient

logger = logging.getLogger("tijori_lite.app")
UI_PAGE = Path(__file__).resolve().parent / "static" / "index.html"


def create_app(config: Config | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        cfg = config or load_config()
        app.state.config = cfg

        try:
            entries: list[KeyEntry] = load_keys(cfg.keys_file)
        except Exception:
            raise RuntimeError("keys file is invalid; refusing to start") from None
        if requires_keys(cfg.host) and not entries:
            raise RuntimeError(
                "refusing to start on a non-localhost address without a keys file"
            )
        if not entries:
            logger.warning("no keys file configured on localhost; auth is disabled")

        # Invalid policy or unavailable neural detector stops startup here.
        policy = load_policy(cfg.policy_path)
        detector = build_detector(neural=cfg.neural)
        audit = AuditLog(cfg.audit_db)
        upstream = UpstreamClient(
            cfg.upstream_url,
            cfg.upstream_api_key,
            timeout=cfg.upstream_timeout,
        )
        app.state.keys = entries
        app.state.auth_enabled = bool(entries)
        app.state.pipeline = Pipeline(detector, policy, audit, upstream)
        app.state.ui = UiService(detector, policy, audit, cfg)
        try:
            yield
        finally:
            audit.close()

    app = FastAPI(title="Tijori Lite", lifespan=lifespan)

    async def _authenticate(
        request: Request, started: float, *, record: bool = True
    ) -> tuple[str | None, JSONResponse | None]:
        if not app.state.auth_enabled:
            return None, None
        token = parse_bearer(request.headers.get("authorization"))
        key_id = verify_key(token, app.state.keys) if token is not None else None
        if key_id is None:
            if record:
                app.state.pipeline.record_rejection(
                    Decision.REJECTED_AUTH, None, started
                )
            return None, error_response(
                401,
                "invalid or missing API key",
                "authentication_error",
                "invalid_api_key",
            )
        return key_id, None

    async def _read_json(
        request: Request,
        started: float,
        key_id: str | None,
        max_bytes: int,
        *,
        record: bool = True,
    ) -> tuple[Any, JSONResponse | None]:
        def _reject(decision: Decision) -> None:
            if record:
                app.state.pipeline.record_rejection(decision, key_id, started)

        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                declared = int(content_length)
            except ValueError:
                declared = -1
            if declared > max_bytes:
                _reject(Decision.REJECTED_OVERSIZE)
                return None, error_response(
                    413,
                    "request body is too large",
                    "invalid_request_error",
                    "payload_too_large",
                )

        body_bytes = bytearray()
        async for chunk in request.stream():
            body_bytes.extend(chunk)
            if len(body_bytes) > max_bytes:
                _reject(Decision.REJECTED_OVERSIZE)
                return None, error_response(
                    413,
                    "request body is too large",
                    "invalid_request_error",
                    "payload_too_large",
                )

        try:
            parsed = json.loads(bytes(body_bytes).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            _reject(Decision.REJECTED_INVALID)
            return None, error_response(
                400,
                "request body must be valid JSON",
                "invalid_request_error",
                "invalid_json",
            )
        return parsed, None

    @app.get("/", include_in_schema=False)
    async def ui() -> FileResponse:
        return FileResponse(UI_PAGE, media_type="text/html")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        started = time.perf_counter()
        cfg: Config = app.state.config
        pipeline: Pipeline = app.state.pipeline

        key_id, auth_error = await _authenticate(request, started)
        if auth_error is not None:
            return auth_error
        parsed, body_error = await _read_json(
            request, started, key_id, cfg.max_body_bytes
        )
        if body_error is not None:
            return body_error

        status, payload, _record = await pipeline.process(parsed, key_id)
        return JSONResponse(status_code=status, content=payload)

    @app.post("/ui/documents/process")
    async def ui_process_document(request: Request):
        started = time.perf_counter()
        cfg: Config = app.state.config
        key_id, auth_error = await _authenticate(request, started)
        if auth_error is not None:
            return auth_error

        body_limit = max(cfg.max_body_bytes, (cfg.max_upload_bytes * 4 // 3) + 262_144)
        parsed, body_error = await _read_json(request, started, key_id, body_limit)
        if body_error is not None:
            return body_error
        if not isinstance(parsed, dict):
            return error_response(
                400,
                "request body must be a JSON object",
                "invalid_request_error",
                "invalid_document",
            )
        try:
            result = app.state.ui.process_document(
                parsed.get("name"), parsed.get("data_base64"), key_id, started
            )
        except UiError as exc:
            return error_response(exc.status_code, exc.message, exc.error_type, exc.code)
        return JSONResponse(status_code=200, content=result)

    @app.post("/ui/chat")
    async def ui_chat(request: Request):
        started = time.perf_counter()
        cfg: Config = app.state.config
        pipeline: Pipeline = app.state.pipeline
        key_id, auth_error = await _authenticate(request, started)
        if auth_error is not None:
            return auth_error
        parsed, body_error = await _read_json(
            request, started, key_id, cfg.max_body_bytes
        )
        if body_error is not None:
            return body_error

        document_context: Any = None
        if isinstance(parsed, dict):
            document_context = parsed.get("document_context")
        context_text, context_info = app.state.ui.prepare_context(document_context)
        request_payload: Any = parsed
        if context_text and isinstance(parsed, dict):
            raw_messages = parsed.get("messages")
            if isinstance(raw_messages, list):
                request_payload = dict(parsed)
                request_payload["messages"] = [
                    {"role": "system", "content": context_text},
                    *raw_messages,
                ]

        trace: dict[str, Any] = {}
        status, payload, _record = await pipeline.process(
            request_payload, key_id, trace=trace
        )
        reply = ""
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if isinstance(choices, list) and choices:
            first = choices[0]
            if isinstance(first, dict):
                message = first.get("message")
                if isinstance(message, dict) and isinstance(message.get("content"), str):
                    reply = message["content"]
        body = dict(payload) if isinstance(payload, dict) else {"error": {"message": "internal error"}}
        body["tijori_trace"] = trace
        body["word_count"] = len(reply.split())
        body["context"] = context_info
        return JSONResponse(status_code=status, content=body)

    @app.post("/ui/export")
    async def ui_export(request: Request):
        started = time.perf_counter()
        cfg: Config = app.state.config
        key_id, auth_error = await _authenticate(request, started, record=False)
        if auth_error is not None:
            return auth_error
        limit = max(cfg.max_body_bytes, cfg.max_upload_bytes)
        parsed, body_error = await _read_json(
            request, started, key_id, limit, record=False
        )
        if body_error is not None:
            return body_error
        try:
            content, media_type, filename = export_document(parsed)
        except UiError as exc:
            return error_response(exc.status_code, exc.message, exc.error_type, exc.code)
        return Response(
            content=content,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.exception_handler(Exception)
    async def unhandled_error(_request: Request, exc: Exception):
        # Class name only: exception text may hold request content.
        logger.error("unhandled request error: %s", type(exc).__name__)
        return error_response(
            500, "internal error", "server_error", "internal_error"
        )

    return app


app = create_app()


def main() -> int:  # pragma: no cover
    import uvicorn

    cfg = load_config()
    uvicorn.run("tijori_lite.app:app", host=cfg.host, port=cfg.port, log_level="info")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
