"""Shared fixtures: local mock provider server and config helpers."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator

import httpx
import pytest
import uvicorn

from tijori_lite.auth import hash_key


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="session")
def mock_provider_url() -> Iterator[str]:
    port = _free_port()
    config = uvicorn.Config(
        "mock_provider:app",
        host="127.0.0.1",
        port=port,
        log_level="error",
        access_log=False,
    )
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            if httpx.get(url + "/healthz", timeout=1.0).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.05)
    else:  # pragma: no cover - fixture failure
        raise RuntimeError("mock provider did not start")
    yield url
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture()
def clean_mock(mock_provider_url: str) -> str:
    httpx.delete(mock_provider_url + "/_received", timeout=5.0)
    return mock_provider_url


def mock_received(mock_provider_url: str) -> list[str]:
    response = httpx.get(mock_provider_url + "/_received", timeout=5.0)
    response.raise_for_status()
    return list(response.json()["bodies"])


def write_keys_file(path, key_id: str, raw_key: str) -> None:
    path.write_text(
        f"- id: {key_id}\n  sha256: {hash_key(raw_key)}\n",
        encoding="utf-8",
    )
