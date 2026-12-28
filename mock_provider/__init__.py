"""Tiny mock OpenAI-compatible provider for tests and local demos."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

_received: list[str] = []
_lock = threading.Lock()


def _last_user_text(messages: Any) -> str:
    if not isinstance(messages, list):
        return ""
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            return "\n".join(str(part) for part in parts)
    return ""


def create_app() -> FastAPI:
    app = FastAPI(title="Tijori Lite mock provider")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/_received")
    async def get_received() -> dict[str, list[str]]:
        with _lock:
            return {"bodies": list(_received)}

    @app.delete("/_received")
    async def clear_received() -> dict[str, list[str]]:
        with _lock:
            _received.clear()
        return {"bodies": []}

    @app.get("/v1/models")
    async def list_models() -> dict[str, Any]:
        return {
            "object": "list",
            "data": [{"id": "mock-model", "object": "model"}, {"id": "mock-model-2"}],
        }

    @app.get("/api/tags")
    async def ollama_tags() -> dict[str, Any]:
        return {
            "models": [
                {"name": "mock-model", "model": "mock-model"},
                {"name": "qwen2.5:3b", "model": "qwen2.5:3b"},
            ]
        }

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request) -> Any:
        raw = await request.body()
        text = raw.decode("utf-8", "replace")
        with _lock:
            _received.append(text)
        try:
            body = json.loads(text) if text else {}
        except json.JSONDecodeError:
            return JSONResponse(
                status_code=400,
                content={
                    "error": {
                        "message": "invalid JSON body",
                        "type": "invalid_request_error",
                        "code": "invalid_json",
                    }
                },
            )
        if not isinstance(body, dict):
            body = {}
        model = body.get("model")
        if not isinstance(model, str):
            model = "mock-model"
        echo = "[mock] " + _last_user_text(body.get("messages"))
        if body.get("stream") is True:

            async def _chunks() -> AsyncIterator[str]:
                for index in range(0, len(echo), 4):
                    event = {
                        "id": "chatcmpl-mock",
                        "object": "chat.completion.chunk",
                        "created": int(time.time()),
                        "model": model,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": echo[index : index + 4]},
                                "finish_reason": None,
                            }
                        ],
                    }
                    yield f"data: {json.dumps(event)}\n\n"
                final = {
                    "id": "chatcmpl-mock",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                }
                yield f"data: {json.dumps(final)}\n\n"
                yield "data: [DONE]\n\n"

            return StreamingResponse(_chunks(), media_type="text/event-stream")

        response = {
            "id": "chatcmpl-mock",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": echo},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }
        return JSONResponse(status_code=200, content=response)

    return app


app = create_app()
