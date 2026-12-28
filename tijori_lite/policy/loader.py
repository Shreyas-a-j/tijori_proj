"""Policy loader for tijori_lite.

Loads and validates a YAML policy file into an immutable :class:`Policy`.

Policy schema::

    version: 1
    default_action: mask          # required: mask | block | allow
    entities:
      AADHAAR: block
      PAN: mask
      EMAIL: allow

Security properties:
- YAML is parsed with PyYAML's safe loader only; no arbitrary object
  construction. ``yaml.safe_load`` produces the data, and ``yaml.compose``
  (also restricted to ``SafeLoader``) is used solely to inspect the node tree
  for duplicate keys, which ``safe_load`` silently collapses.
- Error messages name the problem and the offending *key* only. Values from
  the file (which could contain secrets) are never echoed.
- Unknown entity types, unknown top-level keys, duplicate keys, non-string keys
  and out-of-range actions are rejected so typos cannot silently pass.
- The returned ``Policy`` is frozen and exposes a read-only entities mapping.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

import yaml

from tijori_lite.contracts import ENTITY_TYPES, Action, PolicyError

_ALLOWED_ACTIONS: tuple[Action, ...] = ("mask", "block", "allow")
_ALLOWED_ACTIONS_SET: frozenset[str] = frozenset(_ALLOWED_ACTIONS)
_TOP_LEVEL_KEYS: frozenset[str] = frozenset({"version", "default_action", "entities"})


def _err(message: str) -> PolicyError:
    """Build a PolicyError with a consistent, secret-free message."""
    return PolicyError(message)


def _validate_action(value: Any, *, context: str) -> Action:
    """Return ``value`` as an Action or raise PolicyError.

    The value itself is deliberately not included in the error message: a user
    may accidentally place a secret in an action slot, and error messages must
    never echo secrets.
    """
    if not isinstance(value, str) or value not in _ALLOWED_ACTIONS_SET:
        allowed = ", ".join(_ALLOWED_ACTIONS)
        raise _err(
            f"{context}: invalid action; expected one of: {allowed} "
            "(case-sensitive)"
        )
    return cast(Action, value)


def _validate_entity_key(key: Any, *, context: str = "entities") -> str:
    """Return ``key`` as a known entity type name or raise PolicyError."""
    if not isinstance(key, str):
        raise _err(
            f"{context}: entity key must be a string, got {type(key).__name__}"
        )
    if key not in ENTITY_TYPES:
        raise _err(f"{context}: unknown entity type {key!r}")
    return key


# ---------------------------------------------------------------------------
# YAML loading (safe only)
# ---------------------------------------------------------------------------


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise _err(f"policy file not found: {path.name}") from exc
    except UnicodeDecodeError as exc:
        raise _err(f"policy file is not valid UTF-8: {path.name}") from exc
    except OSError as exc:
        # Deliberately omit OS details (they can include paths and other noise).
        raise _err(f"policy file unreadable: {path.name}") from exc


def _fingerprint(node: yaml.nodes.Node) -> tuple[Any, ...]:
    """Return a hashable identity for a YAML node.

    Using the node tag as well as its content keeps ``1`` and ``true``
    distinct, matching YAML's own notion of distinct keys.
    """
    if isinstance(node, yaml.nodes.ScalarNode):
        return (node.tag, node.value)
    if isinstance(node, yaml.nodes.SequenceNode):
        return (node.tag, tuple(_fingerprint(item) for item in node.value))
    if isinstance(node, yaml.nodes.MappingNode):
        return (
            node.tag,
            tuple(
                (_fingerprint(key_node), _fingerprint(value_node))
                for key_node, value_node in node.value
            ),
        )
    return (repr(node),)


def _display_key(node: yaml.nodes.Node) -> str:
    if isinstance(node, yaml.nodes.ScalarNode):
        return node.value
    return "<non-scalar key>"


def _find_duplicate_key(
    node: yaml.nodes.Node, visited: set[int]
) -> str | None:
    """Return the first duplicated key found in the node tree, if any."""
    # YAML aliases can make the node graph cyclic/shared; only inspect each node once.
    if id(node) in visited:
        return None
    visited.add(id(node))

    if isinstance(node, yaml.nodes.MappingNode):
        seen: set[tuple[Any, ...]] = set()
        for key_node, _value_node in node.value:
            fingerprint = _fingerprint(key_node)
            if fingerprint in seen:
                return _display_key(key_node)
            seen.add(fingerprint)
        for key_node, value_node in node.value:
            duplicate = _find_duplicate_key(key_node, visited)
            if duplicate is not None:
                return duplicate
            duplicate = _find_duplicate_key(value_node, visited)
            if duplicate is not None:
                return duplicate
    elif isinstance(node, yaml.nodes.SequenceNode):
        for item in node.value:
            duplicate = _find_duplicate_key(item, visited)
            if duplicate is not None:
                return duplicate
    return None


def _find_non_string_key(
    node: yaml.nodes.Node, visited: set[int]
) -> str | None:
    """Return a description of the first non-string mapping key, if any.

    The schema only permits string keys. Checking the composed node tree means
    a complex key (e.g. a list) is reported as a key error instead of surfacing
    as a generic PyYAML "unhashable key" parse failure.
    """
    if id(node) in visited:
        return None
    visited.add(id(node))

    if isinstance(node, yaml.nodes.MappingNode):
        for key_node, value_node in node.value:
            if not (
                isinstance(key_node, yaml.nodes.ScalarNode)
                and key_node.tag == "tag:yaml.org,2002:str"
            ):
                return _display_key(key_node)
            invalid = _find_non_string_key(key_node, visited)
            if invalid is not None:
                return invalid
            invalid = _find_non_string_key(value_node, visited)
            if invalid is not None:
                return invalid
    elif isinstance(node, yaml.nodes.SequenceNode):
        for item in node.value:
            invalid = _find_non_string_key(item, visited)
            if invalid is not None:
                return invalid
    return None


def _load_yaml(path: Path) -> Any:
    raw = _read_text(path)

    # Duplicate keys are valid YAML syntax, so safe_load would keep only the last
    # value. Compose the (safe) node tree first and reject duplicates explicitly.
    try:
        root = yaml.compose(raw, Loader=yaml.SafeLoader)
    except RecursionError as exc:
        raise _err("policy: YAML structure is too deeply nested or cyclic") from exc
    except yaml.YAMLError as exc:
        raise _err(f"policy file is not valid YAML: {path.name}") from exc

    if root is not None:
        try:
            # Check key types first: this rejects cyclic or complex keys before
            # any recursive fingerprinting, and makes all remaining keys strings.
            non_string_key = _find_non_string_key(root, set())
            if non_string_key is not None:
                raise _err(
                    f"policy: mapping key {non_string_key!r} must be a string"
                )

            duplicate = _find_duplicate_key(root, set())
            if duplicate is not None:
                raise _err(f"policy: duplicate key {duplicate!r} in mapping")
        except RecursionError as exc:
            raise _err("policy: YAML structure is too deeply nested or cyclic") from exc

    # Authoritative parse: safe_load only. Never use Loader/FullLoader here.
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        # YAML errors may include document content; keep the message generic.
        raise _err(f"policy file is not valid YAML: {path.name}") from exc
    except RecursionError as exc:
        raise _err("policy: YAML structure is too deeply nested or cyclic") from exc
    except (TypeError, ValueError) as exc:
        # Defensive: e.g. a sequence/mapping used as a key is unhashable.
        raise _err(
            f"policy: unsupported key in policy file (keys must be strings): "
            f"{path.name}"
        ) from exc


# ---------------------------------------------------------------------------
# Policy object
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Policy:
    """Immutable mapping of entity type to action, plus a default action."""

    default_action: Action
    _entities: Mapping[str, Action]

    def __post_init__(self) -> None:
        # Validate even when a Policy is constructed directly (not via load_policy).
        if (
            not isinstance(self.default_action, str)
            or self.default_action not in _ALLOWED_ACTIONS_SET
        ):
            allowed = ", ".join(_ALLOWED_ACTIONS)
            raise _err(
                f"default_action: invalid action; expected one of: {allowed} "
                "(case-sensitive)"
            )
        if not isinstance(self._entities, Mapping):
            raise _err("entities: must be a mapping of entity type to action")

        validated: dict[str, Action] = {}
        for key, value in self._entities.items():
            entity_type = _validate_entity_key(key)
            validated[entity_type] = _validate_action(
                value, context=f"entities.{entity_type}"
            )

        # Freeze the mapping so callers cannot mutate policy state after load.
        object.__setattr__(self, "_entities", MappingProxyType(validated))

    def action_for(self, entity_type: str) -> Action:
        """Return the explicit action for ``entity_type`` or the default action.

        ``entity_type`` must be a known entity type; unknown values raise
        :class:`PolicyError` rather than silently inheriting the default, so a
        detector typo cannot weaken policy unexpectedly.
        """
        key = _validate_entity_key(entity_type, context="action_for")
        return self._entities.get(key, self.default_action)

    @property
    def entities(self) -> Mapping[str, Action]:
        """Read-only view of the explicit entity rules."""
        return self._entities


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def load_policy(path: str | Path) -> Policy:
    """Load and validate a policy YAML file.

    Args:
        path: Path to the YAML policy file.

    Returns:
        An immutable :class:`Policy`.

    Raises:
        PolicyError: if the file is missing/unreadable, is not valid YAML, or
            violates the policy schema.
    """
    policy_path = Path(path)
    data = _load_yaml(policy_path)

    if not isinstance(data, dict):
        raise _err(
            f"policy: top-level must be a mapping, got {type(data).__name__}"
        )

    # Reject mistyped/unknown top-level keys (e.g. "defaut_action").
    for key in data:
        if not isinstance(key, str):
            raise _err(
                f"policy: top-level key must be a string, got {type(key).__name__}"
            )
    unknown_keys = sorted(set(data) - _TOP_LEVEL_KEYS)
    if unknown_keys:
        rendered = ", ".join(repr(key) for key in unknown_keys)
        raise _err(f"policy: unknown top-level key(s): {rendered}")

    if "version" not in data:
        raise _err("policy: missing required key 'version'")
    version = data["version"]
    # Strict: only the integer 1 is accepted (rejects True, "1", 1.0, ...).
    if type(version) is not int or version != 1:
        raise _err(
            "policy: 'version' is not supported; the only valid version is 1 "
            f"(got type {type(version).__name__})"
        )

    if "default_action" not in data:
        raise _err("policy: missing required key 'default_action'")
    default_action = _validate_action(data["default_action"], context="default_action")

    entities_raw = data.get("entities", {})
    if not isinstance(entities_raw, dict):
        raise _err(
            "entities: must be a mapping of entity type to action, "
            f"got {type(entities_raw).__name__}"
        )

    entities: dict[str, Action] = {}
    for key, value in entities_raw.items():
        entity_type = _validate_entity_key(key)
        entities[entity_type] = _validate_action(
            value, context=f"entities.{entity_type}"
        )

    return Policy(default_action=default_action, _entities=entities)
