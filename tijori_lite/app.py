"""FastAPI app for Tijori Lite: POST /v1/chat/completions and GET /healthz."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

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
        try:
            yield
        finally:
            audit.close()

    app = FastAPI(title="Tijori Lite", lifespan=lifespan)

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
        key_id: str | None = None

        if app.state.auth_enabled:
            token = parse_bearer(request.headers.get("authorization"))
            if token is not None:
                key_id = verify_key(token, app.state.keys)
            if key_id is None:
                pipeline.record_rejection(Decision.REJECTED_AUTH, None, started)
                return error_response(
                    401,
                    "invalid or missing API key",
                    "authentication_error",
                    "invalid_api_key",
                )

        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                declared = int(content_length)
            except ValueError:
                declared = -1
            if declared > cfg.max_body_bytes:
                pipeline.record_rejection(Decision.REJECTED_OVERSIZE, key_id, started)
                return error_response(
                    413,
                    "request body is too large",
                    "invalid_request_error",
                    "payload_too_large",
                )

        body_bytes = bytearray()
        async for chunk in request.stream():
            body_bytes.extend(chunk)
            if len(body_bytes) > cfg.max_body_bytes:
                pipeline.record_rejection(Decision.REJECTED_OVERSIZE, key_id, started)
                return error_response(
                    413,
                    "request body is too large",
                    "invalid_request_error",
                    "payload_too_large",
                )

        try:
            parsed = json.loads(bytes(body_bytes).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            pipeline.record_rejection(Decision.REJECTED_INVALID, key_id, started)
            return error_response(
                400,
                "request body must be valid JSON",
                "invalid_request_error",
                "invalid_json",
            )

        status, payload, _record = await pipeline.process(parsed, key_id)
        return JSONResponse(status_code=status, content=payload)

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
