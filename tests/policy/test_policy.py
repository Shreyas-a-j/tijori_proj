"""Tests for the policy loader (tijori_lite.policy).

These tests are written first, against the documented contract:

    load_policy(path) -> Policy

Policy exposes ``default_action`` and ``action_for(entity_type)``. Invalid
policies must raise ``PolicyError`` whose message names the problem and the
offending key, without ever echoing a secret value.

Run with: pytest tests/policy
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tijori_lite.contracts import ENTITY_TYPES, PolicyError, PolicyLike
from tijori_lite.policy import Policy, load_policy

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_POLICY_PATH = REPO_ROOT / "config" / "policy.yaml"

VALID_POLICY = """\
version: 1
default_action: mask
entities:
  AADHAAR: block
  PAN: mask
  EMAIL: allow
"""


def write_policy(tmp_path: Path, text: str, name: str = "policy.yaml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def yaml_scalar(value: Any) -> str:
    """Render a Python scalar as a YAML scalar (test helper)."""
    if isinstance(value, str):
        return repr(value)
    if value is None:
        return "null"
    return str(value)


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_load_valid_policy(tmp_path: Path) -> None:
    policy = load_policy(write_policy(tmp_path, VALID_POLICY))

    assert isinstance(policy, Policy)
    assert isinstance(policy, PolicyLike)
    assert policy.default_action == "mask"
    assert policy.action_for("AADHAAR") == "block"
    assert policy.action_for("PAN") == "mask"
    assert policy.action_for("EMAIL") == "allow"


def test_action_for_falls_back_to_default(tmp_path: Path) -> None:
    policy = load_policy(write_policy(tmp_path, VALID_POLICY))

    # Known entity types with no explicit rule use default_action.
    assert policy.action_for("GSTIN") == "mask"
    assert policy.action_for("JWT") == "mask"
    assert policy.action_for("PEM_PRIVATE_KEY") == "mask"


def test_load_policy_accepts_str_path(tmp_path: Path) -> None:
    path = write_policy(tmp_path, VALID_POLICY)
    policy = load_policy(str(path))
    assert policy.default_action == "mask"


def test_empty_entities_use_default_action(tmp_path: Path) -> None:
    path = write_policy(
        tmp_path,
        """\
version: 1
default_action: allow
entities: {}
""",
    )
    policy = load_policy(path)
    assert policy.default_action == "allow"
    for entity_type in ("AADHAAR", "EMAIL", "PEM_PRIVATE_KEY"):
        assert policy.action_for(entity_type) == "allow"


def test_missing_entities_key_uses_default_action(tmp_path: Path) -> None:
    path = write_policy(
        tmp_path,
        """\
version: 1
default_action: block
""",
    )
    policy = load_policy(path)
    assert policy.action_for("PAN") == "block"


def test_all_known_entity_types_are_accepted(tmp_path: Path) -> None:
    lines = ["version: 1", "default_action: mask", "entities:"]
    lines.extend(f"  {name}: mask" for name in sorted(ENTITY_TYPES))
    policy = load_policy(write_policy(tmp_path, "\n".join(lines) + "\n"))

    for name in ENTITY_TYPES:
        assert policy.action_for(name) == "mask"


def test_policy_is_immutable_after_load(tmp_path: Path) -> None:
    policy = load_policy(write_policy(tmp_path, VALID_POLICY))

    with pytest.raises((AttributeError, TypeError)):
        policy.default_action = "allow"  # type: ignore[misc]

    with pytest.raises(TypeError):
        policy.entities["PAN"] = "allow"  # type: ignore[index]

    # Behaviour must remain stable after failed mutation attempts.
    assert policy.default_action == "mask"
    assert policy.action_for("PAN") == "mask"
    assert policy.action_for("AADHAAR") == "block"


def test_default_config_policy_is_valid_and_matches_requirements() -> None:
    """The shipped default policy must load and contain the documented rules."""
    policy = load_policy(DEFAULT_POLICY_PATH)

    assert policy.default_action == "mask"

    must_block = {
        "PEM_PRIVATE_KEY",
        "AWS_SECRET_KEY",
        "OPENAI_KEY",
        "ANTHROPIC_KEY",
        "GITHUB_TOKEN",
        "AWS_ACCESS_KEY",
    }
    must_mask = {
        "AADHAAR",
        "PAN",
        "GSTIN",
        "IFSC",
        "UPI_ID",
        "IN_MOBILE",
        "JWT",
        "PERSON",
        "ADDRESS",
        "DOB",
        "GENDER",
    }
    must_allow = {"EMAIL"}

    for entity_type in must_block:
        assert policy.action_for(entity_type) == "block"
    for entity_type in must_mask:
        assert policy.action_for(entity_type) == "mask"
    for entity_type in must_allow:
        assert policy.action_for(entity_type) == "allow"

    # No accidental gaps or extra rules in the shipped policy.
    assert set(policy.entities) == must_block | must_mask | must_allow


# ---------------------------------------------------------------------------
# File / YAML errors
# ---------------------------------------------------------------------------


def test_missing_file_raises_policy_error(tmp_path: Path) -> None:
    with pytest.raises(PolicyError) as exc:
        load_policy(tmp_path / "missing.yaml")
    message = str(exc.value).lower()
    assert "missing.yaml" in message or "not found" in message


def test_unreadable_path_raises_policy_error(tmp_path: Path) -> None:
    directory = tmp_path / "not_a_file"
    directory.mkdir()
    with pytest.raises(PolicyError) as exc:
        load_policy(directory)
    assert "not_a_file" in str(exc.value) or "unreadable" in str(exc.value).lower()


def test_non_utf8_file_raises_policy_error(tmp_path: Path) -> None:
    path = tmp_path / "policy.yaml"
    path.write_bytes(b"\xff\xfe\x00\x00")
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert "policy.yaml" in str(exc.value)


def test_invalid_yaml_raises_policy_error(tmp_path: Path) -> None:
    path = write_policy(tmp_path, "version: [1, 2\n")
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    message = str(exc.value).lower()
    assert "yaml" in message or "parse" in message or "invalid" in message


@pytest.mark.parametrize("text", ["", "- just\n- a\n- list\n", "hello\n"])
def test_top_level_not_a_mapping_raises_policy_error(tmp_path: Path, text: str) -> None:
    path = write_policy(tmp_path, text)
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert "mapping" in str(exc.value).lower() or "top-level" in str(exc.value).lower()


def test_unknown_top_level_key_raises_policy_error(tmp_path: Path) -> None:
    path = write_policy(
        tmp_path,
        """\
version: 1
default_action: mask
entities: {}
defaut_action: block
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert "defaut_action" in str(exc.value)


def test_non_string_top_level_key_raises_policy_error(tmp_path: Path) -> None:
    path = write_policy(
        tmp_path,
        """\
version: 1
default_action: mask
entities: {}
1: nope
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert "key" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# Schema / value errors
# ---------------------------------------------------------------------------


def test_missing_version_raises_policy_error(tmp_path: Path) -> None:
    path = write_policy(
        tmp_path,
        """\
default_action: mask
entities: {}
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert "version" in str(exc.value).lower()


@pytest.mark.parametrize(
    "version_literal",
    ["2", "0", "-1", "1.0", "'1'", "true", "null", "[1]", "{}"],
)
def test_version_not_1_raises_policy_error(tmp_path: Path, version_literal: str) -> None:
    path = write_policy(
        tmp_path,
        f"""\
version: {version_literal}
default_action: mask
entities: {{}}
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert "version" in str(exc.value).lower()


def test_missing_default_action_raises_policy_error(tmp_path: Path) -> None:
    path = write_policy(
        tmp_path,
        """\
version: 1
entities:
  PAN: mask
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert "default_action" in str(exc.value)


@pytest.mark.parametrize("bad_action", ["MASK", "Block", "redact", "delete", "", None, 1, True])
def test_invalid_default_action_raises_policy_error(tmp_path: Path, bad_action: Any) -> None:
    path = write_policy(
        tmp_path,
        f"""\
version: 1
default_action: {yaml_scalar(bad_action)}
entities: {{}}
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    message = str(exc.value)
    assert "default_action" in message
    assert "action" in message.lower() or "invalid" in message.lower()


@pytest.mark.parametrize("bad_action", ["MASK", "Block", "redact", "delete", "", None, 1, True])
def test_invalid_entity_action_raises_policy_error(tmp_path: Path, bad_action: Any) -> None:
    path = write_policy(
        tmp_path,
        f"""\
version: 1
default_action: mask
entities:
  PAN: {yaml_scalar(bad_action)}
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    message = str(exc.value)
    # Must name the key and the problem.
    assert "PAN" in message
    assert "action" in message.lower() or "invalid" in message.lower()


def test_error_messages_do_not_echo_action_values(tmp_path: Path) -> None:
    """A malformed policy must not leak whatever was placed in an action slot."""
    secret = "sk-live-DO-NOT-LEAK-123456"

    path = write_policy(
        tmp_path,
        f"""\
version: 1
default_action: {secret}
entities: {{}}
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert secret not in str(exc.value)

    path = write_policy(
        tmp_path,
        f"""\
version: 1
default_action: mask
entities:
  PAN: {secret}
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert secret not in str(exc.value)
    assert "PAN" in str(exc.value)


@pytest.mark.parametrize(
    "entities_text",
    [
        "  - PAN\n  - EMAIL\n",
        " PAN\n",
        " null\n",
        " 42\n",
        " true\n",
    ],
)
def test_entities_not_a_mapping_raises_policy_error(tmp_path: Path, entities_text: str) -> None:
    path = write_policy(
        tmp_path,
        "version: 1\ndefault_action: mask\nentities:\n" + entities_text,
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert "entities" in str(exc.value).lower()


def test_unknown_entity_type_raises_policy_error(tmp_path: Path) -> None:
    path = write_policy(
        tmp_path,
        """\
version: 1
default_action: mask
entities:
  AADHAR: block
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    message = str(exc.value)
    assert "AADHAR" in message
    assert "unknown" in message.lower() or "entity" in message.lower()


@pytest.mark.parametrize("key", ["email", "pan", "Aadhaar", "NOT_A_REAL_TYPE", "AWS_ACCESS_KEY_ID"])
def test_unknown_entity_type_typos_do_not_pass(tmp_path: Path, key: str) -> None:
    path = write_policy(
        tmp_path,
        f"""\
version: 1
default_action: mask
entities:
  {key}: allow
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert key in str(exc.value)


@pytest.mark.parametrize("key_literal", ["123", "true", "null", "1.5", "[PAN]"])
def test_non_string_entity_key_raises_policy_error(tmp_path: Path, key_literal: str) -> None:
    path = write_policy(
        tmp_path,
        f"""\
version: 1
default_action: mask
entities:
  {key_literal}: mask
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    message = str(exc.value).lower()
    assert "key" in message or "entity" in message


# ---------------------------------------------------------------------------
# Duplicate keys
# ---------------------------------------------------------------------------


def test_duplicate_entity_key_raises_policy_error(tmp_path: Path) -> None:
    path = write_policy(
        tmp_path,
        """\
version: 1
default_action: mask
entities:
  PAN: mask
  PAN: block
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    message = str(exc.value).lower()
    assert "duplicate" in message
    assert "pan" in message


def test_duplicate_top_level_key_raises_policy_error(tmp_path: Path) -> None:
    path = write_policy(
        tmp_path,
        """\
version: 1
default_action: mask
default_action: block
entities: {}
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    message = str(exc.value).lower()
    assert "duplicate" in message
    assert "default_action" in message


def test_duplicate_nested_key_raises_policy_error(tmp_path: Path) -> None:
    path = write_policy(
        tmp_path,
        """\
version: 1
default_action: mask
entities:
  PAN:
    mask: mask
    mask: block
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert "duplicate" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# action_for validation
# ---------------------------------------------------------------------------


def test_action_for_unknown_entity_raises_policy_error(tmp_path: Path) -> None:
    policy = load_policy(write_policy(tmp_path, VALID_POLICY))
    with pytest.raises(PolicyError) as exc:
        policy.action_for("NOT_A_REAL_TYPE")
    assert "NOT_A_REAL_TYPE" in str(exc.value)


@pytest.mark.parametrize("bad_key", [None, 1, True, ["PAN"]])
def test_action_for_non_string_raises_policy_error(tmp_path: Path, bad_key: Any) -> None:
    policy = load_policy(write_policy(tmp_path, VALID_POLICY))
    with pytest.raises(PolicyError) as exc:
        policy.action_for(bad_key)  # type: ignore[arg-type]
    assert "key" in str(exc.value).lower() or "string" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# Security hardening (cyclic/deeply nested YAML)
# ---------------------------------------------------------------------------


def test_cyclic_alias_key_raises_policy_error_not_recursion_error(tmp_path: Path) -> None:
    path = write_policy(
        tmp_path,
        """\
version: 1
default_action: mask
entities:
  ? &a [*a]
  : mask
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert "key" in str(exc.value).lower()


def test_deeply_nested_yaml_raises_policy_error(tmp_path: Path) -> None:
    depth = 3000
    path = write_policy(
        tmp_path,
        "version: 1\ndefault_action: mask\nentities:\n  PAN: "
        + "[" * depth
        + "]" * depth
        + "\n",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    message = str(exc.value).lower()
    assert "nested" in message or "cyclic" in message or "yaml" in message


def test_merge_key_in_entities_is_rejected(tmp_path: Path) -> None:
    path = write_policy(
        tmp_path,
        """\
version: 1
default_action: mask
entities:
  <<: {PAN: block}
  PAN: allow
""",
    )
    with pytest.raises(PolicyError) as exc:
        load_policy(path)
    assert "key" in str(exc.value).lower()

