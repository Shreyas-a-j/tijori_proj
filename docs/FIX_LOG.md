# Tijori Lite integration fix log

Branch: `fix/integration`, created from `origin/main` (`6f1fa69`), because the
local `mini/tijori-lite` branch was still at the empty skeleton (`b3683fa`) and
no remote had a `mini/tijori-lite` branch. `origin/main` has the merged PRs #1,
#2 and #3 and the most complete code.

## Phase 0 — refs searched

Fetched: `origin` (main, pull refs 1-3), forks `Shweta-biradar-07`,
`Shreya-Hiremath`, `shashidharbkcs` (all branches). `gh` was logged in.

| Module | Owner | Best ref and commit | Merged into mini/tijori-lite |
|---|---|---|---|
| `tijori_lite/contracts.py` | P1 | `origin/main` `6f1fa69` (byte-identical to ROLE.md Section 2) | yes (on `main`) |
| `tijori_lite/detection/` | P2 | `origin/main` `6f1fa69` (PR #2, head `7671b14`) | yes (merged to `main`, no `mini/tijori-lite` remote branch) |
| `tijori_lite/policy/` | P3 | `origin/main` `6f1fa69` (PR #3, head `e2cd62b`) | yes |
| `tijori_lite/masking/` | P3 | `origin/main` `6f1fa69` (PR #3, head `e2cd62b`) | yes |
| `config/policy.yaml` | P3 | `origin/main` `6f1fa69` (PR #3) | yes |
| `tijori_lite/audit/` | P4 | `origin/main` `6f1fa69` (PR #1, head `9e10401`) | yes |
| `eval/`, `tests/audit/`, `tests/leak/`, Docker files, docs | P4 | `origin/main` `6f1fa69` (PR #1) | yes |
| `tijori_lite/{config,errors,auth,upstream,pipeline,app}.py` | P1 | **missing on every ref** (no commit on any branch, PR, tag or fork) | no |
| `mock_provider/` | P1 | **missing on every ref** | no |
| `tests/api/`, `tests/integration/`, `scripts/sdk_smoke.py` | P1 | **missing on every ref** | no |

`Shreya-Hiremath/feat/policy-masking` (`04c9104`) is an unmerged fork branch.
Its only commit is the policy/masking work that was merged through PR #3 into
`origin/main`; no newer unmerged code found. P2 and P4 fork branches match the
merged PR heads.

P1's own API/auth/pipeline/mock-provider code was never committed to any ref.
Those modules are implemented from the frozen contract in this branch and are
listed in Phase 2.

## Phase 1 — baseline (before changes)

Environment: fresh virtualenv `/tmp/tijori-venv`, Python 3.14.4,
`pip install -e ".[dev]"`.

- `ruff check .`: **failed** (1 error: `B007` unused loop variable `i` in
  `tests/masking/test_masking.py`).
- `python -m pytest -q`: **329 passed, 22 failed, 26 skipped**.
  - 22 failures: 21 from teammate tests that still use the old `Finding.value`
    field that is deliberately absent from frozen `contracts.py`, plus 1 eval
    test that asserts the stand-in `FakeDetector` is used now that P2 exists.
  - 26 skips: 24 from three old skipped P2 scaffold test files, 2 optional
    neural tests (`presidio_analyzer`/`gliner` not installed), plus the leak
    stack test that skips when the full stack is present.
- `pytest -q` (pytest executable, as CI runs): **collection error** because
  `eval` and `tests` are not on `sys.path`; needs `pythonpath = ["."]` in
  `[tool.pytest.ini_options]`.
- Imports: `tijori_lite.{detection,policy,masking,audit}` and `eval.run_eval`
  import. `tijori_lite.{app,pipeline,auth,config,upstream,errors}` and
  `mock_provider` do not exist yet.

| Module | What is broken | Verdict |
|---|---|---|
| `contracts.py` | None; matches Section 2 of ROLE.md | keep |
| `detection/` | Works and tests pass. Old skipped scaffold tests (`test_rules.py`, `test_patterns.py`, `test_validators.py`) assert nothing and are skipped. Verified: all 14 rule entity types detected, Verhoeff and GSTIN checksums correct, no matched text stored, errors become `DetectorError`. | keep, unskip placeholder tests |
| `policy/` | Works; rejects invalid files with `PolicyError`, does not echo action values. `config/policy.yaml` loads. | keep |
| `masking/` | Returns `blocked_types` as tuple, contract says `list[str]`. Matched values not stored. Tests use removed `Finding.value`. | fix (list type, contract-compatible tests) |
| `audit/` | Defines its own `AuditRecord`/re-exports instead of using frozen `contracts.AuditRecord`; schema and thread handling are correct (one connection, lock, `check_same_thread=False`). | fix (use contract `AuditRecord`/`Decision`) |
| `app.py`, `pipeline.py`, `auth.py`, `config.py`, `upstream.py`, `errors.py`, `mock_provider/` | Missing on all refs | implement from contract |
| `pyproject.toml` | Missing `pythonpath = ["."]`; needs `openai` in `dev` for `scripts/sdk_smoke.py`. | fix |
| `.gitignore` | Missing `config/keys.yaml`; leading BOM breaks first pattern. | fix |
| `config/README.md`, `README.md`, `docs/DEMO.md`, `.env.example`, Docker files | Describe a JSON `policy.json`/`keys.json` and a `/v1/mask` endpoint that do not exist; README has stale stand-in numbers and notes about missing modules. | fix docs and packaging |
| `eval/` | `REPORT.md` numbers come from `FakeDetector` because P2 was missing; `test_results_json_shape` asserts the stand-in. | fix test, regenerate report |
| `tests/leak/test_no_leaks.py` | Runs against an in-test stand-in stack, not the real modules. | fix to exercise real stack |
| `tests/detection/test_rules.py`, `test_patterns.py`, `test_validators.py` | Skipped placeholders that assert nothing. | fix (real assertions) |

## Phase 2 — fixes

- `tijori_lite/masking/engine.py`: return `blocked_types` as `list[str]` per frozen `MaskResult`; update masking tests to contract shape and to the frozen `Finding` (no `value` field).
- `tijori_lite/audit/log.py`: removed duplicate `AuditRecord`; use `contracts.AuditRecord` and `contracts.Decision` (re-exported for existing imports).
- `tests/detection/test_rules.py`, `test_patterns.py`, `test_validators.py`: replaced skipped placeholders with real assertions (no skips left).
- `tests/audit/test_eval_harness.py`: `test_results_json_shape` updated to expect the real `build_detector`, not the old stand-in `FakeDetector` (test was written before P2 merged).
- `tests/masking/test_masking.py`, `tests/masking/test_pipeline_shape.py`: removed `Finding(value=...)`; replaced tuple expectations for `blocked_types` with lists; fixed unused loop variable.
- `tests/leak/test_no_leaks.py`: construct contract `AuditRecord` with `ts`/`key_id`; replaced skipped stand-in guard with a real-stack presence test. (Leak scenarios there keep the scanner stand-in; full-stack leak checks are in acceptance test 9.)
- `pyproject.toml`: added `pythonpath = ["."]` for `pytest -q`; added `openai` to `dev`.
- `.gitignore`: removed BOM, added `config/keys.yaml`, `config/keys.json`, `data/`.
- `tijori_lite/errors.py`: new typed errors and OpenAI-style error bodies.
- `tijori_lite/config.py`: new env config with contract defaults and `TIJORI_UPSTREAM_TIMEOUT` (default 180 s).
- `tijori_lite/auth.py`: new YAML keys loader, constant-time hash comparison over every entry, Bearer parser, `genkey` CLI.
- `tijori_lite/upstream.py`: new async httpx client; appends `/v1/chat/completions`; empty key sends no Authorization header; maps failures to `UpstreamError`.
- `mock_provider/`: new FastAPI mock provider with `[mock] ` echo and `GET/DELETE /_received`.
- `tijori_lite/pipeline.py`: new pipeline with request allow-list, per-message detect/mask, one Vault per request, block/detector/upstream handling, restoration on `choices[].message.content`, one audit row per outcome.
- `tijori_lite/app.py`: new FastAPI app with `POST /v1/chat/completions`, `GET /healthz`, auth/size/schema order, non-localhost keys guard, startup policy load.
- `tests/api/test_api.py`: new API tests (auth, size, validation, unscanned fields, 502, startup rules, auth CLI).
- `tests/integration/test_acceptance.py`: new 10 acceptance tests against real modules and mock provider.
- `tests/conftest.py`: local mock-provider fixture and helpers.

### Test changes that were needed (reason recorded before change)

- `Finding.value` tests: frozen `contracts.py` deliberately has no value field (Section 2 of ROLE.md), so those tests could not run; they now test the same behaviour using offsets only.
- `blocked_types` tuple assertions: contract declares `list[str]`; expectations changed to lists.
- `test_results_json_shape`: asserted the stand-in detector; now asserts the real detector and no warnings.
- Acceptance 7 initially matched the first placeholder in the forwarded body, which is the foreign placeholder from request A; now checks all placeholders and requires a new one from request B.
- Acceptance 9 initially checked the successful restored response for absence of values; restoration is intended for the requester, so the check now covers logs, audit rows and error responses only.
