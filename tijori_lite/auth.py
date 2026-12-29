"""API key loading, verification and key generation CLI.

Keys file format (YAML list)::

    - id: demo
      sha256: <hex sha256 of the raw key>

Only the hash is stored. Verification hashes the presented key and compares it
with every stored hash using ``hmac.compare_digest`` without early exit.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

from tijori_lite.errors import KeyFileError

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


@dataclass(frozen=True)
class KeyEntry:
    id: str
    sha256: str


def hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_key() -> str:
    return "key-" + secrets.token_urlsafe(32)


def requires_keys(host: str) -> bool:
    """True when binding to a non-localhost address requires a keys file."""
    return host.strip().lower() not in _LOCAL_HOSTS


def load_keys(path: str | Path) -> list[KeyEntry]:
    """Load keys from YAML. A missing or empty file returns an empty list."""
    file_path = Path(path)
    if not file_path.exists():
        return []
    try:
        raw = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise KeyFileError(f"keys file unreadable: {file_path.name}") from None
    if not raw.strip():
        return []
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError:
        raise KeyFileError(f"keys file is not valid YAML: {file_path.name}") from None
    if data is None:
        return []
    if not isinstance(data, list):
        raise KeyFileError(f"keys file must be a list: {file_path.name}")
    entries: list[KeyEntry] = []
    for item in data:
        if not isinstance(item, dict):
            raise KeyFileError(f"keys file entry is not a mapping: {file_path.name}")
        key_id = item.get("id")
        digest = item.get("sha256")
        if not isinstance(key_id, str) or not key_id:
            raise KeyFileError(f"keys file entry has invalid id: {file_path.name}")
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(ch not in "0123456789abcdefABCDEF" for ch in digest)
        ):
            raise KeyFileError(f"keys file entry has invalid sha256: {file_path.name}")
        entries.append(KeyEntry(id=key_id, sha256=digest.lower()))
    return entries


def verify_key(presented: str, entries: Sequence[KeyEntry]) -> str | None:
    """Return the key id for ``presented`` or None.

    Every entry is compared in constant time; the loop does not stop early.
    """
    digest = hash_key(presented)
    matched: str | None = None
    for entry in entries:
        if hmac.compare_digest(digest, entry.sha256) and matched is None:
            matched = entry.id
    return matched


def parse_bearer(header_value: str | None) -> str | None:
    if not header_value:
        return None
    scheme, _, token = header_value.partition(" ")
    if scheme.lower() != "bearer":
        return None
    token = token.strip()
    return token or None


def save_keys(path: str | Path, entries: Sequence[KeyEntry]) -> None:
    """Atomically write the keys file, storing only hashes, with mode 0600."""
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"id": entry.id, "sha256": entry.sha256} for entry in entries]
    if file_path.suffix.lower() == ".json":
        text = json.dumps(rows, indent=2) + "\n"
    else:
        text = yaml.safe_dump(rows, sort_keys=False)
    tmp_path = file_path.with_name(f".{file_path.name}.tmp")
    tmp_path.write_text(text, encoding="utf-8")
    try:
        tmp_path.chmod(0o600)
    except OSError:
        pass
    tmp_path.replace(file_path)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tijori_lite.auth")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("genkey", help="generate a new API key")
    gen.add_argument("--id", required=True, dest="key_id", help="key id/name")
    gen.add_argument("--out", default=None, help="keys file to append the entry to")
    args = parser.parse_args(argv)

    if args.command == "genkey":
        if not args.key_id.strip():
            parser.error("--id must not be empty")
        raw_key = generate_key()
        entry = KeyEntry(id=args.key_id, sha256=hash_key(raw_key))
        if args.out:
            out_path = Path(args.out)
            existing: list[KeyEntry] = []
            if out_path.exists():
                try:
                    existing = load_keys(out_path)
                except KeyFileError:
                    existing = []
            existing = [item for item in existing if item.id != entry.id]
            existing.append(entry)
            save_keys(out_path, existing)
        print("Store this key now; it is not shown again:")
        print(raw_key)
        print("YAML entry:")
        print(f"- id: {entry.id}")
        print(f"  sha256: {entry.sha256}")
        if args.out:
            print(f"wrote keys file: {args.out}")
        return 0
    return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
