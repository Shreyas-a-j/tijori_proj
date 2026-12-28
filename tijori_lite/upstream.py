"""Async upstream client for the OpenAI-compatible completion endpoint."""

from __future__ import annotations

import httpx

from tijori_lite.errors import UpstreamError


class UpstreamClient:
    """Forward an already-masked request to ``TIJORI_UPSTREAM_URL``."""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        timeout: float = 180.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        base = base_url.rstrip("/")
        if base.endswith("/v1"):
            self._url = base + "/chat/completions"
        else:
            self._url = base + "/v1/chat/completions"
        self._api_key = api_key
        self._timeout = httpx.Timeout(timeout, connect=min(30.0, timeout))
        self._transport = transport

    def headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    async def complete(self, payload: dict) -> dict:
        """POST the payload and return the JSON object, or raise UpstreamError.

        Request and response bodies are never logged or included in errors.
        """
        client_kwargs: dict = {"timeout": self._timeout}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                response = await client.post(
                    self._url, json=payload, headers=self.headers()
                )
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
