"""FastAPI app for Tijori Lite: API, health, UI and document endpoints."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from tijori_lite.audit import AuditLog
from tijori_lite.auth import (
    KeyEntry,
    generate_key,
    hash_key,
    load_keys,
    parse_bearer,
    requires_keys,
    save_keys,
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
STATIC_DIR = Path(__file__).resolve().parent / "static"
UI_PAGE = STATIC_DIR / "index.html"
MANIFEST_PAGE = STATIC_DIR / "manifest.webmanifest"
SERVICE_WORKER = STATIC_DIR / "sw.js"
KEY_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_PROVIDER_KEY_CHARS = 4096

ONLINE_PROVIDERS: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (("sk-or-",), "openrouter", "https://openrouter.ai/api"),
    (("gsk_",), "groq", "https://api.groq.com/openai"),
    (("xai-",), "xai", "https://api.x.ai"),
    (
        ("sk-proj-", "sk-svcacct-", "sk-admin-", "sk-"),
        "openai",
        "https://api.openai.com",
    ),
)
ONLINE_PROVIDER_MODELS: dict[str, str] = {
    "openrouter": "openai/gpt-4o-mini",
    "groq": "llama-3.3-70b-versatile",
    "xai": "",
    "openai": "gpt-4o-mini",
}
UNSUPPORTED_PROVIDER_PREFIXES: tuple[str, ...] = ("sk-ant-",)


class _ProviderModelsError(Exception):
    """Provider model-list failure with a safe status and code."""

    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def detect_online_provider(api_key: object) -> dict[str, str] | None:
    """Detect provider settings from an online API key prefix.

    Returns None for empty keys, unsupported prefixes and unknown formats.
    """
    if not isinstance(api_key, str):
        return None
    key = api_key.strip()
    if not key:
        return None
    lowered = key.lower()
    if any(lowered.startswith(prefix) for prefix in UNSUPPORTED_PROVIDER_PREFIXES):
        return None
    for prefixes, preset, base_url in ONLINE_PROVIDERS:
        if any(key.startswith(prefix) for prefix in prefixes):
            return {
                "preset": preset,
                "base_url": base_url,
                "model": ONLINE_PROVIDER_MODELS[preset],
            }
    return None


def _is_unsupported_provider_key(api_key: object) -> bool:
    if not isinstance(api_key, str):
        return False
    lowered = api_key.strip().lower()
    return any(lowered.startswith(prefix) for prefix in UNSUPPORTED_PROVIDER_PREFIXES)


def _clean_base_url(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("base url must be a string")
    url = value.strip().rstrip("/")
    if not url or len(url) > 500:
        raise ValueError("base url is empty or too long")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("base url must be http(s)")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("base url must not contain credentials, query or fragment")
    return url


def _build_provider_client(
    provider: object, cfg: Config, http_client: httpx.AsyncClient | None = None
) -> UpstreamClient:
    if not isinstance(provider, dict):
        raise ValueError("provider must be an object")
    mode = provider.get("mode")
    if mode is not None and mode not in ("local", "online"):
        raise ValueError("provider mode must be local or online")
    raw_key = provider.get("api_key", "")
    if raw_key is None:
        raw_key = ""
    if not isinstance(raw_key, str) or len(raw_key) > MAX_PROVIDER_KEY_CHARS:
        raise ValueError("provider api key is invalid")
    raw_key = raw_key.strip()
    raw_base = provider.get("base_url")
    if mode == "online":
        if _is_unsupported_provider_key(raw_key):
            raise ValueError("provider api key type is not supported")
        detected = detect_online_provider(raw_key)
        if detected is not None:
            raw_base = detected["base_url"]
    base_url = _clean_base_url(raw_base)
    extra = {"keep_alive": "30m"} if mode == "local" else None
    return UpstreamClient(
        base_url,
        raw_key,
        timeout=cfg.upstream_timeout,
        client=http_client,
        extra_payload=extra,
    )


async def _fetch_provider_models(
    mode: str,
    base_url: str,
    api_key: str,
    http_client: httpx.AsyncClient | None = None,
) -> list[str]:
    base = base_url.rstrip("/")
    headers = {"Accept": "application/json"}
    if mode == "local":
        root = base[:-3] if base.endswith("/v1") else base
        url = root + "/api/tags"
    else:
        url = base + "/models" if base.endswith("/v1") else base + "/v1/models"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
    timeout = httpx.Timeout(8.0, connect=3.0)
    if http_client is not None:
        response = await http_client.get(url, headers=headers, timeout=timeout)
    else:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(url, headers=headers)
    if response.status_code in (401, 403):
        raise _ProviderModelsError(
            401,
            "API key was rejected by the provider",
            "provider_key_rejected",
        )
    if response.status_code != 200:
        raise _ProviderModelsError(
            502,
            "could not fetch models from the provider",
            "provider_unreachable",
        )
    data = response.json()
    names: list[str] = []
    if isinstance(data, dict):
        items = data.get("models") if mode == "local" else data.get("data")
        if isinstance(items, list):
            field = "name" if mode == "local" else "id"
            for item in items:
                if isinstance(item, dict) and isinstance(item.get(field), str):
                    names.append(item[field])
    return sorted(set(names))[:200]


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
        http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                cfg.upstream_timeout, connect=min(30.0, cfg.upstream_timeout)
            ),
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=50),
        )
        upstream = UpstreamClient(
            cfg.upstream_url,
            cfg.upstream_api_key,
            timeout=cfg.upstream_timeout,
            client=http_client,
        )
        app.state.http_client = http_client
        app.state.keys = entries
        app.state.auth_enabled = bool(entries)
        app.state.keys_lock = asyncio.Lock()
        app.state.pipeline = Pipeline(detector, policy, audit, upstream)
        app.state.ui = UiService(detector, policy, audit, cfg)
        try:
            yield
        finally:
            await http_client.aclose()
            audit.close()

    app = FastAPI(title="Tijori Lite", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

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
        return FileResponse(
            UI_PAGE,
            media_type="text/html",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def manifest() -> FileResponse:
        return FileResponse(
            MANIFEST_PAGE,
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/sw.js", include_in_schema=False)
    async def service_worker() -> FileResponse:
        return FileResponse(
            SERVICE_WORKER,
            media_type="text/javascript",
            headers={
                "Cache-Control": "no-cache",
                "Service-Worker-Allowed": "/",
            },
        )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ui/status")
    async def ui_status() -> dict[str, Any]:
        cfg: Config = app.state.config
        return {
            "auth_enabled": bool(app.state.auth_enabled),
            "key_count": len(app.state.keys),
            "ui_context_chars": cfg.ui_context_chars,
        }

    @app.get("/ui/keys")
    async def ui_list_keys(request: Request):
        started = time.perf_counter()
        cfg: Config = app.state.config
        key_id, auth_error = await _authenticate(request, started, record=False)
        if auth_error is not None:
            return auth_error
        return JSONResponse(
            status_code=200,
            content={
                "auth_enabled": bool(app.state.auth_enabled),
                "current_key_id": key_id,
                "keys": [{"id": entry.id} for entry in app.state.keys],
                "keys_file": cfg.keys_file,
            },
        )

    @app.post("/ui/keys")
    async def ui_create_key(request: Request):
        started = time.perf_counter()
        cfg: Config = app.state.config
        key_id, auth_error = await _authenticate(request, started, record=False)
        if auth_error is not None:
            return auth_error
        parsed, body_error = await _read_json(
            request, started, key_id, cfg.max_body_bytes, record=False
        )
        if body_error is not None:
            return body_error
        raw_id = parsed.get("id") if isinstance(parsed, dict) else None
        if not isinstance(raw_id, str) or not KEY_ID_PATTERN.match(raw_id.strip()):
            return error_response(
                400,
                "key id must be 1-64 letters, digits, dots, dashes or underscores",
                "invalid_request_error",
                "invalid_key_id",
            )
        new_id = raw_id.strip()
        if any(entry.id == new_id for entry in app.state.keys):
            return error_response(
                409,
                "a client key with this id already exists",
                "invalid_request_error",
                "key_exists",
            )
        raw_key = generate_key()
        entries = [*app.state.keys, KeyEntry(id=new_id, sha256=hash_key(raw_key))]
        try:
            save_keys(cfg.keys_file, entries)
        except OSError:
            logger.warning("could not write keys file")
            return error_response(
                500, "could not write keys file", "server_error", "keys_write_failed"
            )
        app.state.keys = entries
        app.state.auth_enabled = True
        logger.info("generated client key id=%s", new_id)
        return JSONResponse(
            status_code=201,
            content={
                "id": new_id,
                "key": raw_key,
                "keys": [{"id": entry.id} for entry in entries],
            },
        )

    @app.post("/ui/workspaces")
    async def ui_create_workspace(request: Request):
        started = time.perf_counter()
        cfg: Config = app.state.config
        pipeline: Pipeline = app.state.pipeline
        # On localhost any local user may start a workspace. A network bind
        # requires an already-authenticated client key.
        if requires_keys(cfg.host):
            _, auth_error = await _authenticate(request, started)
            if auth_error is not None:
                return auth_error

        async with app.state.keys_lock:
            existing = list(app.state.keys)
            workspace_id: str | None = None
            for _ in range(10):
                candidate = "workspace-" + secrets.token_hex(4)
                if all(entry.id != candidate for entry in existing):
                    workspace_id = candidate
                    break
            if workspace_id is None:
                return error_response(
                    500,
                    "could not allocate a workspace id",
                    "server_error",
                    "workspace_id_failed",
                )
            raw_key = generate_key()
            entries = [*existing, KeyEntry(id=workspace_id, sha256=hash_key(raw_key))]
            try:
                await run_in_threadpool(save_keys, cfg.keys_file, entries)
            except OSError:
                logger.warning("could not write keys file")
                return error_response(
                    500,
                    "could not write keys file",
                    "server_error",
                    "keys_write_failed",
                )
            app.state.keys = entries
            app.state.auth_enabled = True

        pipeline.record_rejection(Decision.ALLOWED, workspace_id, started)
        logger.info("created workspace key id=%s", workspace_id)
        return JSONResponse(
            status_code=201,
            content={
                "workspace_id": workspace_id,
                "id": workspace_id,
                "key": raw_key,
                "keys": [{"id": entry.id} for entry in entries],
            },
        )

    @app.delete("/ui/keys/{key_id}")
    async def ui_delete_key(key_id: str, request: Request):
        started = time.perf_counter()
        cfg: Config = app.state.config
        _, auth_error = await _authenticate(request, started, record=False)
        if auth_error is not None:
            return auth_error
        entries = list(app.state.keys)
        remaining = [entry for entry in entries if entry.id != key_id]
        if len(remaining) == len(entries):
            return error_response(
                404, "client key not found", "invalid_request_error", "key_not_found"
            )
        if not remaining and requires_keys(cfg.host):
            return error_response(
                409,
                "cannot remove the last client key on a non-localhost bind address",
                "invalid_request_error",
                "last_key_required",
            )
        try:
            save_keys(cfg.keys_file, remaining)
        except OSError:
            logger.warning("could not write keys file")
            return error_response(
                500, "could not write keys file", "server_error", "keys_write_failed"
            )
        app.state.keys = remaining
        app.state.auth_enabled = bool(remaining)
        if not remaining:
            logger.warning("no keys remain on localhost; auth is disabled")
        return JSONResponse(
            status_code=200,
            content={
                "deleted": key_id,
                "auth_enabled": bool(app.state.auth_enabled),
                "keys": [{"id": entry.id} for entry in remaining],
            },
        )

    @app.post("/ui/models")
    async def ui_provider_models(request: Request):
        started = time.perf_counter()
        cfg: Config = app.state.config
        key_id, auth_error = await _authenticate(request, started, record=False)
        if auth_error is not None:
            return auth_error
        parsed, body_error = await _read_json(
            request, started, key_id, cfg.max_body_bytes, record=False
        )
        if body_error is not None:
            return body_error
        if not isinstance(parsed, dict):
            return error_response(
                400,
                "request body must be a JSON object",
                "invalid_request_error",
                "invalid_provider",
            )
        mode = parsed.get("mode")
        if mode not in ("local", "online"):
            return error_response(
                400,
                "provider mode must be local or online",
                "invalid_request_error",
                "invalid_provider",
            )
        raw_key = parsed.get("api_key", "")
        if raw_key is None:
            raw_key = ""
        if not isinstance(raw_key, str) or len(raw_key) > MAX_PROVIDER_KEY_CHARS:
            return error_response(
                400,
                "provider API key is invalid",
                "invalid_request_error",
                "invalid_provider",
            )
        raw_key = raw_key.strip()
        raw_base = parsed.get("base_url")
        if mode == "online":
            if _is_unsupported_provider_key(raw_key):
                return error_response(
                    400,
                    "this provider API key type is not supported",
                    "invalid_request_error",
                    "unsupported_provider_key",
                )
            detected = detect_online_provider(raw_key)
            if detected is not None:
                raw_base = detected["base_url"]
        try:
            base_url = _clean_base_url(raw_base)
        except ValueError:
            return error_response(
                400,
                "provider base URL is invalid",
                "invalid_request_error",
                "invalid_provider",
            )
        try:
            models = await _fetch_provider_models(
                mode, base_url, raw_key, app.state.http_client
            )
        except _ProviderModelsError as exc:
            logger.warning("provider model list failed")
            return error_response(
                exc.status_code, exc.message, "upstream_error", exc.code
            )
        except Exception:
            logger.warning("provider model list failed")
            return error_response(
                502,
                "could not fetch models from the provider",
                "upstream_error",
                "provider_unreachable",
            )
        return JSONResponse(status_code=200, content={"models": models})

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
            result = await run_in_threadpool(
                app.state.ui.process_document,
                parsed.get("name"),
                parsed.get("data_base64"),
                key_id,
                started,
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

        stream_requested = isinstance(parsed, dict) and parsed.get("stream") is True
        document_context: Any = None
        provider_client: UpstreamClient | None = None
        request_payload: Any = parsed
        if isinstance(parsed, dict):
            document_context = parsed.get("document_context")
            if parsed.get("provider") is not None:
                try:
                    provider_client = _build_provider_client(
                        parsed.get("provider"), cfg, app.state.http_client
                    )
                except ValueError:
                    pipeline.record_rejection(Decision.REJECTED_INVALID, key_id, started)
                    return error_response(
                        400,
                        "provider settings are invalid",
                        "invalid_request_error",
                        "invalid_provider",
                    )
        context_text, context_info = app.state.ui.prepare_context(document_context)
        if isinstance(parsed, dict):
            request_payload = dict(parsed)
            request_payload.pop("stream", None)
            provider_cfg = request_payload.get("provider")
            if isinstance(provider_cfg, dict) and provider_cfg.get("mode") == "online":
                detected = detect_online_provider(provider_cfg.get("api_key"))
                if detected is not None:
                    raw_model = request_payload.get("model")
                    if not isinstance(raw_model, str) or not raw_model.strip():
                        if detected["model"]:
                            request_payload["model"] = detected["model"]
            if context_text:
                raw_messages = request_payload.get("messages")
                if isinstance(raw_messages, list):
                    request_payload["messages"] = [
                        {"role": "system", "content": context_text},
                        *raw_messages,
                    ]

        trace: dict[str, Any] = {}
        if stream_requested:
            early, events = await pipeline.open_stream(
                request_payload, key_id, trace=trace, upstream=provider_client
            )
            if early is not None:
                status, payload, _record = early
                body = dict(payload) if isinstance(payload, dict) else {
                    "error": {"message": "internal error"}
                }
                body["tijori_trace"] = trace
                body["word_count"] = 0
                body["context"] = context_info
                body["restore_warning"] = trace.get("restore_warning")
                return JSONResponse(status_code=status, content=body)
            assert events is not None

            async def _sse() -> AsyncIterator[str]:
                try:
                    async for event in events:
                        if event.get("type") in ("done", "error"):
                            event["context"] = context_info
                        yield "data: " + json.dumps(event, separators=(",", ":")) + "\n\n"
                except Exception:
                    logger.warning("streaming response failed")
                    fallback = {
                        "type": "error",
                        "status": 500,
                        "payload": {
                            "error": {
                                "message": "internal error",
                                "type": "server_error",
                                "code": "stream_failed",
                            }
                        },
                        "trace": trace,
                        "reply": "",
                        "word_count": 0,
                        "context": context_info,
                        "restore_warning": trace.get("restore_warning"),
                    }
                    yield "data: " + json.dumps(fallback) + "\n\n"
                yield "data: [DONE]\n\n"

            return StreamingResponse(
                _sse(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        status, payload, _record = await pipeline.process(
            request_payload, key_id, trace=trace, upstream=provider_client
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
        body["restore_warning"] = trace.get("restore_warning")
        return JSONResponse(status_code=status, content=body)

    @app.post("/ui/mask")
    async def ui_mask(request: Request):
        """Mask messages locally without calling or forwarding to a model."""
        started = time.perf_counter()
        cfg: Config = app.state.config
        key_id, auth_error = await _authenticate(request, started)
        if auth_error is not None:
            return auth_error
        parsed, body_error = await _read_json(
            request, started, key_id, cfg.max_body_bytes
        )
        if body_error is not None:
            return body_error
        if not isinstance(parsed, dict):
            app.state.pipeline.record_rejection(
                Decision.REJECTED_INVALID, key_id, started
            )
            return error_response(
                400,
                "request body must be a JSON object",
                "invalid_request_error",
                "invalid_mask_request",
            )
        try:
            result = await run_in_threadpool(
                app.state.ui.mask_messages,
                parsed.get("messages"),
                key_id,
                started,
            )
        except UiError as exc:
            return error_response(
                exc.status_code,
                exc.message,
                exc.error_type,
                exc.code,
                exc.extra or None,
            )
        return JSONResponse(status_code=200, content=result)

    @app.post("/ui/restore")
    async def ui_restore(request: Request):
        """Restore placeholders from a same-key mask session. Never audited."""
        started = time.perf_counter()
        cfg: Config = app.state.config
        key_id, auth_error = await _authenticate(request, started, record=False)
        if auth_error is not None:
            return auth_error
        parsed, body_error = await _read_json(
            request, started, key_id, cfg.max_body_bytes, record=False
        )
        if body_error is not None:
            return body_error
        if not isinstance(parsed, dict):
            return error_response(
                400,
                "request body must be a JSON object",
                "invalid_request_error",
                "invalid_restore_request",
            )
        try:
            result = await run_in_threadpool(
                app.state.ui.restore_text,
                parsed.get("session_id"),
                parsed.get("text"),
                key_id,
            )
        except UiError as exc:
            return error_response(
                exc.status_code,
                exc.message,
                exc.error_type,
                exc.code,
                exc.extra or None,
            )
        return JSONResponse(status_code=200, content=result)

    @app.get("/ui/scope")
    async def ui_scope(request: Request):
        # Scope is capability metadata; no auth required, no audit row.
        try:
            result = app.state.ui.scope()
        except Exception:
            logger.warning("scope request failed")
            return error_response(500, "internal error", "server_error", "internal_error")
        return JSONResponse(status_code=200, content=result)

    @app.post("/ui/preflight")
    async def ui_preflight(request: Request):
        started = time.perf_counter()
        cfg: Config = app.state.config
        key_id, auth_error = await _authenticate(request, started, record=False)
        if auth_error is not None:
            return auth_error
        parsed, body_error = await _read_json(
            request, started, key_id, cfg.max_body_bytes, record=False
        )
        if body_error is not None:
            return body_error
        try:
            result = await run_in_threadpool(
                app.state.ui.preflight,
                parsed,
                key_id,
                started,
            )
        except UiError as exc:
            return error_response(
                exc.status_code,
                exc.message,
                exc.error_type,
                exc.code,
                exc.extra or None,
            )
        return JSONResponse(status_code=200, content=result)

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
