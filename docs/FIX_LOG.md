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

## Phase 4 — local model and SDK smoke

- `scripts/sdk_smoke.py` added (OpenAI SDK, base URL `http://localhost:8080/v1`, model `qwen2.5:3b`, synthetic PAN `ABCPE1234F`).
- `openai` added to `dev` dependencies in `pyproject.toml`.
- `TIJORI_UPSTREAM_TIMEOUT` added with default `180` s; empty `TIJORI_UPSTREAM_API_KEY` sends no `Authorization` header (tested).
- Ollama `0.40.24` installed; `qwen2.5:3b` (1.9 GB) present and `ollama pull qwen2.5:3b` succeeded.
- SDK smoke against mock provider: passed; mock received `<TJ_PAN_1_896613>` and reply restored the fake PAN.
- SDK smoke against Ollama `qwen2.5:3b`: passed; reply `'PAN ABCPE1234F'`, audit row decision `masked`, latency about 7.6 s for the request (about 9 s total command).

## Phase 5 — docs and packaging

- `SETUP.md` added: Linux and PowerShell steps, key generation, Ollama install/pull, every env var, start commands, sample request, mock mode, Docker Compose, common errors.
- `README.md` rewritten: what it does, flow, supported/unsupported, quick start link to SETUP.md, YAML policy example, tests, limitations. Removed stale "package missing" notes and stand-in numbers.
- `.env.example` updated to all TIJORI_* variables and defaults.
- `Dockerfile` and `docker-compose.yml` updated: copy `mock_provider`, use `policy.yaml` and `keys.yaml`, timeout 180, upstream real default without `/v1`.
- `config/README.md`, `docs/DEMO.md`, `scripts/demo.sh` updated to YAML policy/keys and `/v1/chat/completions`; removed stale `config/policy.example.json` (JSON example had no `version` and did not load).
- `scripts/demo.sh`, `SETUP.md` and `docs/DEMO.md` fixed: generate the keys file before `docker compose up`, because the proxy refuses to start on `0.0.0.0` without it.
- `eval/REPORT.md` and `eval/results.json` regenerated with the real rule detector on the 286-row synthetic corpus (all 210 gold spans matched; 0 detector errors).
- `LIMITATIONS.md` updated to describe the real detector and the 286-row synthetic corpus.

## Additions after the integration pass

- `tijori_lite/agentmail_adapter.py` and `tests/integration/test_agentmail_adapter.py` added: optional AgentMail inbox helper. Import has no side effects; inbound mail only becomes a `PendingReply` record; sends and replies need `approved=True`; untrusted events are rejected before their content is read. `agentmail` added to `pyproject.toml` dependencies and `AGENTMAIL_API_KEY` added to `.env.example`.
- `SETUP.md` and `.env.example` note that all setup credentials are free: local `genkey`, local Ollama, empty upstream key, and the AgentMail free plan (no credit card). `SETUP.md` has an optional AgentMail section.
- Chat page added at `GET /` (`tijori_lite/static/index.html`, served by `tijori_lite/app.py`) because the user asked for a UI. It is plain HTML and JavaScript with no external assets. It calls the same `POST /v1/chat/completions` endpoint, so auth, policy and audit are unchanged. The page itself needs no key to load. `tests/api/test_api.py::test_ui_page_is_served_without_a_key` covers it. `pyproject.toml` now includes the static file as package data for non-editable installs.

## Final status

- `ruff check .`: passed.
- `python -m pytest -q`: **431 passed, 2 skipped** (the 2 skips are the optional Presidio/GLiNER tests; extras are not installed).
- `tests/integration/test_acceptance.py`: all 10 acceptance tests pass against the real modules and the mock provider.
- Fresh clone of `fix/integration` in a new virtualenv: `SETUP.md` install, `genkey`, mock provider, proxy, `scripts/sdk_smoke.py` and audit CLI all succeeded (mock received a placeholder and reply restored the synthetic PAN).
- Ollama `qwen2.5:3b` smoke run succeeded on this machine.
- Docker: `docker build -t tijori-lite:local .` succeeded; `docker compose -p tijori_check up -d` ran the proxy and mock provider (healthz 200, no-key 401, masked request, placeholder seen by mock, audit rows, container runs as uid 10001); `bash scripts/demo.sh` succeeded from a clean state in 60 s.
- Not verified: Windows PowerShell commands, optional neural extras path.

### Test changes that were needed (reason recorded before change)

- `Finding.value` tests: frozen `contracts.py` deliberately has no value field (Section 2 of ROLE.md), so those tests could not run; they now test the same behaviour using offsets only.
- `blocked_types` tuple assertions: contract declares `list[str]`; expectations changed to lists.
- `test_results_json_shape`: asserted the stand-in detector; now asserts the real detector and no warnings.
- Acceptance 7 initially matched the first placeholder in the forwarded body, which is the foreign placeholder from request A; now checks all placeholders and requires a new one from request B.
- Acceptance 9 initially checked the successful restored response for absence of values; restoration is intended for the requester, so the check now covers logs, audit rows and error responses only.
