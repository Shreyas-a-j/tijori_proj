"""Async upstream client for the OpenAI-compatible completion endpoint."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from tijori_lite.errors import UpstreamError


def _first_content(data: object) -> str:
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0]
    if not isinstance(first, dict):
        return ""
    message = first.get("message")
    if isinstance(message, dict) and isinstance(message.get("content"), str):
        return message["content"]
    delta = first.get("delta")
    if isinstance(delta, dict) and isinstance(delta.get("content"), str):
        return delta["content"]
    return ""


class UpstreamClient:
    """Forward an already-masked request to ``TIJORI_UPSTREAM_URL``."""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        timeout: float = 180.0,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        client: httpx.AsyncClient | None = None,
        extra_payload: dict[str, Any] | None = None,
    ) -> None:
        base = base_url.rstrip("/")
        if base.endswith("/v1"):
            self._url = base + "/chat/completions"
        else:
            self._url = base + "/v1/chat/completions"
        self._api_key = api_key
        self._timeout = httpx.Timeout(timeout, connect=min(30.0, timeout))
        self._transport = transport
        self._client = client
        self._extra_payload = dict(extra_payload) if extra_payload else None

    def headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _payload(self, payload: dict, *, stream: bool = False) -> dict:
        outbound = dict(payload)
        if stream:
            outbound["stream"] = True
        if self._extra_payload:
            outbound.update(self._extra_payload)
        return outbound

    def _client_kwargs(self) -> dict:
        kwargs: dict = {"timeout": self._timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return kwargs

    async def complete(self, payload: dict) -> dict:
        """POST the payload and return the JSON object, or raise UpstreamError.

        Request and response bodies are never logged or included in errors.
        """
        outbound = self._payload(payload)
        headers = self.headers()
        try:
            if self._client is not None:
                response = await self._client.post(
                    self._url, json=outbound, headers=headers, timeout=self._timeout
                )
            else:
                async with httpx.AsyncClient(**self._client_kwargs()) as client:
                    response = await client.post(self._url, json=outbound, headers=headers)
        except httpx.HTTPError:
            raise UpstreamError("upstream request failed") from None
        if response.status_code != 200:
            raise UpstreamError("upstream returned an error")
        try:
            data = response.json()
        except ValueError:
            raise UpstreamError("upstream returned invalid JSON") from None
        if not isinstance(data, dict):
            raise UpstreamError("upstream returned an unexpected response")
        return data

    async def _stream_with(
        self, client: httpx.AsyncClient, payload: dict
    ) -> AsyncIterator[str]:
        headers = self.headers()
        async with client.stream(
            "POST", self._url, json=payload, headers=headers, timeout=self._timeout
        ) as response:
            if response.status_code != 200:
                raise UpstreamError("upstream returned an error")
            content_type = response.headers.get("content-type", "").lower()
            if "text/event-stream" not in content_type:
                raw = await response.aread()
                try:
                    data = json.loads(raw)
                except ValueError:
                    raise UpstreamError("upstream returned invalid JSON") from None
                piece = _first_content(data)
                if piece:
                    yield piece
                return
            async for line in response.aiter_lines():
                stripped = line.strip()
                if not stripped.startswith("data:"):
                    continue
                data_str = stripped[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    event = json.loads(data_str)
                except ValueError:
                    continue
                piece = _first_content(event)
                if piece:
                    yield piece

    async def complete_stream(self, payload: dict) -> AsyncIterator[str]:
        """Yield content deltas from a streaming chat completion.

        Providers that ignore ``stream=true`` and return plain JSON are handled
        as a single delta. Errors never include request or response bodies.
        """
        outbound = self._payload(payload, stream=True)

        async def _generate() -> AsyncIterator[str]:
            if self._client is not None:
                async for chunk in self._stream_with(self._client, outbound):
                    yield chunk
                return
            async with httpx.AsyncClient(**self._client_kwargs()) as client:
                async for chunk in self._stream_with(client, outbound):
                    yield chunk

        try:
            async for chunk in _generate():
                yield chunk
        except UpstreamError:
            raise
        except httpx.HTTPError:
            raise UpstreamError("upstream request failed") from None
