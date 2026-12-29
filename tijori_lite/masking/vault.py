"""In-memory per-request placeholder vault.

The vault issues request-scoped placeholders and restores only tokens it issued.
It intentionally never exposes its mapping via repr/str/pickling.
"""
from __future__ import annotations

import re
import secrets
from collections.abc import Iterable
from typing import Any

_PLACEHOLDER_RE = re.compile(r"<TJ_[A-Z_]+_\d+_[0-9a-f]{6}>")
_PLACEHOLDER_CANDIDATE_RE = re.compile(r"<TJ_[A-Za-z0-9_]*>?")
_MAX_PLACEHOLDER_CHARS = 96


def _placeholder_entity_type(token: str) -> str:
    body = token.removeprefix("<TJ_").rstrip(">")
    entity = re.sub(r"_\d+(?:_[0-9A-Za-z]*)?$", "", body)
    if entity and re.fullmatch(r"[A-Z][A-Z_]{0,31}", entity):
        return entity
    return "UNKNOWN"


def _build_restore_warning(types: dict[str, int]) -> dict[str, Any] | None:
    counts = {
        name: count
        for name, count in sorted(types.items())
        if isinstance(count, int) and not isinstance(count, bool) and count > 0
    }
    total = sum(counts.values())
    if total <= 0:
        return None
    detail = ", ".join(f"{name} × {count}" for name, count in counts.items())
    noun = "placeholder" if total == 1 else "placeholders"
    return {
        "unrestored_count": total,
        "entity_types": counts,
        "message": (
            f"{total} masked {noun} could not be restored and "
            f"were left unchanged ({detail})."
        ),
    }


def merge_restore_warnings(
    warnings: Iterable[dict[str, Any] | None],
) -> dict[str, Any] | None:
    totals: dict[str, int] = {}
    for warning in warnings:
        if not isinstance(warning, dict):
            continue
        types = warning.get("entity_types")
        if not isinstance(types, dict):
            continue
        for name, count in types.items():
            if (
                isinstance(name, str)
                and isinstance(count, int)
                and not isinstance(count, bool)
                and count > 0
            ):
                totals[name] = totals.get(name, 0) + count
    return _build_restore_warning(totals)


def _is_partial_placeholder(tail: str) -> bool:
    """Return True when ``tail`` could still become a placeholder token."""
    if not tail or len(tail) > _MAX_PLACEHOLDER_CHARS or ">" in tail:
        return False
    if "<TJ_".startswith(tail):
        return True
    if not tail.startswith("<TJ_"):
        return False
    return all(ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_" for ch in tail[1:])


class Vault:
    """Per-request vault for reversible masking placeholders."""

    __slots__ = ("_counters", "_issued_keys", "_nonce", "_placeholder_to_original")

    def __init__(self) -> None:
        self._nonce: str = secrets.token_hex(3)  # 6 hex chars
        self._placeholder_to_original: dict[str, str] = {}
        self._issued_keys: dict[tuple[str, str], str] = {}
        self._counters: dict[str, int] = {}

    @property
    def nonce(self) -> str:
        """The per-vault nonce (safe metadata)."""
        return self._nonce

    @property
    def issued(self) -> int:
        """Number of distinct placeholders issued by this vault."""
        return len(self._placeholder_to_original)

    def _issue(self, entity_type: str, original: str) -> str:
        """Return a placeholder for (entity_type, original), reusing if seen.

        The same (entity_type, original) pair within one vault gets the same
        placeholder. Different entity types or values get distinct placeholders.
        """
        key = (entity_type, original)
        existing = self._issued_keys.get(key)
        if existing is not None:
            return existing

        n = self._counters.get(entity_type, 0) + 1
        self._counters[entity_type] = n
        placeholder = f"<TJ_{entity_type}_{n}_{self._nonce}>"
        # Store mapping only in memory.
        self._issued_keys[key] = placeholder
        self._placeholder_to_original[placeholder] = original
        return placeholder

    def restore(self, text: str) -> str:
        """Restore only exact placeholder tokens issued by this vault.

        - Finds candidate tokens matching the placeholder grammar.
        - Replaces only candidates present in this vault's mapping.
        - Never-issued or other-nonce tokens are left untouched.
        - Single-pass: replacements are not re-scanned (so an original value
          that looks like a placeholder cannot trigger chain restoration).
        """
        if not text:
            return text

        def _replace(match: re.Match[str]) -> str:
            token = match.group(0)
            # Only restore tokens this vault actually issued.
            return self._placeholder_to_original.get(token, token)

        # re.sub performs a single left-to-right pass over the original text;
        # replacement text is not rescanned.
        return _PLACEHOLDER_RE.sub(_replace, text)

    def unrestored_warning(self, text: str) -> dict[str, Any] | None:
        """Describe placeholder-like tokens that this vault cannot restore.

        Only counts and entity types are returned; tokens and originals are
        never included. Exact tokens issued by this vault are skipped.
        """
        if not text:
            return None
        types: dict[str, int] = {}
        for match in _PLACEHOLDER_CANDIDATE_RE.finditer(text):
            token = match.group(0)
            if token in self._placeholder_to_original:
                continue
            entity_type = _placeholder_entity_type(token)
            types[entity_type] = types.get(entity_type, 0) + 1
        return _build_restore_warning(types)

    def restore_with_report(
        self, text: str
    ) -> tuple[str, dict[str, Any] | None]:
        """Restore exact tokens and report any unresolved placeholder tokens."""
        return self.restore(text), self.unrestored_warning(text)

    def __repr__(self) -> str:
        # Safe: never expose mapping or original values.
        return f"Vault(nonce={self._nonce!r}, issued={self.issued})"

    def __str__(self) -> str:
        # Safe: never expose mapping or original values.
        return self.__repr__()

    def __getstate__(self) -> None:
        # The mapping contains sensitive originals; do not allow pickling/serialization.
        raise TypeError("Vault cannot be pickled or serialized because it contains sensitive mappings")

    def __reduce__(self):  # type: ignore[no-untyped-def]
        # Also block pickle's reduce path.
        raise TypeError("Vault cannot be pickled or serialized because it contains sensitive mappings")


class StreamRestorer:
    """Restore vault placeholders incrementally from streamed model chunks.

    Placeholders can be split across chunks. The restorer holds back only a
    trailing fragment that could still become a placeholder and restores all
    complete tokens immediately.
    """

    __slots__ = ("_vault", "_buffer")

    def __init__(self, vault: Vault) -> None:
        self._vault = vault
        self._buffer = ""

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._buffer += chunk
        cut = len(self._buffer)
        last_open = self._buffer.rfind("<")
        if last_open != -1 and _is_partial_placeholder(self._buffer[last_open:]):
            cut = last_open
        if cut <= 0:
            return ""
        ready = self._buffer[:cut]
        self._buffer = self._buffer[cut:]
        return self._vault.restore(ready)

    def flush(self) -> str:
        remaining = self._buffer
        self._buffer = ""
        return self._vault.restore(remaining)
