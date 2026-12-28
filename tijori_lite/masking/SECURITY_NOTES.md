# Security Review Notes (P3: policy and masking)

Scope: `tijori_lite/policy/` and `tijori_lite/masking/`.
`ROLE.md` was not present in the repo root, so it could not be read.
This file contains no secret values.

## Issues found and fixed

1. **In-range finding could be dropped when `Finding.value` did not match the text**
   - Location: `tijori_lite/masking/engine.py:33` (`_is_valid_finding`), `tijori_lite/masking/engine.py:211`
   - Risk: a detector finding with valid offsets but a wrong or normalized `value` was
     silently skipped. The original sensitive span passed through unmasked.
   - Fix: offsets are now authoritative. `_is_valid_finding` validates only span shape
     and `entity_type`. Masking issues the placeholder from the real text slice
     (`text[f.start:f.end]`) so restore still returns the exact original text.
   - Regression test: `tests/masking/test_masking.py:327`

2. **Non-integer offsets could pass validation and then crash masking**
   - Location: `tijori_lite/masking/engine.py:33`
   - Risk: offsets were converted with `int()`, but slicing and sorting used the
     original values. Float or string offsets could raise `TypeError`, and booleans
     were accepted as integers.
   - Fix: `_is_real_int` accepts only real `int` values and rejects `bool`.
   - Regression test: `tests/masking/test_masking.py:344`

3. **Invalid `score` values could crash overlap resolution**
   - Location: `tijori_lite/masking/engine.py:44` (`_safe_score`)
   - Risk: `float(...)` on a non-numeric or `None` score raised during sorting.
   - Fix: invalid and non-finite scores become `0.0` before comparison.
   - Regression test: `tests/masking/test_masking.py:361`

4. **Cyclic or deeply nested YAML raised `RecursionError` instead of `PolicyError`**
   - Location: `tijori_lite/policy/loader.py:190`, `tijori_lite/policy/loader.py:199`,
     `tijori_lite/policy/loader.py:208`, `tijori_lite/policy/loader.py:217`
   - Risk: a malformed policy with a recursive alias key crashed the caller with an
     uncaught exception, and could also reach recursive key fingerprinting.
   - Fix: non-string key checks now run before duplicate-key fingerprinting. This
     rejects cyclic and complex keys first. `RecursionError` in YAML parsing and
     node checks is converted to a generic `PolicyError`.
   - Regression tests: `tests/policy/test_policy.py:513`,
     `tests/policy/test_policy.py:529`, `tests/policy/test_policy.py:544`

## Checked, no issue found

1. **Leak of matched values into messages or reprs**
   - `tijori_lite/masking/vault.py:75` and `:79`: `__repr__` and `__str__` show only
     the random nonce and the issued count.
   - `tijori_lite/masking/vault.py:83` and `:87`: pickle is blocked with a generic
     message.
   - Masking modules have no logging, `print`, f-string error messages, or assert
     messages that contain matched values.
   - Policy errors echo only file names and key names, never action values
     (`tijori_lite/policy/loader.py:47`, `:63`). Key names are part of the required
     error contract.
   - Tests use synthetic values only.
   - Regression test: `tests/masking/test_masking.py:411`

2. **Restore isolation and single-pass behavior**
   - `tijori_lite/masking/vault.py:54`: `restore` looks up each candidate in the
     in-memory dict and leaves unknown tokens unchanged. `re.sub` with a function
     is one left-to-right pass and does not rescan replacements, so there is no
     chain restoration.
   - Replacement text is returned literally, so regex backreferences are not expanded.
   - Regression test: `tests/masking/test_masking.py:404` (existing chain and
     foreign-nonce tests remain active).

3. **Offsets and Unicode**
   - Offsets are Python code-point indices; slicing and reverse-order replacement
     match the contract. Added coverage for emoji, combining characters, Devanagari
     and CRLF line endings.
   - Regression test: `tests/masking/test_masking.py:375`

4. **Regex backtracking**
   - `tijori_lite/masking/vault.py:11`: the placeholder regex has no nested
     unbounded quantifiers and showed linear timing on adversarial near-matches.
   - Regression test: `tests/masking/test_masking.py:424`

5. **Malformed policy acceptance**
   - Non-string keys, duplicate keys, complex/cyclic keys, merge keys, unknown
     top-level keys, unknown entity types, invalid actions, bad version and
     non-mapping `entities` are rejected as `PolicyError`.
   - Regression test: `tests/policy/test_policy.py:544`

## Checks run

- `python -m pytest tests/masking tests/policy -q` -> 103 passed
- `python -m ruff check tijori_lite/masking tijori_lite/policy tests/masking tests/policy` -> passed
