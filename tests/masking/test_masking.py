"""Tests for tijori_lite.masking (P3)."""
from __future__ import annotations

import re
import time

import pytest

from tijori_lite.contracts import Finding, MaskResult
from tijori_lite.masking import Vault, apply_policy, resolve_findings


class FakePolicy:
    def __init__(self, mapping: dict[str, str], default_action: str = "mask"):
        self.default_action = default_action
        self._mapping = mapping

    def action_for(self, entity_type: str) -> str:
        return self._mapping.get(entity_type, self.default_action)


# The frozen contract Finding deliberately has no `value` field; offsets are
# authoritative. Tests that still pass a value keep checking offset behaviour.
def F(entity_type: str, start: int, end: int, _value: str = "", score: float = 1.0) -> Finding:
    return Finding(entity_type=entity_type, start=start, end=end, score=score)


# --- Vault tests ---


def test_vault_nonce_is_6_hex_chars() -> None:
    v = Vault()
    # Issue to observe nonce via placeholder format.
    ph = v._issue("PAN", "ABCDE1234F")
    m = re.fullmatch(r"<TJ_PAN_1_([0-9a-f]{6})>", ph)
    assert m is not None


def test_issue_increments_per_entity_type_and_reuses_same_pair() -> None:
    v = Vault()
    p1 = v._issue("PAN", "ABCDE1234F")
    p2 = v._issue("PAN", "ABCDE1234F")
    p3 = v._issue("PAN", "ZZZZZ9999Z")
    p4 = v._issue("EMAIL", "a@b.com")
    assert p1 == p2
    assert p1 != p3
    assert p1.endswith(p3[-7:])  # same nonce
    assert p1.split("_")[2] == "1"  # n for PAN
    assert p3.split("_")[2] == "2"
    assert p4.split("_")[2] == "1"  # EMAIL counter independent
    assert v.issued == 3


def test_restore_only_exact_tokens_issued_by_this_vault() -> None:
    v = Vault()
    ph = v._issue("PAN", "ABCDE1234F")
    text = f"hello {ph} world"
    assert v.restore(text) == "hello ABCDE1234F world"


def test_never_issued_well_formed_placeholder_untouched() -> None:
    v = Vault()
    issued = v._issue("PAN", "ABCDE1234F")  # issues <TJ_PAN_1_{nonce}>
    nonce = issued.rsplit("_", 1)[-1][:-1]  # 6-char hex nonce
    # Well-formed, same nonce as this vault, but never issued (n=99).
    never_issued_same_nonce = f"<TJ_PAN_99_{nonce}>"
    # Well-formed but different nonce.
    never_issued_other_nonce = "<TJ_PAN_2_000000>"
    assert v.restore(never_issued_same_nonce) == never_issued_same_nonce
    assert v.restore(never_issued_other_nonce) == never_issued_other_nonce


def test_different_vaults_have_different_nonces_and_cannot_restore_each_other() -> None:
    v1 = Vault()
    v2 = Vault()
    ph1 = v1._issue("PAN", "ABCDE1234F")
    ph2 = v2._issue("PAN", "ABCDE1234F")
    assert ph1 != ph2
    # Request B cannot restore request A's placeholder.
    assert v2.restore(ph1) == ph1
    assert v1.restore(ph2) == ph2
    # Each restores its own.
    assert v1.restore(ph1) == "ABCDE1234F"
    assert v2.restore(ph2) == "ABCDE1234F"


def test_user_supplied_fake_placeholder_not_issued_by_vault_is_untouched() -> None:
    v = Vault()
    # User supplies a well-formed looking token that this vault never issued.
    user_text = "my token is <TJ_AADHAAR_1_abcdef> do not touch"
    assert v.restore(user_text) == user_text


def test_restore_is_single_pass_no_chain_restoration() -> None:
    v = Vault()
    # Original value itself looks like a placeholder issued by this vault.
    inner = v._issue("EMAIL", "real@example.com")
    # Now issue a placeholder whose original value is that placeholder-like string.
    outer = v._issue("PAN", inner)
    # Restoring the outer placeholder should yield the inner placeholder string,
    # NOT recursively restore it to real@example.com.
    assert v.restore(f"value={outer}") == f"value={inner}"
    # And the inner is still restorable on its own.
    assert v.restore(inner) == "real@example.com"


def test_repr_and_str_do_not_expose_original_values() -> None:
    v = Vault()
    secret = "ABCDE1234F"
    v._issue("PAN", secret)
    r = repr(v)
    s = str(v)
    assert secret not in r
    assert secret not in s
    # Should still be informative/safe.
    assert "Vault" in r or "vault" in r.lower()


def test_vault_mapping_not_picklable() -> None:
    import pickle

    v = Vault()
    v._issue("PAN", "ABCDE1234F")
    with pytest.raises(TypeError):
        pickle.dumps(v)


# --- apply_policy tests ---


def test_single_mask_finding() -> None:
    v = Vault()
    policy = FakePolicy({"PAN": "mask"})
    text = "my pan is ABCDE1234F ok"
    findings = [F("PAN", 10, 20, "ABCDE1234F")]
    res = apply_policy(text, findings, policy, v)
    assert isinstance(res, MaskResult)
    assert res.blocked is False
    assert res.blocked_types == []
    assert res.counts == {"PAN": 1}
    assert res.masked_count == 1
    assert "ABCDE1234F" not in res.text
    assert res.text.startswith("my pan is <TJ_PAN_1_")
    assert v.restore(res.text) == text


def test_multiple_findings_and_adjacent() -> None:
    v = Vault()
    policy = FakePolicy({"PAN": "mask", "EMAIL": "mask"})
    text = "ABCDE1234Fa@b.com"
    # Adjacent findings: PAN ends at 10, EMAIL starts at 10.
    findings = [
        F("PAN", 0, 10, "ABCDE1234F"),
        F("EMAIL", 10, 17, "a@b.com"),
    ]
    res = apply_policy(text, findings, policy, v)
    assert res.blocked is False
    assert res.counts == {"PAN": 1, "EMAIL": 1}
    assert res.masked_count == 2
    assert "ABCDE1234F" not in res.text
    assert "a@b.com" not in res.text
    assert v.restore(res.text) == text


def test_overlapping_findings_different_actions_block_wins() -> None:
    v = Vault()
    # Overlapping spans: stricter action (BLOCK > MASK > ALLOW) wins.
    policy = FakePolicy({"PAN": "block", "EMAIL": "mask"})
    text = "contact ABCDE1234F now"
    # Overlapping: EMAIL finding mistakenly overlaps PAN region.
    findings = [
        F("PAN", 8, 18, "ABCDE1234F", score=0.9),
        F("EMAIL", 8, 18, "ABCDE1234F", score=0.99),  # higher score but less strict action
    ]
    res = apply_policy(text, findings, policy, v)
    assert res.blocked is True
    assert res.blocked_types == ["PAN"]
    assert res.counts == {"PAN": 1}
    assert res.text == ""
    assert res.masked_count == 0


def test_overlapping_same_action_longer_span_wins_then_score_then_start() -> None:
    v = Vault()
    policy = FakePolicy({"PAN": "mask"})
    text = "xxABCDE1234Fyy"
    # Two overlapping mask findings for same region: longer span wins.
    findings = [
        F("PAN", 2, 10, "ABCDE123", score=0.5),   # shorter
        F("PAN", 2, 12, "ABCDE1234F", score=0.4),  # longer
    ]
    res = apply_policy(text, findings, policy, v)
    assert res.blocked is False
    assert res.counts == {"PAN": 1}
    assert res.masked_count == 1
    assert v.restore(res.text) == text
    # The full PAN was replaced (longer span).
    assert "ABCDE1234F" not in res.text


def test_same_value_twice_gets_one_placeholder() -> None:
    v = Vault()
    policy = FakePolicy({"PAN": "mask"})
    text = "ABCDE1234F and again ABCDE1234F"
    findings = [
        F("PAN", 0, 10, "ABCDE1234F"),
        F("PAN", 21, 31, "ABCDE1234F"),
    ]
    res = apply_policy(text, findings, policy, v)
    assert res.masked_count == 2
    assert res.counts == {"PAN": 2}
    # Both replaced with the same placeholder token.
    # Extract placeholders.
    phs = re.findall(r"<TJ_PAN_\d+_[0-9a-f]{6}>", res.text)
    assert len(phs) == 2
    assert phs[0] == phs[1]
    assert v.issued == 1
    assert v.restore(res.text) == text


def test_allow_findings_counted_but_not_masked() -> None:
    v = Vault()
    policy = FakePolicy({"EMAIL": "allow"})
    text = "mail me at a@b.com please"
    findings = [F("EMAIL", 11, 18, "a@b.com")]
    res = apply_policy(text, findings, policy, v)
    assert res.blocked is False
    assert res.counts == {"EMAIL": 1}
    assert res.masked_count == 0
    assert res.text == text


def test_block_returns_blocked_true_and_empty_text() -> None:
    v = Vault()
    policy = FakePolicy({"PEM_PRIVATE_KEY": "block", "PAN": "mask"})
    text = "key=-----BEGIN RSA----- and PAN ABCDE1234F"
    findings = [
        F("PEM_PRIVATE_KEY", 4, 23, "-----BEGIN RSA-----"),
        F("PAN", 32, 42, "ABCDE1234F"),
    ]
    res = apply_policy(text, findings, policy, v)
    assert res.blocked is True
    assert res.blocked_types == ["PEM_PRIVATE_KEY"]
    assert res.counts == {"PAN": 1, "PEM_PRIVATE_KEY": 1}
    assert res.text == ""
    assert res.masked_count == 0


def test_unicode_hinglish_text_with_correct_offsets() -> None:
    v = Vault()
    policy = FakePolicy({"PAN": "mask", "IN_MOBILE": "mask"})
    text = "भाई मेरा PAN ABCDE1234F है और mobile 9876543210 है"
    pan_start = text.index("ABCDE1234F")
    pan_end = pan_start + len("ABCDE1234F")
    mob_start = text.index("9876543210")
    mob_end = mob_start + len("9876543210")
    findings = [
        F("PAN", pan_start, pan_end, "ABCDE1234F"),
        F("IN_MOBILE", mob_start, mob_end, "9876543210"),
    ]
    res = apply_policy(text, findings, policy, v)
    assert res.blocked is False
    assert "ABCDE1234F" not in res.text
    assert "9876543210" not in res.text
    assert "भाई मेरा PAN" in res.text
    assert "है और mobile" in res.text
    assert v.restore(res.text) == text


def test_zero_length_and_out_of_range_findings_ignored() -> None:
    v = Vault()
    policy = FakePolicy({"PAN": "mask"})
    text = "ok ABCDE1234F"
    findings = [
        F("PAN", 3, 3, ""),            # zero-length
        F("PAN", -1, 5, "bad"),        # out of range
        F("PAN", 0, 100, "bad"),       # out of range
        F("PAN", 3, 13, "ABCDE1234F"), # valid
    ]
    res = apply_policy(text, findings, policy, v)
    assert res.counts == {"PAN": 1}
    assert res.masked_count == 1
    assert v.restore(res.text) == text


def test_user_supplied_fake_placeholder_in_text_not_special_at_mask_time() -> None:
    v = Vault()
    policy = FakePolicy({"EMAIL": "mask"})
    # User text already contains a placeholder-looking token; mask time shouldn't treat it specially.
    text = "see <TJ_PAN_1_abcdef> and mail a@b.com"
    email_start = text.index("a@b.com")
    findings = [F("EMAIL", email_start, email_start + 7, "a@b.com")]
    res = apply_policy(text, findings, policy, v)
    # The fake token remains as-is in masked output (it wasn't a finding span).
    assert "<TJ_PAN_1_abcdef>" in res.text
    assert "a@b.com" not in res.text
    assert v.restore(res.text) == text


def test_huge_text_10k_findings_runs_fast() -> None:
    v = Vault()
    policy = FakePolicy({"PAN": "mask"})
    # Build a large text with 10k PAN-like tokens separated by spaces.
    token = "ABCDE1234F"
    parts = [token] * 10_000
    text = " ".join(parts)
    findings: list[Finding] = []
    offset = 0
    for p in parts:
        start = offset
        end = start + len(p)
        findings.append(F("PAN", start, end, p))
        offset = end + 1  # space
    t0 = time.perf_counter()
    res = apply_policy(text, findings, policy, v)
    elapsed = time.perf_counter() - t0
    assert res.masked_count == 10_000
    assert res.counts == {"PAN": 10_000}
    assert v.issued == 1  # same value -> same placeholder
    assert elapsed < 1.0, f"took too long: {elapsed:.3f}s"
    # Spot-check restore works.
    restored = v.restore(res.text)
    assert restored == text


# --- Security regression tests ---


def test_finding_with_mismatched_value_still_masks_its_span() -> None:
    """Offsets are authoritative; a wrong value must not skip masking."""
    v = Vault()
    policy = FakePolicy({"PAN": "mask"})
    text = "id ABCDE1234F end"
    findings = [F("PAN", 3, 13, "WRONGVALUE")]
    res = apply_policy(text, findings, policy, v)
    assert res.masked_count == 1
    assert res.counts == {"PAN": 1}
    assert "ABCDE1234F" not in res.text
    assert v.restore(res.text) == text


@pytest.mark.parametrize(
    "bad_span",
    [(0.0, 10.0), ("0", "10"), (False, 10), (0, True), (None, 10)],
)
def test_non_integer_offsets_are_ignored_safely(bad_span: tuple[object, object]) -> None:
    v = Vault()
    policy = FakePolicy({"PAN": "mask"})
    text = "ABCDE1234F ok"
    bad = Finding(
        entity_type="PAN",
        start=bad_span[0],  # type: ignore[arg-type]
        end=bad_span[1],  # type: ignore[arg-type]
    )
    res = apply_policy(text, [bad], policy, v)
    assert res.blocked is False
    assert res.counts == {}
    assert res.masked_count == 0
    assert res.text == text


def test_invalid_score_does_not_crash_overlap_resolution() -> None:
    v = Vault()
    policy = FakePolicy({"PAN": "mask", "EMAIL": "mask"})
    text = "ABCDE1234F"
    findings = [
        Finding(entity_type="PAN", start=0, end=10, score=None),  # type: ignore[arg-type]
        Finding(entity_type="EMAIL", start=0, end=10, score="high"),  # type: ignore[arg-type]
    ]
    res = apply_policy(text, findings, policy, v)
    assert res.masked_count == 1
    assert res.counts in ({"PAN": 1}, {"EMAIL": 1})
    assert v.restore(res.text) == text


def test_unicode_offsets_with_emoji_combining_devanagari_and_crlf() -> None:
    v = Vault()
    policy = FakePolicy({"PAN": "mask", "IN_MOBILE": "mask", "EMAIL": "mask"})
    text = (
        "😀 cafe\u0301\r\n"
        "भाई क्ष PAN ABCDE1234F है\r\n"
        "mail a@b.com\r\n"
        "mobile 9876543210\r\n"
    )
    values = [
        ("PAN", "ABCDE1234F"),
        ("EMAIL", "a@b.com"),
        ("IN_MOBILE", "9876543210"),
    ]
    findings = []
    for entity_type, value in values:
        start = text.index(value)
        findings.append(F(entity_type, start, start + len(value), value))

    res = apply_policy(text, findings, policy, v)
    assert res.masked_count == 3
    for _, value in values:
        assert value not in res.text
    assert "😀 cafe\u0301\r\n" in res.text
    assert "भाई क्ष PAN " in res.text
    assert "\r\nmail " in res.text
    assert v.restore(res.text) == text


def test_restore_treats_original_as_literal_not_regex_template() -> None:
    v = Vault()
    original = r"\1 \g<0> $HOME"
    placeholder = v._issue("PAN", original)
    assert v.restore(f"before {placeholder} after") == f"before {original} after"


def test_vault_exception_message_has_no_original_value() -> None:
    import pickle

    v = Vault()
    secret = "ABCDE1234F"
    v._issue("PAN", secret)
    with pytest.raises(TypeError) as exc:
        pickle.dumps(v)
    assert secret not in str(exc.value)
    assert secret not in repr(v)
    assert secret not in str(v)


def test_restore_regex_has_no_catastrophic_backtracking() -> None:
    v = Vault()
    chunk = "<TJ_" + "A" * 20_000 + "_" + "1" * 20_000 + "_" + "g" * 20_000 + " "
    adversarial = chunk * 3
    t0 = time.perf_counter()
    assert v.restore(adversarial) == adversarial
    elapsed = time.perf_counter() - t0
    assert elapsed < 1.0, f"restore took too long: {elapsed:.3f}s"


# --- Repeated value propagation tests ---


def test_repeated_masked_name_reuses_the_same_placeholder() -> None:
    v = Vault()
    policy = FakePolicy({"PERSON": "mask"})
    name = "Asha Rao"
    text = f"Name: {name}. {name} called today."
    first = text.index(name)
    findings = [F("PERSON", first, first + len(name))]
    res = apply_policy(text, findings, policy, v)
    placeholders = re.findall(r"<TJ_PERSON_\d+_[0-9a-f]{6}>", res.text)
    assert len(placeholders) == 2
    assert placeholders[0] == placeholders[1]
    assert name not in res.text
    assert res.counts == {"PERSON": 2}
    assert res.masked_count == 2
    assert v.issued == 1
    assert v.restore(res.text) == text


@pytest.mark.parametrize(
    ("entity_type", "value"),
    [("ADDRESS", "12 MG Road, Pune"), ("DOB", "01/01/1990")],
)
def test_repeated_address_or_dob_reuses_the_same_placeholder(
    entity_type: str, value: str
) -> None:
    v = Vault()
    policy = FakePolicy({entity_type: "mask"})
    text = f"First: {value}. Again: {value}."
    first = text.index(value)
    findings = [F(entity_type, first, first + len(value))]
    res = apply_policy(text, findings, policy, v)
    placeholders = re.findall(
        rf"<TJ_{entity_type}_\d+_[0-9a-f]{{6}}>", res.text
    )
    assert len(placeholders) == 2
    assert placeholders[0] == placeholders[1]
    assert value not in res.text
    assert res.counts == {entity_type: 2}
    assert res.masked_count == 2
    assert v.restore(res.text) == text


def test_non_repeated_value_is_masked_once_and_other_text_unchanged() -> None:
    v = Vault()
    policy = FakePolicy({"PERSON": "mask"})
    name = "Asha Rao"
    text = f"Hello {name}, welcome aboard."
    start = text.index(name)
    res = apply_policy(text, [F("PERSON", start, start + len(name))], policy, v)
    placeholders = re.findall(r"<TJ_PERSON_\d+_[0-9a-f]{6}>", res.text)
    assert len(placeholders) == 1
    assert res.counts == {"PERSON": 1}
    assert res.text.endswith(", welcome aboard.")
    assert v.restore(res.text) == text


def test_no_findings_leaves_text_unchanged() -> None:
    v = Vault()
    policy = FakePolicy({"PERSON": "mask"})
    text = "Nothing sensitive here."
    res = apply_policy(text, [], policy, v)
    assert res.text == text
    assert res.counts == {}
    assert res.masked_count == 0


def test_allow_findings_are_not_propagated() -> None:
    v = Vault()
    policy = FakePolicy({"EMAIL": "allow"})
    text = "mail a@b.com or a@b.com"
    first = text.index("a@b.com")
    findings = [F("EMAIL", first, first + len("a@b.com"))]
    res = apply_policy(text, findings, policy, v)
    assert res.text == text
    assert res.counts == {"EMAIL": 1}
    assert res.masked_count == 0


def test_blocked_request_keeps_current_behavior_without_propagation() -> None:
    v = Vault()
    policy = FakePolicy({"PEM_PRIVATE_KEY": "block", "PAN": "mask"})
    pem = "-----BEGIN RSA-----"
    pan = "ABCDE1234F"
    text = f"key={pem} PAN {pan} again {pan}"
    pem_start = text.index(pem)
    pan_start = text.index(pan)
    findings = [
        F("PEM_PRIVATE_KEY", pem_start, pem_start + len(pem)),
        F("PAN", pan_start, pan_start + len(pan)),
    ]
    res = apply_policy(text, findings, policy, v)
    assert res.blocked is True
    assert res.text == ""
    assert res.counts == {"PEM_PRIVATE_KEY": 1, "PAN": 1}
    assert res.masked_count == 0


def test_propagated_longer_value_wins_over_existing_shorter_mask() -> None:
    v = Vault()
    policy = FakePolicy({"PERSON": "mask"})
    name = "Asha Rao"
    text = f"{name} called. {name} left."
    second = text.index(name, 1)
    # First spot only has a short detection; the second has the full name.
    findings = [
        F("PERSON", 0, 4, score=0.5),
        F("PERSON", second, second + len(name), score=0.9),
    ]
    res = apply_policy(text, findings, policy, v)
    placeholders = re.findall(r"<TJ_PERSON_\d+_[0-9a-f]{6}>", res.text)
    assert len(placeholders) == 2
    assert placeholders[0] == placeholders[1]
    assert name not in res.text
    assert res.counts == {"PERSON": 2}
    assert res.masked_count == 2
    assert v.issued == 1
    assert v.restore(res.text) == text


def test_partial_match_inside_a_larger_word_is_not_masked() -> None:
    v = Vault()
    policy = FakePolicy({"PERSON": "mask"})
    text = "Asha called AshaRao today."
    findings = [F("PERSON", 0, 4)]
    res = apply_policy(text, findings, policy, v)
    placeholders = re.findall(r"<TJ_PERSON_\d+_[0-9a-f]{6}>", res.text)
    assert len(placeholders) == 1
    assert "AshaRao" in res.text
    assert res.counts == {"PERSON": 1}
    assert res.masked_count == 1


def test_single_character_value_is_not_propagated() -> None:
    v = Vault()
    policy = FakePolicy({"PERSON": "mask"})
    text = "A B A"
    res = apply_policy(text, [F("PERSON", 0, 1)], policy, v)
    assert res.masked_count == 1
    assert res.counts == {"PERSON": 1}
    assert res.text.endswith(" B A")


def test_resolve_findings_includes_propagated_occurrences() -> None:
    policy = FakePolicy({"PERSON": "mask"})
    name = "Asha Rao"
    text = f"Name: {name}. {name} called."
    first = text.index(name)
    second = text.index(name, first + 1)
    effective = resolve_findings(
        text, [F("PERSON", first, first + len(name))], policy
    )
    assert [(f.entity_type, f.start, f.end, str(a)) for f, a in effective] == [
        ("PERSON", first, first + len(name), "mask"),
        ("PERSON", second, second + len(name), "mask"),
    ]


def test_collision_across_entity_types_is_deterministic() -> None:
    v = Vault()
    policy = FakePolicy({"IN_MOBILE": "mask", "PAN": "mask"})
    value = "9876543210"
    text = f"{value} {value} {value}"
    findings = [F("PAN", 0, 10), F("IN_MOBILE", 11, 21)]
    res = apply_policy(text, findings, policy, v)
    placeholders = re.findall(r"<TJ_[A-Z_]+_\d+_[0-9a-f]{6}>", res.text)
    assert len(placeholders) == 3
    assert placeholders[2] == placeholders[1]
    assert placeholders[2].startswith("<TJ_IN_MOBILE_")
    assert res.counts == {"PAN": 1, "IN_MOBILE": 2}
    assert v.restore(res.text) == text


def test_restore_with_report_handles_repeated_and_unmatched_placeholders() -> None:
    vault = Vault()
    pan = "ABCPE1234F"
    aadhaar = "8000 0000 0008"
    pan_token = vault._issue("PAN", pan)
    aadhaar_token = vault._issue("AADHAAR", aadhaar)
    altered = pan_token[:-7] + ("0" if pan_token[-7] != "0" else "1") + pan_token[-6:]
    raw = (
        f"{pan_token} {pan_token} {aadhaar_token} {altered} "
        "<TJ_PERSON_7_abcdef> <TJ_PAN_1_abc"
    )
    restored, warning = vault.restore_with_report(raw)
    assert restored == (
        f"{pan} {pan} {aadhaar} {altered} "
        "<TJ_PERSON_7_abcdef> <TJ_PAN_1_abc"
    )
    assert warning is not None
    assert warning["unrestored_count"] == 3
    assert warning["entity_types"] == {"PAN": 2, "PERSON": 1}
    assert "could not be restored" in warning["message"]
    dumped = repr(warning)
    for secret in (pan, aadhaar, pan_token, aadhaar_token, altered):
        assert secret not in dumped
    assert vault.restore_with_report(f"{pan_token} {aadhaar_token}")[1] is None
