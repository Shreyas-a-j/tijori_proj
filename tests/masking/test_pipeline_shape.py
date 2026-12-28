"""Pipeline-shape tests that simulate how P1 calls the masking package.

P1 loads the YAML policy, creates one Vault per request, runs a detector, calls
apply_policy for each message, collects counts, and stops on a blocked message.
The upstream reply is masked text plus a placeholder from another request.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from tijori_lite.contracts import Finding
from tijori_lite.masking import Vault, apply_policy
from tijori_lite.policy import load_policy

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY = load_policy(REPO_ROOT / "config" / "policy.yaml")

MESSAGE_ONE = "PAN ABCDE1234F and email a@b.com"
MESSAGE_TWO = "Again PAN ABCDE1234F mobile 9876543210"
BLOCKED_MESSAGE = "secret -----BEGIN PRIVATE KEY----- tail"

PAN_VALUE = "ABCDE1234F"
EMAIL_VALUE = "a@b.com"
MOBILE_VALUE = "9876543210"
PEM_VALUE = "-----BEGIN PRIVATE KEY-----"


def fake_detector(text: str) -> list[Finding]:
    """Plain detector stand-in with hard-coded findings and offsets."""
    if text == MESSAGE_ONE:
        return [
            Finding(entity_type="PAN", start=4, end=14, value=PAN_VALUE, score=0.95),
            Finding(entity_type="EMAIL", start=25, end=32, value=EMAIL_VALUE, score=0.9),
        ]
    if text == MESSAGE_TWO:
        return [
            Finding(entity_type="PAN", start=10, end=20, value=PAN_VALUE, score=0.95),
            Finding(
                entity_type="IN_MOBILE",
                start=28,
                end=38,
                value=MOBILE_VALUE,
                score=0.9,
            ),
        ]
    if text == BLOCKED_MESSAGE:
        return [
            Finding(
                entity_type="PEM_PRIVATE_KEY",
                start=7,
                end=34,
                value=PEM_VALUE,
                score=1.0,
            ),
        ]
    return []


def fake_upstream(masked_text: str, foreign_placeholder: str) -> str:
    """Echo masked text and add a made-up placeholder from another request."""
    return f"Echo: {masked_text} | foreign: {foreign_placeholder}"


def run_pipeline(messages: list[str]) -> tuple[Vault, Counter[str], list[str], str | None]:
    """Simulate P1's per-request loop with ONE shared vault."""
    vault = Vault()
    totals: Counter[str] = Counter()
    masked_messages: list[str] = []
    blocked_at: str | None = None

    for text in messages:
        findings = fake_detector(text)
        res = apply_policy(text, findings, POLICY, vault)
        totals.update(res.counts)
        if res.blocked:
            blocked_at = text
            break
        masked_messages.append(res.text)

    return vault, totals, masked_messages, blocked_at


def foreign_placeholder_for(vault: Vault) -> str:
    """Make a well-formed token that this vault never issued."""
    nonce = "000000"
    if nonce == vault.nonce:
        nonce = "ffffff"
    return f"<TJ_PAN_99_{nonce}>"


def test_shared_vault_counts_restore_and_foreign_token_stay_untouched() -> None:
    vault, totals, masked_messages, blocked_at = run_pipeline(
        [MESSAGE_ONE, MESSAGE_TWO]
    )

    assert blocked_at is None
    assert len(masked_messages) == 2
    assert totals == Counter({"PAN": 2, "EMAIL": 1, "IN_MOBILE": 1})

    masked_one, masked_two = masked_messages
    assert PAN_VALUE not in masked_one
    assert PAN_VALUE not in masked_two
    assert MOBILE_VALUE not in masked_two
    assert EMAIL_VALUE in masked_one  # EMAIL is allow in the default policy

    pan_tokens_one = re.findall(r"<TJ_PAN_\d+_[0-9a-f]{6}>", masked_one)
    pan_tokens_two = re.findall(r"<TJ_PAN_\d+_[0-9a-f]{6}>", masked_two)
    assert len(pan_tokens_one) == 1
    assert len(pan_tokens_two) == 1
    # The same PAN in two messages gets one placeholder from the shared vault.
    assert pan_tokens_one[0] == pan_tokens_two[0]
    assert vault.issued == 2  # one PAN placeholder and one IN_MOBILE placeholder

    foreign = foreign_placeholder_for(vault)
    reply = fake_upstream("\n".join(masked_messages), foreign)
    assert foreign in reply
    assert pan_tokens_one[0] in reply

    restored = vault.restore(reply)
    assert restored == (
        f"Echo: {MESSAGE_ONE}\n{MESSAGE_TWO} | foreign: {foreign}"
    )
    # The foreign placeholder is still present and was not restored.
    assert foreign in restored
    assert restored.count(foreign) == 1
    assert pan_tokens_one[0] not in restored


def test_pipeline_stops_on_blocked_and_does_not_forward_it() -> None:
    vault, totals, masked_messages, blocked_at = run_pipeline(
        [MESSAGE_ONE, BLOCKED_MESSAGE, MESSAGE_TWO]
    )

    assert blocked_at == BLOCKED_MESSAGE
    assert len(masked_messages) == 1
    # Counts aggregate only for messages processed up to and including the block.
    assert totals == Counter({"PAN": 1, "EMAIL": 1, "PEM_PRIVATE_KEY": 1})

    foreign = foreign_placeholder_for(vault)
    forwarded = [fake_upstream(masked_messages[0], foreign)]
    assert len(forwarded) == 1
    assert PEM_VALUE not in forwarded[0]
    assert vault.restore(forwarded[0]) == f"Echo: {MESSAGE_ONE} | foreign: {foreign}"
