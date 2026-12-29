"""Typed errors and OpenAI-style error responses for Tijori Lite."""

from __future__ import annotations

from typing import Any

from fastapi.responses import JSONResponse


class ConfigError(ValueError):
    """Raised when an environment setting is missing or invalid."""


class UpstreamError(Exception):
    """Raised when the upstream model provider cannot be reached or fails.

    ``status_code`` is optional metadata for safe diagnostics. Response bodies
    and request content are never stored on the exception.
    """

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class AuthError(Exception):
    """Base class for auth configuration errors."""


class KeyFileError(AuthError):
    """Raised when a keys file exists but cannot be read or parsed."""


def error_payload(
    message: str,
    error_type: str,
    code: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an OpenAI-style error body. Callers pass only static messages."""
    payload: dict[str, Any] = {
        "error": {"message": message, "type": error_type, "code": code}
    }
    if extra:
        payload.update(extra)
    return payload


def error_response(
    status_code: int,
    message: str,
    error_type: str,
    code: str,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    """Return a JSON error response with an OpenAI-style body."""
    return JSONResponse(
        status_code=status_code,
        content=error_payload(message, error_type, code, extra),
    )
