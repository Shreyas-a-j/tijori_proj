# Tijori Lite — Technical Overview

This document explains the implementation of Tijori Lite end to end: what it
does, which libraries it uses and where, how scanning and validation work, how
requests move through the gateway, and what the project does not cover. It
describes the code in this repository. Where a feature is optional, conditional
or absent, this document says so.

> **Examples.** Every identifier, key, name and document in this document is
> synthetic and written for illustration only. Never put real personal data,
> secrets or live keys in a test, issue or example.

---

## 1. Project overview and problem statement

### What Tijori Lite is

Tijori Lite is a small, self-hosted HTTP gateway. It exposes an
OpenAI-compatible endpoint, `POST /v1/chat/completions`, plus a browser
workspace app, document tools, masking helpers and a health endpoint. Its job
is narrow: before a request goes to a language model, it scans the text for a
fixed list of sensitive values, applies a YAML policy, and either masks or
blocks those values. Only allow-listed, masked request fields leave for the
provider. When the provider replies, the gateway restores the placeholders it
issued for that request. It writes one metadata-only audit row per outcome.

### Where it sits

```text
Application / browser / extension
              |
              v
      Tijori Lite gateway  (localhost)
       - auth, limits, validation
       - detection, policy, masking, vault
       - metadata-only audit
              |
              v
   Local Ollama / mock provider / online OpenAI-compatible provider
```

The gateway is between the caller and the model provider. It controls the
outbound request body: only `model`, masked `messages`, `temperature`,
`max_tokens` and `n=1` are forwarded. It also holds the placeholder-to-value
mapping in process memory for the duration of the request. It does not control
what the provider does after it receives the request, how long the provider
keeps data, or which model runs there.

### Intended scope

- Non-streaming, text-only `POST /v1/chat/completions` (the browser `/ui/chat`
  route does stream over SSE and restores placeholders incrementally).
- A fixed entity list defined in the frozen contract (`tijori_lite/contracts.py`)
  and a YAML policy with `mask`, `block` and `allow` actions.
- Local deployment on a single process with one SQLite audit file.
- A browser workspace app and a Chromium Manifest V3 side-panel extension.
- Optional local or online OpenAI-compatible providers.
- Optional document upload and OCR for PDF, DOC, DOCX, TXT, MD, JPG and PNG.

### Explicit non-goals

- It is not a legal compliance tool. It makes no claim about the DPDP Act, GDPR
  or any other rule, and it is not certified or audited.
- It does not claim to prevent all leaks. Any sensitive value that is not
  detected, is allowed by policy, or is written in a form the detector does not
  expect can reach the provider.
- It does not provide multi-tenancy, key rotation, rate limiting, encryption at
  rest, horizontal scaling, availability guarantees, retries, failover,
  tool-call inspection or prompt-injection detection.
- It does not cover images, audio, files or non-text parts in chat requests.
- It does not claim that the optional neural detector is measured or enabled by
  default.

---

## 2. Complete tech stack

### Backend

| Technology | Role in Tijori Lite | Where used |
|---|---|---|
| Python 3.11+ | Application language. Type hints and `from __future__ import annotations` are used throughout. | All Python modules; `requires-python = ">=3.11"` in `pyproject.toml`. |
| FastAPI | HTTP routing, request handling, error responses, static file serving, SSE responses. | `tijori_lite/app.py`. |
| Uvicorn | ASGI server started by the CLI and launcher. | `python -m tijori_lite.app`, `tijori-lite` launcher, Docker command. |
| Pydantic v2 | Declared dependency and part of the FastAPI stack. Tijori Lite validates request bodies with explicit Python checks in `pipeline.py`, not with Pydantic request models. | `pyproject.toml`; manual validation in `tijori_lite/pipeline.py`. |
| httpx | Async HTTP client for provider calls, provider model listing, and tests via mock transports. | `tijori_lite/upstream.py`, `tijori_lite/app.py` provider helpers. |
| Starlette (`run_in_threadpool`, `StreamingResponse`, `StaticFiles`) | Runs blocking UI/document work off the event loop and serves streaming responses and static files. | `tijori_lite/app.py`. |
| PyYAML | Parses the policy file and the keys file. Both use safe loaders. | `tijori_lite/policy/loader.py`, `tijori_lite/auth.py`. |
| Python `json` | Parses request bodies, decodes provider responses/SSE events, stores `entity_counts` in audit rows, encodes SSE events. | `app.py`, `pipeline.py`, `upstream.py`, `audit/log.py`. |
| SQLite (`sqlite3`) | Metadata-only audit log storage. | `tijori_lite/audit/log.py`. |
| `hashlib`, `hmac`, `secrets` | SHA-256 key hashing, constant-time key hash compare, random key generation, vault nonces, session IDs. | `tijori_lite/auth.py`, `tijori_lite/masking/vault.py`, `tijori_lite/ui_service.py`, `app.py`. |
| `base64`, `binascii`, `zipfile`, `xml.etree.ElementTree` | Base64 upload decoding, JWT header inspection, minimal DOCX read/write. | `documents.py`, `validators.py`, `app.py`. |
| `subprocess`, `tempfile`, `shutil`, `concurrent.futures` | Calls host OCR/conversion tools and runs multi-page PDF OCR with bounded workers. | `tijori_lite/documents.py`. |
| `argparse` | CLI for key generation and audit viewing. | `tijori_lite/auth.py`, `tijori_lite/audit/log.py`. |
| `logging` | Static diagnostics. Log statements use status codes, class names and counts, not request text. | `app.py`, `pipeline.py`, `upstream.py`, `ui_service.py`. |

### Detection libraries and standard-library modules

| Technology | Role |
|---|---|
| Python `re` | All rule patterns and document-field layout rules. |
| `datetime.date` | Validates DOB calendar values. |
| `base64` + `json` | Decode a JWT header and confirm it is a JSON object. |
| Optional `presidio-analyzer` | Optional `PERSON` backend, imported lazily only when requested. |
| Optional `gliner` | Optional `PERSON` backend using `urchade/gliner_medium-v2.1`, imported lazily. |
| Optional `presidio-anonymizer` | Declared in the `neural` extra; not imported by the current adapter code. |

### Policy and configuration

- YAML policy file at `TIJORI_POLICY_PATH` (default `config/policy.yaml`).
- Environment variables for runtime settings (see Section 19).
- YAML or JSON keys file with `{id, sha256}` entries (default
  `config/keys.yaml`).
- `tijori_lite/policy/loader.py` validates the policy schema, rejects unknown
  keys, duplicate keys, non-string keys and invalid actions.

### Browser workspace

- Plain HTML, CSS and JavaScript served from `tijori_lite/static/index.html`.
- No frontend framework, no CDN, no build step.
- IndexedDB (`tijori_lite_workspaces_v1`, store `workspaces`) stores workspace
  records: conversations, messages, masked documents, outputs, provider
  settings, masked-only tray and proof metadata.
- `localStorage` stores browser-wide preferences (theme, sidebar/proof UI state)
  and a fallback workspace record. `sessionStorage` keeps the raw client key and
  the online provider API key for the browser session.
- PWA manifest (`static/manifest.webmanifest`) and service worker (`static/sw.js`).
  The service worker caches only static shell assets under `/static/`; HTML and
  API routes always go to the local server.
- Bundled local fonts (Fraunces, Manrope, JetBrains Mono) and PNG icons.

### Extension

- Chromium Manifest V3 (`extension/manifest.json`), minimum Chrome 116 for the
  Side Panel API.
- Side panel UI: `sidepanel.html`, `sidepanel.css`, `sidepanel.js`.
- Service worker: `background.js`, which opens the side panel on action click and
  handles bridge messages from the ChatGPT content script.
- Content script: `chatgpt-bridge.js`, injected only on `https://chatgpt.com/*`
  and `https://chat.openai.com/*`.
- Storage: `chrome.storage.local` for the gateway URL, per-workspace provider
  settings and masked-only tray; `chrome.storage.session` for the client key,
  workspace id and online provider keys.
- Permissions: `storage`, `sidePanel`, `clipboardWrite`; host permissions
  `http://localhost/*` and `http://127.0.0.1/*`; optional `http://*/*`,
  `https://*/*` for custom gateways.
- Packaging script: `scripts/build_extension.py` validates the manifest and
  writes `dist/tijori-lite-extension-0.3.0.zip` with `manifest.json` at the zip
  root.

### Document and OCR tooling

| Tool / library | Role |
|---|---|
| Standard library `zipfile` + `xml.etree.ElementTree` | Read DOCX `word/document.xml` paragraphs and generate a minimal DOCX export. |
| `soffice` / `libreoffice` (host, optional) | Convert legacy `.doc` to text with a temporary headless profile, 60 s timeout. |
| `pdftotext` (host, required for PDF) | Extract layout text from PDFs. |
| `pdfinfo` (host, optional) | Read page count for per-page OCR decisions. |
| `pdftoppm` (host, optional) | Render PDF pages to PNG at 300 DPI for OCR. |
| `tesseract` (host, required for image OCR) | OCR with TXT and TSV output, PSM modes, OSD, language packs. |
| `ffmpeg` (host, optional) | Image preprocessing variants, rotation and deskew filters. |
| `ThreadPoolExecutor` | Parallel page OCR, capped at `min(len(pages), min(4, cpu_count))`. |

### Testing, linting, packaging, Docker and demo tooling

| Tool | Role |
|---|---|
| pytest, pytest-asyncio, pytest-cov | Test runner; `asyncio_mode = "auto"`, `testpaths = ["tests"]`, `pythonpath = ["."]`. |
| ruff | Lint with rules `E4, E7, E9, F, I, B`, line length 100, target Python 3.11. |
| setuptools | Build backend; includes `tijori_lite*` and `mock_provider*` packages and static package data. |
| Console script `tijori-lite` | Points to `tijori_lite.launcher:main`. |
| `scripts/build_extension.py` | Builds the extension zip. |
| `scripts/sdk_smoke.py` | Smoke test with the OpenAI Python SDK. |
| `mock_provider/` | FastAPI mock OpenAI-compatible provider reused by tests, demos and local runs. |
| Docker / Compose | `Dockerfile`, `docker-compose.yml`, `.dockerignore`. Compose runs the gateway and mock provider; a keys file is needed for non-localhost binds. |
| `docs/`, `eval/` | Usage/demo/extension docs, flowcharts, report assets, evaluation harness and results. |

### Optional neural dependencies

`pyproject.toml` defines a `neural` extra: `presidio-analyzer`,
`presidio-anonymizer`, `gliner`. The default install does not include them.
`tijori_lite/detection/__init__.py` returns `RuleDetector` when `neural=False`
and does not import the neural module's heavy dependencies unless a neural
detector is built. With `TIJORI_NEURAL=1`, the app builds a `CompositeDetector`
of the rule detector plus the Presidio backend (or GLiNER via
`build_neural_detector(prefer="gliner")`). Missing extras or model failures
raise `DetectorError`; there is no silent fallback to rules.

---

## 3. Repository and module map

| Module / directory | Responsibility | Key files |
|---|---|---|
| `tijori_lite/contracts.py` | Frozen shared contract: entity types, actions, decisions, `Finding`, `MaskResult`, `AuditRecord`, detector/policy protocols. No matched text field exists on `Finding`. | `contracts.py` |
| `tijori_lite/config.py` | Load and validate `TIJORI_*` environment variables. | `config.py` |
| `tijori_lite/errors.py` | Typed errors and OpenAI-style JSON error responses. | `errors.py` |
| `tijori_lite/auth.py` | Key generation, hashing, YAML/JSON key loading, constant-time verification, bearer parsing, `genkey` CLI. | `auth.py` |
| `tijori_lite/launcher.py` | One-command launcher: pick a free port, set env, open browser app, start Uvicorn. | `launcher.py` |
| `tijori_lite/pipeline.py` | Request normalization, per-message detect/policy/mask, provider call, restore, audit; also the browser SSE stream path. | `pipeline.py` |
| `tijori_lite/upstream.py` | Async OpenAI-compatible client, non-streaming and streaming parsing, safe timeout/error mapping. | `upstream.py` |
| `tijori_lite/app.py` | FastAPI app factory, lifespan startup checks, all API/UI routes, provider detection and model listing, error handler. | `app.py` |
| `tijori_lite/detection/` | Rule detector, regex patterns, structural validators, document fields, optional neural adapter. | `rules.py`, `patterns.py`, `validators.py`, `document_fields.py`, `neural.py`, `__init__.py` |
| `tijori_lite/policy/` | YAML policy loader/validator and immutable `Policy` object. | `loader.py` |
| `tijori_lite/masking/` | Overlap resolution, policy application, placeholder vault, stream restorer. | `engine.py`, `vault.py` |
| `tijori_lite/audit/` | Thread-safe SQLite metadata-only audit log and CLI viewer. | `log.py`, `__main__.py` |
| `tijori_lite/ui_service.py` | Browser helpers: mask sessions, preflight, scope metadata, document processing, context budgeting, export, audit writes. | `ui_service.py` |
| `tijori_lite/documents.py` | File validation by extension, text extraction, PDF/image OCR, DOC conversion, minimal DOCX builder. | `documents.py` |
| `tijori_lite/static/` | Browser workspace app, manifest, service worker, fonts, icons. | `index.html`, `sw.js`, `manifest.webmanifest` |
| `tijori_lite/agentmail_adapter.py` | Optional AgentMail inbox helper, separate from proxy routes. Inbound mail becomes a pending reply; send/reply require `approved=True`. | `agentmail_adapter.py` |
| `mock_provider/` | Mock OpenAI/Ollama-compatible provider; records received request bodies in memory for inspection. | `__init__.py`, `__main__.py` |
| `extension/` | Manifest V3 side panel and ChatGPT composer bridge. | `manifest.json`, `background.js`, `sidepanel.js`, `chatgpt-bridge.js` |
| `config/` | Default policy and runtime key files (keys file is gitignored). | `policy.yaml` |
| `scripts/` | Extension packaging, SDK smoke test and helper scripts. | `build_extension.py`, `sdk_smoke.py` |
| `eval/` | Detector evaluation harness, metrics, shipped report and JSON results. | `run_eval.py`, `metrics.py`, `REPORT.md`, `results.json` |
| `tests/` | API, detection, policy, masking, audit, leak/canary, UI, integration/acceptance tests and synthetic fixtures. | `tests/**` |
| `docs/` | Usage, extension, flowcharts, demo, fix log, technical and report assets. | `USAGE.md`, `EXTENSION.md`, `FLOWCHARTS.md`, `DEMO.md`, `report-assets/` |
| `data/` | Runtime audit database directory (created on demand). | `data/audit.db` at runtime |
| `dist/` | Built extension zip. | `tijori-lite-extension-0.3.0.zip` |

---

## 4. System architecture

### Components and trust boundaries

**Caller side (browser / extension / API client).** The browser app and
extension hold a raw client key in session storage for the tab/browser session.
Workspace records (conversations, document text, outputs, masked tray) are
stored locally in IndexedDB or `chrome.storage.local`. The gateway does not store
workspace data.

**Local gateway boundary.** The FastAPI process enforces auth, body limits,
request validation, detection, policy, masking and audit. It holds the raw
client key hashes, policy and audit database. On localhost without a keys file,
auth is disabled and a warning is logged. On a non-localhost bind, a missing or
empty keys file stops startup.

**In-memory vault.** Each `/v1/chat/completions` and `/ui/chat` request creates
one `Vault`. It holds placeholders and their original values in process memory
only and is dropped with the request. `/ui/mask` also creates a short-lived
key-bound session vault (10-minute TTL, 256-session cap) so `/ui/restore` can
restore the same key's placeholders. Nothing in either vault is audited or
written to disk.

**SQLite audit.** One database file (`TIJORI_AUDIT_DB`) with one table. Columns
are `id`, `ts`, `key_id`, `entity_counts`, `decision`, `latency_ms`. No request
or reply text is stored.

**Providers.** A local Ollama-compatible endpoint (`http://localhost:11434` by
default in the browser provider form) or an online OpenAI-compatible endpoint
(OpenAI, OpenRouter, Groq, xAI or a custom base URL). The server-side default
provider comes from `TIJORI_UPSTREAM_URL` and `TIJORI_UPSTREAM_API_KEY`; the
browser app and extension can send a per-request `provider` object, and the
gateway builds a provider client for that request.

**Mock provider.** `mock_provider` is an in-process or local FastAPI app used
by tests and demos. It records the raw HTTP request body bytes it receives in
memory (`GET /_received`, `DELETE /_received`) and echoes `[mock] ` plus the
last user message, with optional SSE chunks. This lets tests assert that the
provider never received original values.

### Architecture diagram (A)

```mermaid
flowchart LR
  subgraph Caller["Caller side - browser or client machine"]
    Web["Web workspace app"]
    Ext["Chromium side panel"]
    API["API client"]
  end

  subgraph Gateway["Local Tijori Lite process"]
    App["FastAPI routes and validation"]
    Detect["Detector: rules + optional neural"]
    Policy["YAML policy"]
    Vault["In-memory vault per request or session"]
    Audit["SQLite metadata-only audit"]
    Keys["Hashed keys file"]
  end

  subgraph Models["Provider side"]
    Local["Local Ollama or mock provider"]
    Online["Online OpenAI-compatible provider"]
  end

  Web -->|"masked UI request"| App
  Ext -->|"masked UI request"| App
  API -->|"OpenAI-compatible request"| App
  App --> Keys
  App --> Detect
  Detect --> Policy
  Policy --> Vault
  App --> Audit
  App -->|"masked allow-listed payload"| Local
  App -->|"masked allow-listed payload"| Online
  Local -->|"reply with placeholders"| App
  Online -->|"reply with placeholders"| App
  Vault -->|"restore issued placeholders"| App
```

### Request/response sequence diagram (J)

```mermaid
sequenceDiagram
  participant C as Client
  participant G as Gateway
  participant D as Detector
  participant P as Policy
  participant V as Vault
  participant O as Online provider
  participant L as Local provider
  participant A as Audit

  C->>G: POST /v1/chat/completions with bearer key
  G->>G: Auth, body size, JSON parse
  G->>D: detect per message text
  D-->>G: findings: type, offsets, score
  G->>P: resolve action per entity
  P-->>G: mask, block or allow
  alt Policy block
    G->>A: write blocked row
    G-->>C: 422 with entity types only
  else Online provider request
    G->>V: issue placeholders and apply mask
    G->>O: POST masked allow-listed payload with provider key
    O-->>G: reply with placeholders
    G->>V: restore issued placeholders one pass
    G->>A: write masked or allowed row
    G-->>C: reply with raw and restored trace
  else Local provider request
    G->>V: issue placeholders and apply mask
    G->>L: POST masked payload with keep_alive to localhost
    L-->>G: reply with placeholders
    G->>V: restore issued placeholders one pass
    G->>A: write masked or allowed row
    G-->>C: reply with raw and restored trace
  end
```

---

## 5. Detection algorithms and search mechanism

### Message parsing and normalization before detection

- The request body must be a JSON object. `normalize_chat_request()` validates
  the supported subset (Section 7) and produces a normalized object with
  `model` and `messages`.
- Each message has `role` in `system`, `user`, `assistant`. `content` may be a
  string or a non-empty list of `{"type": "text", "text": "..."}` objects. For
  part lists, the text parts are joined with `"\n"`.
- The pipeline calls the detector once per message, not once over the joined
  conversation. Findings for a message are offsets into that message's
  normalized content string. UI trace entries record `message_index`, `role`,
  `entity_type`, `start`, `end` and `action`.
- No case folding or Unicode normalization is applied to the request text before
  detection. Patterns use case-insensitive matching where noted, and PAN/UPI
  validators normalize their candidates. Document prose detection translates
  curly apostrophes and non-breaking spaces for matching in a few places.
- The rule detector enforces `MAX_INPUT_LEN = 1,048,576` characters per call.
  Anything larger raises `DetectorError` and the request fails closed.

### Regex search mechanics

- Patterns live in `tijori_lite/detection/patterns.py`. They are compiled once at
  import time into `PATTERNS`.
- `RuleDetector.detect()` loops over the 14 patterned entity types and calls
  `pattern.finditer(text)`. It records `match.start()` and `match.end()` (half-open
  character offsets) and never stores `match.group(0)` in a `Finding`.
- Anchors and boundaries are written as lookarounds so matches can sit inside
  prose, JSON or code without consuming surrounding characters:
  - `(?<!\d)` / `(?!\d)` stop partial digits from matching inside longer numbers.
  - `(?<![A-Za-z0-9])` / `(?![A-Za-z0-9])` keep identifiers from matching inside
    alphanumeric runs; variants add `_`, `/+=`, `.` or `_-` for specific token
    shapes.
  - PAN and Aadhaar allow small separators inside the value (spaces, hyphens,
    tabs, or line breaks for Aadhaar) while the validator checks the compact
    form. Offsets still cover the full rendered span.
- Compiler flags: UPI_ID is compiled with `re.IGNORECASE`; PEM_PRIVATE_KEY uses
  `re.DOTALL` with a named label group and falls back to matching from the
  BEGIN line to the end of text when no END line is found. Most other patterns
  are case-sensitive.
- A candidate is emitted only if `end > start`, the validators table has no
  validator or the validator returns `True`, and any required context keyword is
  present.
- `AWS_SECRET_KEY` is the only patterned entity with a context keyword rule:
  one of `aws_secret_access_key`, `secret_access_key`, `aws_secret` must appear
  within 80 characters before or after the candidate (case-insensitive window).
- After patterned findings, `document_fields.detect_labeled_fields(text)` adds
  document-field findings. All findings are sorted by
  `(start, end, entity_type)`. Overlaps are allowed here; the masking engine
  resolves them.
- Any unexpected exception becomes `DetectorError("rule detection failed")` with
  no input text. `RuleDetector` is also a valid `Detector` implementation for the
  frozen protocol.

### Pattern discovery, candidates, spans and offsets

- Regex discovery is passive: the detector scans the supplied text; it does not
  generate variations of the sensitive value.
- Candidate extraction is `match.group(0)`. The candidate goes to the relevant
  validator and is discarded. Only its offsets survive into `Finding`.
- Scoring: rule findings use the default `score=1.0` and `source="rules"`.
  Neural findings carry a backend score and source `presidio` or `gliner`.
- Offsets are Python string indices into the exact message string passed to the
  detector. The masking engine validates `0 <= start < end <= len(text)` before
  using them.

### Checksum and structural post-validation

- Candidate confirmation happens inside `RuleDetector.detect()` before a
  `Finding` is appended.
- A regex candidate that fails its validator is dropped. It is not masked, not
  counted, not audited and not treated as a valid detection for that entity. If
  another detector type matches the same span independently, that separate
  finding can still survive.
- Validators are pure functions in `tijori_lite/detection/validators.py`. They
  never raise on bad input and never log values. Details are in Section 6.

### Overlap resolution and deduplication

Overlap resolution lives in `tijori_lite/masking/engine.py`, not in the detector.

1. `resolve_findings()` drops invalid findings (non-integer offsets, negative,
   `start >= end`, `end > len(text)`, missing entity type).
2. It attaches `policy.action_for(entity_type)` to each valid finding.
3. `_resolve_overlaps()` groups findings into clusters where intervals touch or
   overlap (`next.start < cluster_end`). Inside a cluster it repeatedly picks the
   best remaining finding and drops every remaining finding that overlaps it.
   Ranking order: strictest action (`block` 3 > `mask` 2 > `allow` 1), then longer
   span, then higher score, then earlier start, then earlier end. Findings that
   do not overlap the winner are kept and considered again.
4. The kept findings are sorted by `(start, end)`.
5. If any kept finding is `block`, propagation is skipped.
6. Otherwise `_propagate_masked_values()` finds exact, case-sensitive repeats of
   values whose resolved action is `mask`. Values shorter than two characters or
   only whitespace are skipped. Repeated matches already covered by a kept span
   are skipped. The repeat pattern is built from longest value to shortest,
   escaped, with word-boundary guards when the first or last character is
   alphanumeric or `_`. Derived findings inherit the type, score, source and
   action of the source finding, and overlap resolution runs again.
7. Final `apply_policy()` counts every kept finding by entity type, including
   `allow` findings. If any finding is `block`, the result has `text=""`,
   `blocked=True`, `blocked_types` sorted and `masked_count=0`.

This makes ordering deterministic for equal inputs.

### Entity type labeling

Entity types are fixed strings from `ENTITY_TYPES` in `contracts.py`. Labeling
comes from which pattern or document rule emitted the finding. The detector
never invents an entity type outside the contract. A policy lookup for an
unknown entity type raises `PolicyError` instead of silently defaulting.

### Document-field detection

`tijori_lite/detection/document_fields.py` handles `PERSON`, `ADDRESS`, `DOB` and
`GENDER`. These fields do not have reliable standalone syntax, so detection is
anchored to labels, document layout and conservative prose cues.

**Labels.** `_LABELS` maps each entity type to a list of English and Hindi
labels (case-insensitive, whitespace-collapsed). Examples: `name`, `full name`,
`father's name`, `father / guardian name`, `mother's name`, `spouse name`,
`name of applicant`, `s/o`, `नाम`, `पिता का नाम`; address labels such as
`address`, `residential address`, `address line 1`, `पता`; DOB labels such as
`date of birth`, `dob`, `birth year`, `born on`, `जन्म तिथि`; gender labels such as
`gender`, `sex`, `m/f`, `लिंग`. Labels are sorted longest first so a longer label
wins over a prefix.

**Same-line versus next-line values.** `_LABEL_RE` anchors at line start with an
optional list marker (`1.`, `-`, `*`, `•`). A label is accepted when the next
character is not alphanumeric or `_`. `_delimiter_selection()` then classifies
the remainder:

- Empty remainder: the value is expected on the next non-empty line.
- Optional format hint in parentheses, such as `(dd/mm/yyyy)` or `(date format)`,
  is skipped (up to 32 chars).
- A separator `:`, `：`, `-`, `–`, `—`, `.` or `=` is skipped; following spaces are
  skipped; an empty value moves to the next line.
- Without punctuation, a same-line value is accepted when there are at least two
  leading spaces or a tab, or the value starts with a non-lowercase character.
  `allow_lowercase` is enabled for `PERSON` and `GENDER`. A leading `is`,
  `was` or `are` before a name or gender is skipped.
- Otherwise the label is treated as prose and ignored.

**Label-only lines.** If the label has no same-line value, the next non-empty
line is used unless it is itself a label line.

**PERSON.** The value is cut at field boundaries (tab, `|`, `;`, `,`, or a
space run before a known field label) and at prose boundaries (`and`, `&`,
period at a space/end). Values must be 1 to 6 `_NAME_WORD` tokens (Unicode
letters plus `.'’-`), at most 80 characters, and must not contain non-name
tokens. Digits are excluded from name words.

**DOB.** `_DOB_VALUE_RE` accepts numeric date forms (`dd/mm/yyyy`, `dd-mm-yy`,
`yyyy-mm-dd`, etc.), month-name forms, and a four-digit year. `_valid_dob()`
validates with `datetime.date`: numeric day/month can be either order; year may
be two digits (30–99 becomes 1900+, 00–29 becomes 2000+), restricted to
1900–2100. Impossible dates such as 31 February are rejected.

**GENDER.** Accepts `male`, `female`, `transgender`, `other`, or the single
letters `m`, `f`, `t`, `o`, case-insensitive, as a whole token. Single letters
are used only after an explicit label.

**ADDRESS.** The first-line value is bounded by tab/`|`, must be 3–600 chars,
must contain an alphanumeric character and must not itself look like a label.
It may continue up to five following non-empty lines unless a line is a label,
an address stop line (for example `Government of India`, `Aadhaar`, `PAN`,
`Signature`, `Photo`), or a standalone gender token. The span includes newlines
between included lines.

**ID-card layout rules.** If `_DOCUMENT_HINT_RE` finds a document hint anywhere
in the text (Aadhaar/UIDAI/आधार, PAN card, Income Tax Department, Government of
India, election commission/voter/EPIC, passport, driving licence, ration card,
bank passbook, an Aadhaar-shaped token or a PAN-shaped token):

- Any line consisting only of `male`, `female` or `transgender` becomes `GENDER`.
- A line that looks like a name (1–5 words, no digits, no label, valid person
  tokens, ≤60 chars) becomes `PERSON` when the next non-empty line starts with
  DOB/gender/Aadhaar/PAN/father/mother/spouse/address/S-O/D-O/W-O, is a gender
  token, or contains an Aadhaar/PAN-shaped token.

**Deduplication.** Document findings are deduplicated by `(entity_type, start,
end)` and sorted by `(start, end, entity_type)`.

### Free-prose PERSON detection

`_detect_prose_person_spans()` runs after labelled/layout detection and adds
free-prose `PERSON` findings. It works on a translated copy (curly apostrophes
to `'`, NBSP to space) and maps offsets back to the original string.

**1. Repeat seeding.** Multi-word `PERSON` findings already found by labels are
added to a local normalized-name set so repeated mentions in the same message
can be found later. Names found by prose rules also seed repeats.

**2. `<Name> is a Person/human`.** Searches for ` is a person` or ` is a human`
(case-insensitive, word-bounded). It looks back up to 80 chars on the same line
for a name-like tail, then validates with capitalized tokens, up to four words
and single words allowed. This handles captions such as
`Synthetic Example is a human.`

**3. `<Name> is my name`.** Searches for the literal anchor ` is my name`, looks
back up to 80 chars on the same line, trims leading stopwords/greetings, and
validates with `require_capitalized=False` and single words allowed (so lowercase
or ALL CAPS variants work in this explicit self-identification form).

**4. Prefix cues.** Matches `i am`, `i'm` (with optional space), `call me` and
`this is` at a word boundary, case-insensitive. It takes the text after the cue
on the same line up to a boundary (`_PROSE_END_RE`: punctuation, tab, sentence
period, or conjunctions/verbs such as `and`, `from`, `who`, `living`, `working`,
`is`, `was`, etc.). The candidate must be 1–3 capitalized tokens (initials
allowed). This is the main `I am <Name>` path.

**5. Capitalized multi-word name runs.** `_GENERAL_PROSE_NAME_RE` finds runs of
2–5 capitalized/initial tokens (each token starts with an uppercase letter,
supports `.'’-` joiners and a trailing period). Capitalization must be Title
Case, ALL CAPS or initials; lowercase words fail. Each run is split on tokens
that are in `_PROSE_STOPWORDS` or `_NON_NAME_TOKENS`, unless the token is an
initial. Each remaining run is validated with capitalized tokens, up to four
name words (initials do not count toward that limit) and 2–5 raw tokens.

**Stopwords and validity checks.** `_PROSE_STOPWORDS` is a large conservative
list covering pronouns, auxiliaries, conjunctions, prepositions, common verbs
and adjectives, greetings, generic roles (`user`, `admin`, `student`,
`employee`), common UI/test words (`test`, `demo`, `sample`, `error`, `request`,
`gateway`, `model`, `chat`, `proof`) and many frequent English words.
`_NON_NAME_TOKENS` covers government/card/address/identifier words and Hindi
counterparts. `_valid_prose_person()` checks:

- length 3–60 characters; only `_NAME_WORD` tokens; 1–5 raw tokens;
- at least one non-initial token;
- no token in the stopword/non-name sets (initials are exempt);
- if `require_capitalized`, every token's first character is uppercase;
- maximum four non-initial words when four- or five-token names are allowed;
- at least two words unless `allow_single` is set.

**Overlap suppression.** Every new span is stripped of whitespace and trailing
punctuation; zero-length spans and spans overlapping any already seen span are
rejected. Existing labelled `PERSON` spans and earlier prose spans are in the
seen set, so the prose pass does not duplicate or nest on labelled names.

**False-positive protections.** Small cue list; boundary cut before verbs and
prepositions; stopword splitting; minimum length; requirement for capitalized
tokens in the general path; no digits in name words; rejection of generic
capitalized phrases whose words are in the stopword list; and no repeat matching
for single-word names.

**6. Repeats.** Any multi-word name found in steps 1–5 is searched again
case-insensitively with token boundaries. Matches overlapping an existing span
are skipped; new matches are recorded. Single-word names are not repeated.

**Known limits.** Single-word names without an explicit cue (`I am`, `call me`,
`this is`, `is my name`, `is a Person`) are not found in general prose.
Capitalized phrases whose words are not stopwords can be false positives (for
example a product or place name). Names containing stopwords are missed. Names
in non-Latin scripts outside the explicit Hindi labels are not found by the
prose path unless they fit the Unicode name-word regex and capitalization check
(the capitalization check looks at `str.isupper`, which works for cased scripts
but not for scripts without case). Unlabelled addresses, DOB and gender in free
prose are not detected.

### Optional neural path

`build_detector(neural=True)` returns
`CompositeDetector(RuleDetector(), NeuralDetector(prefer="presidio"))`.
`NeuralDetector` lazily constructs either the Presidio analyzer
(`AnalyzerEngine().analyze(text, language="en", entities=["PERSON"])`) or GLiNER
(`GLiNER.from_pretrained("urchade/gliner_medium-v2.1").predict_entities(text,
["person"])`). Both adapters emit only `PERSON` findings with backend scores and
source labels. The composite concatenates findings, drops empty spans and sorts
by `(start, end, entity_type, source)`; overlaps are left to the policy layer.

The neural path can add `PERSON` findings that the rule/layout path misses
(for example names in free prose without labels or capitalized cues). It is not
the default: `TIJORI_NEURAL=0` builds rules only. It is not evaluated in
`eval/REPORT.md`, and the two tests that instantiate the real Presidio/GLiNER
extras are skipped when those packages are absent. Missing extras raise
`DetectorError` at build time, so enabling `TIJORI_NEURAL=1` without installing
them stops startup.

### Supported entity types

All examples below are synthetic. "Default action" is the shipped
`config/policy.yaml` action.

| Entity type | Synthetic example | Pattern / structure | Validation step | Default action | Known limits |
|---|---|---|---|---|---|
| `AADHAAR` | `2345 6789 0123` (must pass Verhoeff; this particular 12-digit string is illustrative and may not pass) | 12 digits starting 2–9, optional 0–6 space/tab/NBSP/hyphen/en dash/em dash/CR/LF separators between groups; digit lookarounds prevent partial matches | `aadhaar_valid`: strip separators, require 12 ASCII digits, first digit 2–9, Verhoeff checksum 0 | mask | A near-miss 12-digit number that fails Verhoeff is not detected; a non-Aadhaar number that passes Verhoeff can be masked. VID and masked Aadhaar forms are not covered. |
| `PAN` | `ABCPE1234F` | 5 letters + 4 digits + 1 letter, optional up to two spaces/tabs/NBSP/hyphens between groups, alphanumeric lookarounds | `pan_valid`: remove separators/uppercase; regex `[A-Z]{5}[0-9]{4}[A-Z]`; 4th character must be in `ABCFGHLJPTK` | mask | Some entity-code letters may be rejected on real-world PANs outside that set; lowercase candidates pass after uppercasing. |
| `GSTIN` | `27ABCPE1234F1Z5` (illustrative shape; checksum must match) | 15 chars: 2 digits, 5 letters, 4 digits, 1 letter, entity char, `Z`, check char; uppercase alphanumeric lookarounds | `gstin_valid`: state code 01–38, 97 or 99; embedded `s[2:12]` passes `pan_valid`; entity char in `1-9A-Z`; 13th char `Z`; mod-36 check char equals computed check | mask | Only uppercase; lowercase GSTIN is not matched; requires a valid embedded PAN entity code. |
| `IFSC` | `ABCD0123456` (not a real bank code) | `[A-Z]{4}0[A-Z0-9]{6}`, alphanumeric lookarounds | `ifsc_valid`: exact full regex | mask | Structural only. There is no bank-directory check, so any matching shape is detected. |
| `UPI_ID` | `demo.user@okaxis` | Local part 2–64 of letters/digits/`.`/`_`/`-`, then `@`, then one of 28 PSP handles in `DEFAULT_UPI_PROVIDERS`; negative lookarounds and IGNORECASE | `upi_valid`: exactly one `@`; local regex; no leading/trailing `.` and no `..`; provider lowercased in allow-list | mask | Only listed PSP handles. A new or unlisted handle is not detected. `@` inside emails is separated by the prefix lookbehind and the email validator. |
| `IN_MOBILE` | `+91 98765 43210` | Optional `+`/`+91`/`91 `/`0`, then 10 digits starting 6–9 with optional space/hyphen between the 5+5 groups; digit lookarounds | `in_mobile_valid`: strip spaces/hyphens/plus, drop 91 or leading 0 prefix, require 10 ASCII digits and first digit 6–9 | mask | Non-Indian numbers are out of scope. A 10-digit number in another context can be masked. Split or obfuscated numbers can be missed. |
| `EMAIL` | `demo.user@example.test` | Local chars `A-Za-z0-9._%+-`, domain labels, dot, TLD of 2+ letters; lookarounds | `email_valid`: full regex; local part ≤64; no leading/trailing `.` or `..` | allow | Allowed by default. Policy can change it to mask. Not a full RFC 5322 parser. |
| `AWS_ACCESS_KEY` | `AKIA` + synthetic 16 chars | Prefix `AKIA`, `ASIA`, `AGPA`, `AIDA`, `AROA`, `ANPA` or `ANVA` + 16 uppercase alphanumerics; lookarounds | None beyond pattern | block | Only those prefixes; other access key formats are missed. |
| `AWS_SECRET_KEY` | synthetic 40-char base64-like value near the words `aws_secret_access_key` | 40 chars of `[A-Za-z0-9/+=]` with surrounding lookbehind/lookahead | Context keyword must be within 80 chars before/after: `aws_secret_access_key`, `secret_access_key` or `aws_secret` (case-insensitive) | block | A secret without nearby context text is not detected. A random 40-char token near that context can be a false positive. |
| `GITHUB_TOKEN` | `ghp_` + synthetic 36 chars (or `github_pat_` + 82) | `gh[pousr]_[A-Za-z0-9]{36}` or `github_pat_[A-Za-z0-9_]{82}`; lookarounds | None beyond pattern | block | Only these formats; older tokens or fine-grained tokens with other shapes are missed. |
| `OPENAI_KEY` | `sk-` + synthetic 30 chars | `sk-` not followed by `ant-`, optional `proj-`, then 20–200 `[A-Za-z0-9_-]`; lookarounds | None beyond pattern | block | Loose shape can match other `sk-` strings of the right length; test with synthetic values only. |
| `ANTHROPIC_KEY` | `sk-ant-` + synthetic 30 chars | `sk-ant-` + 20–200 `[A-Za-z0-9_-]`; lookarounds | None beyond pattern | block | Only `sk-ant-` prefix. |
| `JWT` | `eyJ` + synthetic base64 header + `.` + payload + `.` + signature | Starts `eyJ`, three dot-separated base64url-like segments; lookarounds stop embedded/dotted tokens | `jwt_valid`: 3 non-empty parts; header starts `eyJ`; base64url decode header (with padding); JSON parse; must be a dict | mask | Only header shape is validated; signature is not verified. A JWT-like string with a non-JSON header is rejected. |
| `PEM_PRIVATE_KEY` | `-----BEGIN PRIVATE KEY-----\nMIIFAKE...\n-----END PRIVATE KEY-----` | `-----BEGIN <label>PRIVATE KEY-----`, then matching `-----END <label>PRIVATE KEY-----` or rest of text (`re.DOTALL`); label allows uppercase letters, digits and spaces | None beyond pattern | block | Unlabelled key material or other PEM types without `PRIVATE KEY` in the header are not matched. |
| `PERSON` | `Name: Synthetic Example`, `I am Synthetic Example`, `Synthetic Example is my name`, `Synthetic Example is a human.` | Document labels, next-line values, ID-card layout, cue phrases, `<Name> is my name`, `<Name> is a Person/human`, capitalized 2–5 token runs split on stopwords, repeats | Name regex, token count, stopword/non-name checks, capitalization, overlap checks | mask | Free-prose single-word names need a cue; lowercase names outside explicit cue phrases are missed; capitalized non-name phrases can be false positives; unlabelled names in documents without a card layout can be missed. Optional neural path not measured. |
| `ADDRESS` | `Address: 12 Synthetic Lane, Demo Nagar` | Explicit address label, optional next-line value, continuation up to 5 lines; stop lines and label lines end the span | 3–600 chars, alphanumeric required, not a label, stop-line checks | mask | Unlabelled addresses in free prose are not detected. Multi-column layouts without tabs/pipes can mix fields. |
| `DOB` | `Date of Birth: 15/08/1990` (synthetic) | Explicit DOB label (or format hint) plus date or year pattern | `_valid_dob`: numeric/ISO/month-name/year forms checked with `datetime.date`, year 1900–2100 | mask | Unlabelled DOB in free prose is not detected. Ambiguous day/month is accepted in either order. |
| `GENDER` | `Gender: Female` or `M` | Explicit gender label; `male`, `female`, `transgender`, `other`, `m`, `f`, `t`, `o`; standalone gender line in document context | Whole-token regex; single letters only after a label | mask | Free-prose gender words are not detected without labels or document context. |

---

## 6. Checksums and validators

Regex alone finds shapes, not valid identifiers. Many 12-digit numbers look
like an Aadhaar number and many 40-character strings look like AWS secrets. A
validator is a pure predicate run on the matched candidate inside
`RuleDetector.detect()`. If it returns `False`, the candidate is discarded
before any `Finding` is created. It is not masked, counted, audited or passed to
policy as a detection of that type. The text stays in the message as ordinary
text.

### Aadhaar: Verhoeff

`verhoeff_valid(s)`:

1. Remove all whitespace, `-`, en dash and em dash with
   `_AADHAAR_SEPARATOR_RE`.
2. Reject empty or non-ASCII-digit strings.
3. Walk digits from right to left with a 0-based index `i` and update
   `checksum = D[checksum][P[i % 8][digit]]`.
4. Accept when the final checksum is `0`.

The tables `_VERHOEFF_D`, `_VERHOEFF_P` and `_VERHOEFF_INV` are the published
D5 dihedral-group tables. `_VERHOEFF_INV` is defined but not used by the current
implementation. `aadhaar_valid(s)` first strips separators, requires exactly 12
ASCII digits, requires the first digit to be `2`–`9`, then calls
`verhoeff_valid(digits)`.

A near-miss candidate with the wrong final digit fails the checksum and is
dropped. For example, changing the check digit of a valid synthetic number
makes `RuleDetector` return no `AADHAAR` finding for it; an end-to-end test
confirms the number reaches the mock provider and no `<TJ_AADHAAR...>`
placeholder is created. A number that is not an Aadhaar but happens to satisfy
the checksum can be a false positive.

### GSTIN

`gstin_valid(s)` requires:

- length 15 and already uppercase (`s == s.upper()`);
- `s[:2]` in `01`–`38`, `97` or `99` (state/UT codes);
- `s[2:12]` passes `pan_valid()` (which applies PAN shape and the 4th-letter
  entity-code set);
- `s[12]` in `1`–`9` or `A`–`Z`;
- `s[13] == "Z"`;
- `s[14]` in `0`–`9` or `A`–`Z`;
- `_gstin_check_char(s[:14]) == s[14]`.

`_gstin_check_char()` maps each of the first 14 characters through the 36-char
alphabet `0-9A-Z` to a code, multiplies alternately by factor 1 and 2, adds the
quotient and remainder of division by 36, and computes
`alphabet[(36 - total % 36) % 36]`.

### PAN

`pan_valid(s)` removes spaces, tabs, NBSP and hyphens, uppercases the string,
requires `[A-Z]{5}[0-9]{4}[A-Z]` as a full match, and requires the 4th character
to be one of `A B C F G H L J P T K` (entity type codes). Separators are ignored
for validation, but the finding offsets still cover the rendered span with
separators.

### IFSC

`ifsc_valid(s)` is the exact regex `[A-Z]{4}0[A-Z0-9]{6}` (11 chars, fifth
character `0`). No bank database check is done.

### UPI ID

`upi_valid(s, providers=None)` checks exactly one `@`, local part matching
`[A-Za-z0-9._-]{2,64}`, no leading/trailing `.` or `..`, and the provider in
`DEFAULT_UPI_PROVIDERS` (28 handles: `okaxis`, `okhdfcbank`, `okicici`, `oksbi`,
`ybl`, `paytm`, `upi`, `ibl`, `axl`, `apl`, `airtel`, `sbi`, `freecharge`,
`jupiteraxis`, `naviaxis`, `yesg`, `yesbank`, `idfcbank`, `indus`, `federal`,
`kotak`, `hsbc`, `barodampay`, `pthdfc`, `ptaxis`, `ptsbi`, `pnb`, `cnrb`).
Callers can pass a custom set. The detector pattern is built from the same
default set, with the alternation sorted longest first and escaped.

### IN_MOBILE

`in_mobile_valid(s)` strips spaces and hyphens, drops a leading `+`, then strips
a 12-digit `91` prefix or an 11-digit `0` prefix, requires exactly 10 ASCII
digits and first digit in `6`–`9`.

### EMAIL

`email_valid(s)` uses `_EMAIL_RE` full match and rejects a local part longer
than 64 chars or with leading/trailing `.` or `..`.

### JWT

`jwt_valid(s)` requires exactly three non-empty dot parts, header starting
`eyJ`, URL-safe base64 decoding of the header with `=` padding, JSON parsing,
and a resulting `dict`. Payload and signature are not verified cryptographically.

### Other structural checks in document fields

- DOB dates are checked with `datetime.date` as described in Section 5.
- Person names use `_NAME_VALUE_RE` plus stopword, digit and length checks.
- Context keyword check for `AWS_SECRET_KEY`.

---

## 7. Input and request validation

Validation layers run in this order for `POST /v1/chat/completions` and the
`/ui/*` routes that use them.

### 1. Authentication

- `parse_bearer()` reads the `Authorization` header, splits on the first space,
  requires scheme `bearer` case-insensitively, and trims the token. Missing,
  malformed or empty tokens give `None`.
- `hash_key(raw)` computes lowercase hex SHA-256 of the UTF-8 key.
- The keys file is a YAML (or JSON) list of `{id, sha256}` entries. `load_keys()`
  validates each entry: non-empty string `id` and 64 hex characters for
  `sha256`. Missing or empty files return an empty list. A malformed file raises
  `KeyFileError`; `app.py` turns that into a startup refusal.
- `verify_key()` hashes the presented key and loops over every entry with
  `hmac.compare_digest`. It does not exit early on a match, and returns the first
  matched id.
- If auth is enabled and the key fails, the API returns `401` with error code
  `invalid_api_key`, writes a `rejected_auth` audit row, and makes no upstream
  call. `/ui/keys`, `/ui/restore`, `/ui/preflight`, `/ui/export` authenticate
  with `record=False` so they do not add audit rows.
- On localhost with an empty keys file, `auth_enabled` is false and requests are
  allowed with `key_id=None`; a warning is logged. A non-localhost host requires
  a non-empty keys file or the app refuses to start.
- `POST /ui/workspaces` on localhost is self-service without a key; on a network
  bind it requires an authenticated key. It generates an id
  `workspace-<8 hex>` and a key `key-<urlsafe token>`, stores only the hash, and
  returns the raw key once.

### 2. Body size limits

- `_read_json()` first checks `Content-Length` if present. A value above the
  limit is handled as oversize (`413`); a non-integer value is ignored here and
  the streaming byte count below still enforces the limit.
- It then streams the request body in chunks into a bytearray and rejects as
  soon as the actual byte count exceeds the limit (`413`).
- The limit is `TIJORI_MAX_BODY_BYTES` (default 1,000,000) for chat, mask,
  preflight, keys, models and restore. Document upload raises the transport
  limit to `max(max_body_bytes, max_upload_bytes * 4 / 3 + 262144)` to allow
  base64 expansion, then checks the decoded document size against
  `TIJORI_MAX_UPLOAD_BYTES` inside `UiService.process_document`. Export uses
  `max(max_body_bytes, max_upload_bytes)`.
- Oversize writes a `rejected_oversize` audit row where recording is enabled and
  makes no upstream call.

### 3. JSON parsing

- Bytes are decoded as UTF-8 and parsed with `json.loads`. Invalid UTF-8 or JSON
  returns `400`, error code `invalid_json`, decision `rejected_invalid`, and no
  upstream call.

### 4. Request schema and supported subset

`normalize_chat_request()` in `pipeline.py` enforces:

- Body must be a JSON object, otherwise `400 invalid_request`.
- `stream: true` is rejected with `400` (“this proxy is non-streaming”). Note:
  `/ui/chat` removes `stream` before calling the pipeline and handles streaming
  itself over SSE.
- `tools`, `functions`, `tool_choice` are rejected when not in `(None, [], {},
  False)`.
- `model` must be a non-empty string after stripping.
- `n`, if present, must be the integer `1` (booleans rejected).
- `messages` must be a non-empty list. Each item must be an object with a `role`
  in `system`, `user`, `assistant` and a `content` field.
- `content` must be a string or a list of objects. Each part must have
  `type == "text"` and a string `text`; parts are joined with `"\n"`. Images,
  audio, files and any other part type are rejected with `400`.
- `temperature`, if present and not null, must be a finite int/float (not bool)
  and is stored as float. `max_tokens`, if present and not null, must be a
  positive int (not bool).
- Unknown fields (`name`, `user`, `metadata`, `response_format`, etc.) are not
  rejected and are not copied into the normalized object. They are dropped and
  cannot reach the provider.
- The outbound payload is built only from allow-listed keys:
  `model`, `temperature`, `max_tokens`, `n` (if present) and `messages`
  (masked text). `stream` is never forwarded by `/v1/chat/completions`; the
  upstream streaming client adds `stream: true` only for `/ui/chat` streaming.
  For local provider mode, `UpstreamClient` also adds `keep_alive: "30m"`.

Validation errors return `400` with error type `invalid_request_error` and code
`invalid_request`, write a `rejected_invalid` audit row, and make no upstream
call.

### 5. Policy validation at startup

`create_app()` lifespan loads keys, enforces the localhost rule, then calls
`load_policy(cfg.policy_path)` and `build_detector(neural=cfg.neural)` before
serving. Policy errors stop startup.

`load_policy()` / `Policy` validation:

- YAML is composed with `SafeLoader` to inspect the node tree. Non-string
  mapping keys are rejected before duplicate checking; complex or cyclic keys
  are handled as errors. Duplicate keys are rejected with the key name only
  (using node tags so `1` and `true` are distinct). The authoritative parse uses
  `yaml.safe_load` only.
- Top level must be a mapping. Unknown top-level keys are rejected. Only
  `version`, `default_action`, `entities` are allowed.
- `version` must be the integer `1` (not `True`, `"1"` or `1.0`).
- `default_action` is required and must be exactly `mask`, `block` or `allow`
  (case-sensitive).
- `entities` defaults to `{}` and must be a mapping. Each key must be a string
  in `ENTITY_TYPES`; unknown entity types are rejected. Each value must be a
  valid action. Duplicate keys were already rejected at YAML level.
- `Policy` is frozen; `_entities` is wrapped in `MappingProxyType`.
  `action_for(entity_type)` rejects an unknown entity type with `PolicyError`
  instead of returning the default.
- Error messages name the problem and the offending key, never a value from the
  file (a value could be a secret). YAML parse errors use a generic message.

Startup also builds the detector. Missing neural extras with `TIJORI_NEURAL=1`
raise `DetectorError` and stop startup. Audit DB and keys file problems also
stop startup or fail requests as described in Section 14.

### 6. Provider response validation and error mapping

`UpstreamClient.complete()`:

- POSTs to `<base>/v1/chat/completions`; if the base URL already ends in `/v1`,
  it appends `/chat/completions` instead.
- Sends `Content-Type: application/json` and, only when an API key is set,
  `Authorization: Bearer <key>`.
- Timeout: `httpx.Timeout(timeout, connect=min(30, timeout))` with
  `TIJORI_UPSTREAM_TIMEOUT` (default 180 s). The shared app client also has
  connection limits of 20 keepalive / 50 total.
- `httpx.HTTPError` becomes `UpstreamError("upstream request failed")`; no
  request or response body is logged or attached.
- Non-200 status becomes `UpstreamError(..., status_code=...)`. The pipeline maps
  it to `502 upstream_unavailable` with static guidance based only on status
  (401/403 key rejected, 404 check model/base URL, 429 rate limit/quota, other
  HTTP code). The provider body is never forwarded.
- Invalid JSON or a non-object JSON body becomes an `UpstreamError`.
- On success, `process()` iterates `choices[]`; for each dict choice with a
  dict `message` and string `content`, it restores placeholders in place and
  keeps the first raw and restored reply for the UI trace. Other response fields
  are passed through in the returned body.
- On any upstream failure the pipeline writes an `upstream_error` audit row and
  returns `502`; no reply is restored.

For the browser streaming path (`/ui/chat`), `complete_stream()` asks the
provider for `stream: true`. It accepts SSE `data:` JSON events and extracts
content from `choices[0].delta.content`, `choices[0].message.content` or
`choices[0].text` (string, list of strings/text objects, or dict with `text`).
If the provider ignores `stream` and returns plain JSON, that is yielded as one
delta. If the provider responds to the stream request with HTTP 400, 415, 422 or
501 before any content, it retries once without `stream`. A failure mid-stream
yields an error event with a restored-so-far reply and records
`upstream_error`. Content-type is checked; missing `text/event-stream` falls
back to reading and parsing the body or SSE-looking text. Note that this
browser path is the only streaming path; the legacy `/v1/chat/completions`
endpoint remains non-streaming.

### 7. UI and document route validation

- `POST /ui/documents/process`: requires auth when enabled; JSON object body;
  `name` non-empty string; `data_base64` string. Name is reduced to a safe
  basename (backslashes normalized, last path component, max 200 chars,
  fallback `upload`). Extension must be one of `.txt`, `.md`, `.markdown`,
  `.pdf`, `.docx`, `.doc`, `.jpg`, `.jpeg`, `.png`; otherwise `400
  unsupported_file_type`. Base64 is decoded with `validate=True`; bad base64
  gives `400 invalid_document`. Decoded bytes over `TIJORI_MAX_UPLOAD_BYTES`
  give `413 payload_too_large`. Empty data gives `400` from extraction. Tool
  failures map to `400 document_extraction_failed`. Extracted text over
  `TIJORI_UI_MAX_EXTRACTED_CHARS` is truncated and a warning is returned.
  Findings and masked/blocked decisions use the same detector, policy and
  overlap rules as chat. Blocked documents return `decision="blocked"` and
  `masked_text=""`. The original extracted text is returned to the
  authenticated UI caller for display/highlighting; the server does not store
  it.
- `POST /ui/chat`: authenticates, reads JSON, validates provider settings if a
  `provider` object is present (mode `local` or `online`; key string up to 4096
  chars; base URL must be http(s), non-empty, ≤500 chars, no credentials, query
  or fragment). Online keys with prefix `sk-ant-` are rejected as unsupported.
  Known key prefixes auto-select base URL/model. Invalid provider settings
  return `400 invalid_provider`. Document context is prepared and prepended as
  a `system` message; it is masked again by the normal pipeline because it is
  just message content. Chat body validation then follows the pipeline rules.
- `POST /ui/mask`: auth, JSON object, `messages` non-empty list, roles
  `system`/`user`/`assistant`, string or text-part content. Bad shape gives `400
  invalid_mask_request`. Detector or policy failure gives `500`; block gives
  `422` with `entity_types` and metadata. Never calls a model.
- `POST /ui/restore`: auth (no audit), JSON object, `session_id` and `text`
  strings. Unknown or other-key session gives `404 session_not_found`; expired
  session gives `410 session_expired`; bad shape gives `400`.
- `POST /ui/preflight`: auth (no audit), reads JSON (no audit for size/JSON
  errors), accepts a string, `{text}`, `{message}` or `{messages}`. Invalid
  message shape raises `UiError`; block returns `422` with entity types and
  metadata; success returns previews without creating a session or audit row.
- `POST /ui/export`: auth (no audit), JSON object with string `content`,
  optional string `title`, `format` in `docx`/`md`/`txt`, optional filename.
  Filename stem is sanitized to alphanumerics, `.`, `_`, `-`, space. Returns an
  attachment with the matching media type.
- `POST /ui/keys`: auth (no audit); body `id` must match
  `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`; duplicate id gives `409 key_exists`;
  writes the keys file and returns the raw key once (`201`). `DELETE
  /ui/keys/{id}` revokes a key; refuses to remove the last key on a
  non-localhost bind (`409 last_key_required`).
- `POST /ui/models`: auth (no audit); mode `local` or `online`, key length
  ≤4096, base URL validation; fetches `GET <base>/api/tags` for local (strips
  `/v1` if present) or `GET <base>/v1/models` for online. Returns up to 200
  sorted unique model names. 401/403 from provider maps to `401
  provider_key_rejected`; other failures `502 provider_unreachable`.
- `GET /ui/scope`: no auth, no audit. Returns current policy classification and
  out-of-scope list.
- `GET /ui/status`, `GET /healthz`, `GET /ui/keys`: status/health/key list;
  `/ui/keys` requires auth only when auth is enabled.
- Any unhandled exception returns `500 internal_error` with a static message;
  the handler logs only the exception class name.

### Validation pipeline diagram (C)

```mermaid
flowchart TD
  A["Incoming request"] --> B{"Auth enabled?"}
  B -->|"yes"| C["Parse bearer and compare SHA-256 in constant time"]
  B -->|"no"| D["Continue without key id"]
  C -->|"fail"| E["401 invalid_api_key, audit rejected_auth"]
  C -->|"ok"| D
  D --> F{"Content-Length over limit?"}
  F -->|"yes"| G["413 payload_too_large, audit rejected_oversize"]
  F -->|"no"| H["Stream bytes and count"]
  H -->|"over limit"| G
  H -->|"ok"| I["Decode UTF-8 and parse JSON"]
  I -->|"fail"| J["400 invalid_json, audit rejected_invalid"]
  I -->|"ok"| K["Schema validation: model, messages, roles, content parts, n=1, no stream or tools"]
  K -->|"fail"| L["400 invalid_request, audit rejected_invalid"]
  K -->|"ok"| M["Per-message detection and policy"]
  M -->|"detector error"| N["500 detector_error, audit rejected_detector_error, no upstream"]
  M -->|"block"| O["422 blocked with entity types only, audit blocked, no upstream"]
  M -->|"mask or allow"| P["Forward allow-listed masked payload"]
```

---

## 8. Policy engine

### YAML structure

```yaml
version: 1
default_action: mask
entities:
  AADHAAR: mask
  PAN: mask
  EMAIL: allow
  PEM_PRIVATE_KEY: block
```

- `version`: must be integer `1`.
- `default_action`: required; `mask`, `block` or `allow`, case-sensitive.
- `entities`: mapping of known entity type to action. Can be omitted or empty;
  every entity then uses `default_action`.

### Actions

- `mask`: replace the value with a request-scoped placeholder, forward the
  placeholder, restore it in the reply when the same vault sees the token.
- `block`: reject locally. The response is `422` with `entity_types` (sorted
  list of entity types that triggered the block) and no upstream call. The
  masked text is not produced (`MaskResult.text == ""`).
- `allow`: leave the value unchanged and let it reach the provider. Allowed
  findings are still counted in `entity_counts` and appear in findings metadata
  and in the Gateway proof.

### Default action and unknown entities

- `default_action` applies to a known entity type that has no explicit entry in
  `entities`.
- An unknown entity type is never silently defaulted: `load_policy()` rejects
  it at startup and `Policy.action_for()` rejects it at runtime with
  `PolicyError`. This prevents a detector typo from weakening policy.

### Shipped default mapping

| Entity type | Action |
|---|---|
| `PEM_PRIVATE_KEY`, `AWS_SECRET_KEY`, `OPENAI_KEY`, `ANTHROPIC_KEY`, `GITHUB_TOKEN`, `AWS_ACCESS_KEY` | `block` |
| `AADHAAR`, `PAN`, `GSTIN`, `IFSC`, `UPI_ID`, `IN_MOBILE`, `JWT`, `PERSON`, `ADDRESS`, `DOB`, `GENDER` | `mask` |
| `EMAIL` | `allow` |

### Preflight versus enforcement

- `POST /ui/preflight` calls the same detector, `resolve_findings()` and
  `apply_policy()` against a throwaway `Vault`. It returns counts, findings
  (type, offsets, action), decision, original text and masked preview text.
  It creates no mask session and writes no audit row. It writes no audit row
  even on blocked results.
- `POST /ui/chat` and `POST /v1/chat/completions` re-run detection, policy and
  masking on the actual request. Preflight is only a preview; its result is not
  trusted for enforcement. If the text changes between preflight and send, the
  send uses the new text.
- `POST /ui/mask` also enforces policy: block returns `422` with entity types
  only; mask returns masked messages and a session id; allow passes through.

### Policy decision diagram (D)

```mermaid
flowchart TD
  A["Finding with valid offsets"] --> B["Look up action_for entity_type"]
  B --> C{"Any resolved finding has block?"}
  C -->|"yes"| D["Drop overlapping losers, keep block, return 422, no upstream"]
  C -->|"no"| E["Propagate exact repeats of masked values"]
  E --> F["Resolve overlaps again: block > mask > allow, longer, score, earlier"]
  F --> G["Apply mask right to left with vault placeholders"]
  F --> H["Allow findings stay unchanged"]
  G --> I["Forward masked messages"]
  H --> I
```

---

## 9. Masking, restoration and vault

### Placeholder format

`<TJ_{ENTITY_TYPE}_{n}_{nonce}>`, for example `<TJ_PAN_1_a1b2c3>`.

- `ENTITY_TYPE` is the canonical entity type.
- `n` is a per-entity-type counter starting at 1 inside one vault.
- `nonce` is `secrets.token_hex(3)` — six lowercase hex characters — chosen per
  `Vault` instance.
- The same `(entity_type, original)` pair within one vault reuses the same
  placeholder. Different types or values get distinct placeholders; the nonce
  makes placeholders from different requests or sessions different.
- Placeholder grammar regex: `<TJ_[A-Z_]+_\d+_[0-9a-f]{6}>`.

### Replacement order

`apply_policy()` replaces masked findings in descending `start` order. Because
each replacement changes string length, working right to left keeps every
earlier offset valid. Allowed findings are left untouched. `masked_count` is
incremented per replacement. Blocked results never run replacement.

### Request-scoped vault

- `Pipeline._prepare()` creates one `Vault` per chat request (and per `/ui/mask`
  or preflight call).
- The vault keeps a nonce, a placeholder-to-original dict, an issued-key dict
  and per-type counters. `__slots__` is used; `__repr__`/`__str__` show only
  nonce and issued count; `__getstate__` and `__reduce__` raise `TypeError`, so
  it cannot be pickled or serialized.
- The mapping lives in process memory only. It is not logged, audited or written
  to disk. It disappears when the request finishes.
- On success, the pipeline restores placeholders in each `choices[].message.content`
  string. It also records the first raw and restored reply and any restore
  warning in the optional trace used by `/ui/chat` and `/ui/preflight`.

### Browser session vault

- `/ui/mask` creates a `MaskSessionStore` entry: random `secrets.token_urlsafe(24)`
  session id, the request's `Vault`, the caller's `key_id`, and
  `expires_at = now + 600` seconds.
- The store is in-memory, guarded by a lock, pruned on each create, capped at
  256 sessions (oldest evicted with `OrderedDict.popitem(last=False)`). It is
  per `UiService` instance, i.e. per gateway process.
- `/ui/restore` accepts `session_id` and `text`. Missing session and wrong-key
  session both return `404 session_not_found` (same response, so existence is
  not revealed). Expired session returns `410 session_expired` and is removed.
  A valid same-key session calls `vault.restore_with_report(text)`.
- The raw client key is never stored in the session; only its `key_id` from the
  keys file. Anonymous localhost sessions have `key_id=None` and match only
  other anonymous calls.

### Restoration scanning

`Vault.restore(text)` runs `_PLACEHOLDER_RE.sub()` once left to right over the
reply:

- If the matched token is in this vault's `_placeholder_to_original`, it is
  replaced with the original value.
- If it is not in this vault's mapping, it is left unchanged. That covers
  never-issued tokens, tokens from another request or session (different nonce
  and mapping), and user text that merely looks like a placeholder.
- `re.sub` is single-pass: replacement text is not re-scanned, so an original
  value that itself looks like a placeholder cannot trigger a chain of
  restorations.
- `unrestored_warning(text)` scans with a looser candidate regex
  `<TJ_[A-Za-z0-9_]*>?`, skips exact issued tokens, counts remaining candidates
  by parsed entity type (`UNKNOWN` if the shape is not valid), and returns a
  warning with `unrestored_count`, `entity_types` and a message containing only
  type names and counts. No tokens or originals are included. The warning is
  surfaced in the browser proof and in the streaming done event.
- `StreamRestorer` handles SSE deltas. It buffers a trailing suffix after the
  last `<` when that suffix could still become a placeholder (`<TJ_` prefix or
  `<TJ_` + placeholder characters, max 96 chars, no `>`), and restores complete
  tokens immediately. `flush()` restores whatever remains at stream end.

### Memory-only mapping and fail-closed paths

- No vault content appears in logs, audit rows, exception messages or API error
  bodies. Audit rows carry only counts.
- Detector exception, policy processing exception, invalid inputs, oversized
  bodies and block findings stop before any upstream call.
- A `Vault` cannot be serialized; session expiry or eviction drops the mapping.
  A gateway restart drops all session mappings.

### Vault lifecycle diagram (E)

```mermaid
flowchart TD
  A["Request arrives and validates"] --> B["Create per-request Vault with random nonce"]
  B --> C["Issue placeholders while masking right to left"]
  C --> D["Forward masked allow-listed payload"]
  D --> E["Receive provider reply"]
  E --> F["Single-pass restore of issued tokens only"]
  F --> G["Drop per-request Vault"]
  G --> H["Return reply and metadata trace"]

  I["POST /ui/mask"] --> J["Create key-bound session Vault, TTL 600s, cap 256"]
  J --> K["Return session_id and masked messages"]
  K --> L["POST /ui/restore with same key"]
  L --> M{"Session exists and not expired?"}
  M -->|"no or wrong key"| N["404 session_not_found"]
  M -->|"expired"| O["410 session_expired"]
  M -->|"yes"| P["Restore issued tokens, report unresolved counts only"]

  Q["Fail-closed checkpoints"] --> R["Detector error, policy error, block, oversize or invalid input"]
  R --> S["No upstream call, static error, metadata audit only"]
```

---

## 10. Request processing and forwarding to the LLM

### End-to-end pipeline

For `POST /v1/chat/completions`, in exact order:

1. **Auth** (`_authenticate` in `app.py`): when auth is enabled, parse the
   bearer token, verify against key hashes, return key id; otherwise 401 and
   audit `rejected_auth`.
2. **Size limit and body read** (`_read_json`): check `Content-Length`, stream
   bytes, reject over `TIJORI_MAX_BODY_BYTES` with 413 and audit
   `rejected_oversize`.
3. **JSON parse**: invalid UTF-8/JSON gives 400 and audit `rejected_invalid`.
4. **Schema validation** (`Pipeline._prepare` → `normalize_chat_request`):
   reject unsupported shape with 400 and audit `rejected_invalid`.
5. **Detection and policy per message**: create one `Vault`. For each message,
   call `detector.detect(text)`. A detection exception gives 500
   `detector_error` and audit `rejected_detector_error`. Then
   `resolve_findings()` and `apply_policy()`; a policy processing exception
   gives 500 `policy_error` and audit `rejected_detector_error`. If any message
   is blocked, return 422 with `entity_types` only and audit `blocked`.
6. **Mask**: masked messages are collected in normalized message order. The
   outbound object contains only `model`, `messages` (masked), and optional
   `temperature`, `max_tokens`, `n` from the normalized request.
7. **Forward**: call the provider client. For `/v1` this is the app's
   `UpstreamClient` built from `TIJORI_UPSTREAM_URL`,
   `TIJORI_UPSTREAM_API_KEY`, and timeout. It POSTs JSON to
   `<base>/v1/chat/completions` (or `<base>/chat/completions` when base ends in
   `/v1`), with `Content-Type: application/json` and optional
   `Authorization: Bearer <TIJORI_UPSTREAM_API_KEY>`. Empty configured key sends
   no Authorization header. Any client/status/JSON failure becomes a 502
   `upstream_unavailable` with static guidance and audit `upstream_error`.
8. **Restore**: iterate provider `choices[]`, restore issued placeholders in
   string `message.content`. Unknown placeholders stay unchanged. A restore
   warning is computed from unresolved placeholder-like tokens.
9. **Audit**: write one row with decision `masked` if any replacement was made,
   else `allowed`, with total `entity_counts`, `key_id`, latency and UTC
   timestamp. If the audit write fails, a warning is logged and the response
   still returns (the audit write is not part of the fail-closed gate).
10. **Return**: JSON status 200 with the provider response (restored content);
    for failures, the static OpenAI-style error body.

For the **browser** path `POST /ui/chat`, the same pipeline runs through
`Pipeline.process()` for non-streaming or `Pipeline.open_stream()` for
`stream: true`. `/ui/chat` additionally:

- Removes the browser-only `stream` and `provider` fields before validation
  (provider is used to construct a per-request upstream client). It also keeps
  `document_context` only for context preparation.
- Prepends a `system` message containing uploaded document context, if any.
  This message is scanned and masked by the same pipeline.
- Adds `tijori_trace`, `word_count`, `context` and `restore_warning` to the
  response (or to each stream `done`/`error` event).
- For streaming, yields SSE `data: {...}` events (`delta`, `done`, `error`) and a
  final `data: [DONE]`. On a stream error after partial output, the `error`
  event contains the partial restored reply and the `upstream_error` audit row
  is written. Stream trace includes `messages` with masked text, findings
  metadata, outbound payload, raw and restored reply, decision and warning.

### Exact fields forwarded upstream

- `/v1/chat/completions`: `model`, masked `messages`, optional `temperature`,
  optional `max_tokens`, optional `n` (`1`). `stream` is never added on this
  endpoint.
- `/ui/chat` streaming: the same plus `stream: true`.
- Local provider mode: `UpstreamClient` also merges `keep_alive: "30m"` into the
  outbound payload.
- Each forwarded message has only `role` and `content`. Unsupported fields
  (`name`, `user`, `metadata`, `tools`, etc.) were already dropped.
- No headers other than `Content-Type`, optional `Authorization`, and for SSE
  requests `Accept: text/event-stream` are sent. Client request headers are not
  copied upstream.

### Fail-closed behavior

Local rejection before the provider call occurs for: auth failure, body too
large, malformed JSON, schema errors, detector exception, policy processing
exception, and any block action. On those paths `mock_provider._received` stays
empty. Upstream errors happen after the masked payload was sent; the gateway
then returns 502 and does not attempt a retry on `/v1`. Streaming has one
non-streaming retry when the provider rejects `stream=true` with 400/415/422/501
before content.

### Audit row creation summary

| Outcome | Decision | Upstream called? | Row written |
|---|---|---|---|
| Auth failure | `rejected_auth` | No | Yes, `{}` counts |
| Body too large | `rejected_oversize` | No | Yes, `{}` |
| Invalid JSON or schema | `rejected_invalid` | No | Yes, `{}` |
| Detector/policy processing exception | `rejected_detector_error` | No | Yes, counts so far |
| Policy block | `blocked` | No | Yes, counts seen |
| Provider failure | `upstream_error` | Yes (masked payload) | Yes, counts |
| Success with masking | `masked` | Yes | Yes, counts |
| Success with no masking | `allowed` | Yes | Yes, counts |

`/ui/preflight`, `/ui/scope`, `/ui/restore`, `/ui/export`, `/ui/models` and
`/ui/keys` do not write audit rows. `/ui/mask`, `/ui/documents/process`,
`/ui/chat` and `/ui/workspaces` do. `/ui/workspaces` records an `allowed` row
with the new key id on success.

### End-to-end request pipeline diagram (B)

```mermaid
flowchart TD
  A["Client request"] --> B["Authenticate bearer key"]
  B -->|"fail"| C["401, audit rejected_auth"]
  B -->|"ok"| D["Enforce body size limit"]
  D -->|"fail"| E["413, audit rejected_oversize"]
  D -->|"ok"| F["Parse JSON"]
  F -->|"fail"| G["400, audit rejected_invalid"]
  F -->|"ok"| H["Validate schema and drop unknown fields"]
  H -->|"fail"| G
  H -->|"ok"| I["Create per-request vault"]
  I --> J["Detect each message"]
  J -->|"error"| K["500 detector_error, audit rejected_detector_error"]
  J -->|"findings"| L["Resolve overlaps and apply policy"]
  L -->|"error"| M["500 policy_error, audit rejected_detector_error"]
  L -->|"block"| N["422 entity types only, audit blocked"]
  L -->|"mask or allow"| O["Mask right to left, build allow-listed payload"]
  O --> P["POST to provider"]
  P -->|"error"| Q["502 upstream_error, audit upstream_error"]
  P -->|"reply"| R["Restore issued placeholders in reply"]
  R --> S["Write audit masked or allowed"]
  S --> T["Return reply with metadata trace"]
```

---

## 11. Offline/local versus online provider flow

### Online OpenAI-compatible provider

- The gateway sends the masked, allow-listed request body to the configured
  provider over HTTP(S). The provider API key is sent as
  `Authorization: Bearer <key>` if present.
- What leaves the machine: the masked messages (values found and masked by
  policy are placeholders; allowed values such as `EMAIL` by default and any
  undetected text are sent as written), `model`, optional generation settings
  and, on `/ui/chat` streaming, `stream: true`. Also the provider key in the
  Authorization header.
- What the gateway controls: which request fields are forwarded, masking before
  forwarding, placeholder restoration in the returned reply, request/response
  timeouts, error mapping and metadata-only audit.
- What the provider controls: receipt, processing, logging, retention, training
  use and access to the received text under its own terms. Once the masked
  payload leaves the machine, the gateway cannot undo provider-side handling.
- The browser app online provider config is attached to each `/ui/chat`
  request as a `provider` object (`mode: "online"`, `api_key`, `base_url`,
  `model`). The gateway detects known key prefixes (`sk-or-` OpenRouter, `gsk_`
  Groq, `xai-` xAI, `sk-proj-`/`sk-svcacct-`/`sk-admin-`/`sk-` OpenAI) and sets
  the base URL/model accordingly. `sk-ant-` keys are rejected. The raw online
  API key is held in browser session storage and is sent to the gateway per
  request; it is not written to the workspace record.

### Local Ollama or offline provider

- The same pipeline runs: auth, validation, detection, policy, masking,
  forwarding, restoration, audit.
- `mode: "local"` (or the server default URL) points to a local URL such as
  `http://localhost:11434` or the mock provider. If the base URL ends in `/v1`,
  the client appends `/chat/completions`; otherwise `/v1/chat/completions`.
  Local mode adds `keep_alive: "30m"` to the payload. `TIJORI_UPSTREAM_API_KEY`
  is usually empty, so no Authorization header is sent.
- The masked prompt goes only to the local model process on the same machine.
  It does not cross the network boundary by default. However, the local model
  server may keep its own logs, prompt histories or cached responses according
  to how it was started. That is local operation, not controlled by Tijori.
- The gateway still sends the masked prompt to the local provider. The full
  original text stays in the gateway or browser and is never sent to the model.

### Browser selection versus server environment

- The server default is `TIJORI_UPSTREAM_URL` and `TIJORI_UPSTREAM_API_KEY`.
  It is used by `/v1/chat/completions`, and by `/ui/chat` when no `provider`
  object is supplied (for example the extension or a direct API call).
- The browser app stores per-workspace provider mode (`local` or `online`),
  local base URL/model, online preset/base URL/model and returns them with each
  `/ui/chat` request. The provider form can fetch models from
  `POST /ui/models`; the gateway then calls the local `/api/tags` or the online
  `/v1/models`.
- The extension sends the same provider settings from its own storage.
- Notes: `POST /ui/models` returns model names only. It is not audited.

### Mock provider

`mock_provider` is a FastAPI app with:

- `GET /healthz` → `{"status": "ok"}`
- `GET /_received` → `{"bodies": [...]}` raw request body strings recorded in
  memory, protected by a lock
- `DELETE /_received` → clears the list
- `GET /v1/models` → `mock-model` and `mock-model-2`
- `GET /api/tags` → Ollama-style `mock-model` and `qwen2.5:3b`
- `POST /v1/chat/completions` → records the raw body, parses JSON, echoes
  `[mock] ` + the last user message. If `stream` is true, emits 4-character SSE
  chunks and `[DONE]`; otherwise returns a non-streaming chat completion object.

Tests use it to assert the provider never receives original values, and demos
use it to inspect what the gateway forwarded.

### Comparative flow diagram (F)

```mermaid
flowchart TD
  subgraph Machine["Local machine boundary"]
    Client["Browser or API client"]
    Gateway["Tijori Lite gateway: detect, policy, mask, vault, audit"]
    Local["Local Ollama or mock provider"]
    Vault["In-memory placeholders"]
  end
  Online["Online OpenAI-compatible provider (outside machine)"]

  Client -->|"raw request over localhost"| Gateway
  Gateway -->|"detect and apply policy"| Gateway
  Gateway -->|"issue placeholders"| Vault
  Gateway -->|"option A: masked allow-listed payload"| Local
  Gateway -->|"option B: masked allow-listed payload and provider key"| Online
  Local -->|"reply with placeholders"| Gateway
  Online -->|"reply with placeholders"| Gateway
  Gateway -->|"restore issued placeholders only"| Vault
  Gateway -->|"restored reply to caller"| Client
  Gateway -->|"metadata-only audit row"| Gateway
```

---

## 12. Document and OCR workflow

### Supported formats

`ALLOWED_EXTENSIONS`:

| Extension | Kind | Extraction |
|---|---|---|
| `.txt`, `.md`, `.markdown` | text | UTF-8 with BOM handling (`utf-8-sig`); invalid bytes replaced and a warning added. |
| `.docx` | docx | Read `word/document.xml` from the zip; iterate `<w:p>` paragraphs, collecting `<w:t>`, `<w:tab>` as tab and `<w:br>` as newline; paragraphs joined with newline. Bad zip/XML gives `DocumentError("could not read DOCX document")`. |
| `.doc` | doc | Uses host `soffice` or `libreoffice` in headless mode with a temporary user profile, converts to `txt:Text`, 60 s timeout. If the tool is absent or conversion fails, the upload fails. |
| `.pdf` | pdf | `pdftotext -layout` with 120 s timeout, then `pdfinfo` page count, then per-page OCR for pages judged not useful. |
| `.jpg`, `.jpeg`, `.png` | image | Tesseract OCR with preprocessing and retry passes. |

A missing extraction tool or unreadable file produces a static error and does
not echo file content. Other files in the same bulk upload still process
independently.

### PDF mixed text and OCR behavior

`_extract_pdf()` first extracts all text with `pdftotext -layout`. It splits the
output on form-feed characters into pages and pads/truncates to the `pdfinfo`
page count. `_is_useful_text()` decides whether a page has usable text:
at least 8 non-whitespace chars, at least one alphanumeric token (or at least
two tokens if shorter than 12 chars), alphanumeric ratio ≥ 0.35, at most
max(2, 5% of length) replacement characters, and printable ratio ≥ 0.85.

- If every page has useful text, the layout text is returned.
- If `pdfinfo` is unavailable and the full text is useful, it returns that.
- Pages without useful text are rendered with `pdftoppm -png -r 300` for
  individual pages and OCRed with Tesseract via `_ocr_image_detailed()`.
  Page rendering is limited to the first 50 pages (`_PDF_OCR_PAGE_LIMIT`); if
  more pages need OCR, a warning says only the first 50 were processed.
  Rendering and OCR run with up to `min(len(renderable), min(4, cpu_count))`
  threads, each page timeout 120 s.
- If `pdftoppm` or `tesseract` is absent: if no page has useful text, the PDF
  fails with “no readable text found in PDF”; otherwise a warning says OCR tools
  are unavailable and scanned pages were skipped.
- If OCR was used, a warning says to check recognition errors. If any OCR
  confidence is below 60.0, a second low-confidence warning is added.
- If no text remains at all, `DocumentError("no readable text found in PDF")`.

### Image OCR preprocessing and retry logic

Image OCR (`_ocr_image_detailed`) runs Tesseract with `--dpi 300`,
`preserve_interword_spaces=1`, TXT and TSV output, and a default language of
`eng`.

**Pass variants** (`_variant_specs()`), built with ffmpeg when available:

1. `normalized`: upscale width <1200 by 2× with Lanczos, grayscale, normalize
   black/white points, unsharp mask.
2. `binary`: upscale, grayscale contrast/brightness/gamma, median denoise,
   luma threshold at 150, mild unsharp.
3. `original`: untouched image.
4. `denoised`: upscale, grayscale `hqdn3d`, normalize, unsharp.
5. `inverted`: upscale, grayscale, negate, normalize, unsharp.

If a variant's primary pass reaches weighted confidence ≥ 93.0, further
variants stop. `denoised` is skipped if best confidence is already ≥ 86.0;
`inverted` is skipped if ≥ 72.0.

**PSM modes.** Primary page segmentation mode is `3` (automatic). Fallbacks:
- `6` and then `11` when the primary text is empty or confidence < 70.0;
- mode `11` is skipped when a useful candidate with confidence ≥ 55.0 already
  exists; after a fallback with confidence ≥ 72.0, fallback stops early.

**Scoring.** `_score_ocr_pass()` starts from the TSV confidence (or 65.0 if
missing), adds `min(15, 4 * log1p(words))`, and subtracts penalties for low
alphanumeric ratio (below 0.55) and replacement characters. The best-scoring
non-empty pass wins. Confidence is weighted by word length from TSV cells with
row type `5`; word count and skew estimates come from TSV word positions. Skew
is estimated from line regression slopes (median of lines with slope magnitude
≤ 0.5, converted to degrees).

**Orientation and script.** If the best result is empty or confidence < 78.0,
Tesseract OSD (`--psm 0 -l osd`) is run. It parses `Rotate:` and `Script:`.
Script maps to Tesseract language sets: Latin → `eng`; Devanagari →
`eng+hin+mar`; Bengali → `eng+ben`; Gujarati → `eng+guj`; Kannada → `eng+kan`;
Malayalam → `eng+mal`; Oriya/Odia → `eng+ori`; Gurmukhi → `eng+pan`; Tamil →
`eng+tam`; Telugu → `eng+tel`; unknown script → `eng`. If rotation is 90, 180
or 270 degrees, the image is rotated with ffmpeg (`transpose=1`, `hflip,vflip`,
or `transpose=2`). If rotation or language changed, OCR candidates are rerun on
the corrected image with the detected language. If a requested language pack
fails, `_ocr_pass` retries that pass with `eng`.

**Deskew.** If the best pass has skew ≥ 0.8 degrees and the source path exists,
ffmpeg rotates by the negative skew with white fill and OCR runs again; the
deskewed result is kept only if it scores higher.

Warnings are added for OCR use and low confidence (< 60.0). Nothing can
guarantee OCR accuracy; warnings tell the user to check the original.

### Detection and policy on extracted text

`UiService.process_document()` returns the extracted text (truncated to
`TIJORI_UI_MAX_EXTRACTED_CHARS`, default 200,000, with a warning and
`truncated: true`) and runs `detector.detect(text)`, `resolve_findings()` and
`apply_policy()` with a throwaway `Vault`. Findings carry entity type, start,
end and action. `entity_counts` and `decision` are recorded in a metadata-only
audit row (`blocked`, `masked` or `allowed`). The original extracted text is
returned to the authenticated browser for highlighting; the gateway does not
store it. If policy blocks, `masked_text` is `""` and `blocked_types` lists the
types. The browser cannot use a blocked document as chat context.

### Masked output and download formats

- Document result cards show extracted text with highlighted findings next to
  masked text, warnings, and download buttons for `.docx` and `.md` (the
  exporter also supports `.txt`).
- `POST /ui/export` builds output in memory:
  - `docx`: `build_docx(title, content)` writes a minimal valid Word zip with
    `[Content_Types].xml`, `_rels/.rels`, and `word/document.xml` (bold title
    paragraph, one paragraph per line, empty lines as `<w:p/>`), XML-escaped and
    with control characters removed.
  - `md`: `# {title}\n\n{content}\n` as UTF-8 text.
  - `txt`: `{title}\n\n{content}\n` as UTF-8 text.
- Masked documents and answer documents are kept in the browser workspace
  Outputs view. Answers over 500 words are delivered as downloadable documents
  through the browser UI.
- Masked-only export tray entries include only masked prompt sent upstream and
  masked upstream reply (plus timestamp, decision, entity counts); they never
  include the raw prompt or restored reply. Export builds a `.docx` through
  `/ui/export`.

### Blocked documents and chat context

- A blocked document has `decision="blocked"` and no masked text. It is excluded
  from the chat context list (both in the browser UI and by the server's
  document-context handling of the documents the client sends; the client only
  attaches non-blocked documents with the context toggle on).
- For chat, the browser gathers active non-blocked document masked text and
  `UiService.prepare_context()` builds a system message. Budget is
  `TIJORI_UI_CONTEXT_CHARS` (default 12,000):
  - `per_doc = max(500, total_budget // len(usable))`;
  - each document gets `min(per_doc, remaining)` characters; remaining budget is
    reduced by what was included;
  - each section is `--- FILE: {name} ---\n{included}` and adds
    `\n...[document truncated to fit context budget]` if truncated;
  - the header says the gateway masks sensitive values before the context
    reaches the model; context info reports `name`, `original_chars`,
    `included_chars`, `truncated` for each file.
- The prepared system message is inserted before the user messages and then
  scanned and masked again by the normal pipeline, so document text cannot
  bypass detection.
- `POST /ui/chat` return body includes `context` info. The browser shows the
  context badge/truncation state.

### Document workflow diagram (G)

```mermaid
flowchart TD
  A["Upload file in browser"] --> B["POST /ui/documents/process with base64"]
  B --> C["Auth and JSON object validation"]
  C --> D["Safe name and allowed extension check"]
  D -->|"bad"| E["400 unsupported_file_type or invalid_document"]
  D --> F["Decode base64 and check TIJORI_MAX_UPLOAD_BYTES"]
  F -->|"over"| G["413 payload_too_large"]
  F -->|"ok"| H{"Extract by kind"}
  H -->|"text/md"| I["UTF-8 decode with BOM handling"]
  H -->|"docx"| J["Zip XML paragraphs"]
  H -->|"doc"| K["soffice headless to text"]
  H -->|"pdf"| L["pdftotext layout, then per-page OCR for unusable pages"]
  H -->|"image"| M["Tesseract variants, PSM, OSD, deskew"]
  I --> N["Truncate to TIJORI_UI_MAX_EXTRACTED_CHARS"]
  J --> N
  K --> N
  L --> N
  M --> N
  N --> O["Detect, resolve overlaps, apply policy"]
  O -->|"blocked"| P["Return blocked, no masked text, exclude from context"]
  O -->|"masked or allowed"| Q["Return masked text and findings metadata"]
  Q --> R["Download masked DOCX or MD via /ui/export"]
  Q --> S["Optionally attach as masked chat context within budget"]
  S --> T["Gateway re-scans context in /ui/chat"]
```

---

## 13. Browser workspace and extension

### Workspace lifecycle and local persistence

- The welcome screen offers **Generate a new workspace** (calls
  `POST /ui/workspaces`; on localhost no key is needed, on a network bind an
  existing key is required) or **Enter with an existing client key** (validates
  via `GET /ui/keys` and opens that workspace's local record).
- A workspace id is a client key id such as `workspace-1a2b3c4d`. The raw key is
  shown once in a reveal modal and kept in `sessionStorage` for the tab. The
  workspace record is stored in IndexedDB under the key id, with a localStorage
  fallback.
- Stored record fields include conversations/messages, proofs, documents,
  outputs, provider settings (without the online API key), keys list view and
  masked tray. Theme and sidebar/proof UI state are browser-wide localStorage.
- The browser workspace data is local and unencrypted. The gateway never stores
  conversations or document text.

### Preflight and debounced typing

- Typing in the chat textarea starts a 400 ms debounce timer
  (`setTimeout(runPreflight, 400)`); each input resets the timer.
- `runPreflight()` sends `POST /ui/preflight` with
  `{messages: [{role: "user", content: text}]}` and the bearer key. A sequence
  number (`preflightSeq`) discards stale responses.
- The preflight card is hidden when there are no findings or only `allow`
  findings. Otherwise it shows “Sensitive data detected” with entity types and
  “Before masking: …” / “After masking: …” lines; a blocked preflight shows
  “Blocked - nothing will be sent”. It writes no audit row and creates no
  mask session.
- Preflight is only a preview. It never sends anything to a model.

### Automatic masking before sending

- Pressing Send (or Enter without Shift) calls `send()` with no confirmation
  click. The message goes to `POST /ui/chat`; the gateway runs the same detector,
  policy and masking, so the raw text is not sent to the provider even if the
  preflight card was not shown or was stale.
- If the policy blocks, `/ui/chat` returns 422 with entity types and the UI
  shows a blocked proof; nothing reaches the model.
- If online provider mode is selected, the browser requires an online API key
  and valid prefix before sending; otherwise it shows a local error.

### Gateway proof

`renderProof()` and the streaming event handling show:

- decision badge (`blocked`, `masked`, `allowed`) and restore warning if any;
- entity count chips per type;
- **Before masking** section: original user message with detected spans
  highlighted (safe DOM text nodes, no raw innerHTML for user text);
- **After masking** section: masked payload sent to the model with placeholders
  shown as chips/text;
- provider information/model from the request configuration;
- **Raw upstream reply** versus **Restored reply returned to you**;
- for blocked requests, a statement that nothing was sent upstream and the
  entity types only;
- the selected document context info if present.

The proof is stored in the workspace conversation record. It includes original
text for display, so it is local workspace data, not audit data.

### Documents, scope dialog, provider view and masked export

- **Documents view:** bulk upload with the accepted extensions; per-file result
  cards with original/masked text, findings highlights, warnings, `.docx`/`.md`
  downloads, context toggle, Remove; **Clear all documents**.
- **Outputs view:** masked documents and answer documents with `.docx`/`.md`
  download, Remove, **Clear all outputs**.
- **Scope dialog:** `openScope()` fetches `GET /ui/scope` and renders In scope —
  Masked, In scope — Blocked, Allowed by default, Not in scope and the note. No
  auth is required for the scope metadata.
- **Model provider view:** local/online cards; local base URL and model; online
  API key with automatic provider detection (OpenAI, OpenRouter, Groq, xAI;
  `sk-ant-` rejected); model list fetch; persists provider settings per
  workspace; online key only in sessionStorage.
- **Client keys view:** list keys, generate named keys, reveal new raw key once,
  revoke keys (last key cannot be revoked on non-localhost).
- **Masked-only export tray:** lists masked exchanges with timestamp, decision,
  entity types/counts, masked prompt sent upstream and masked upstream reply;
  per-entry selection, Select all/Select none, Export selected (.docx) through
  `/ui/export`. Raw prompts and restored replies are never included.
- **Long answers:** if `word_count > 500`, the chat shows a short preview,
  attempts an automatic `.docx` download once, and keeps `.docx` / `.md`
  download buttons.
- **PWA:** `manifest.webmanifest` with standalone display and icons; `sw.js`
  caches only `/static/` icons and fonts, never HTML or API responses.

### Extension side panel and bridge

- The side panel (`extension/sidepanel.js`) mirrors the workspace flow with its
  own storage: workspace gate, Chat, Documents, Keys, Model tabs, streaming
  `/ui/chat` replies with collapsible Gateway proof, masked session tray with
  `.docx` export, and optional host permission request for a custom gateway URL.
- It stores non-secret settings (gateway URL, per-workspace provider settings,
  masked tray) in `chrome.storage.local` keyed by workspace id, and client
  key/workspace id/online provider keys in `chrome.storage.session`. It uses
  the same `/ui/*` endpoints, so auth, detection, policy, masking, restoration
  and audit stay on the gateway.
- The side panel does not implement the web app's typing preflight card; it
  enforces masking on send through `/ui/chat` (or the bridge through `/ui/mask`).
- `background.js` validates messages from the extension's own pages or the
  two ChatGPT top-frame origins, limits bridge messages to 50 and text to
  100,000 chars, and calls `/ui/mask` or `/ui/restore` against the configured
  gateway using the stored session workspace key. It never accepts arbitrary
  origins. Errors map to static codes (`no_workspace`, `blocked`, `too_large`,
  `invalid_request`, `auth`, `gateway_error`, `session_unavailable`).
- `chatgpt-bridge.js` intercepts the composer send on `chatgpt.com` and
  `chat.openai.com`, asks the background worker to mask the prompt through
  `/ui/mask`, places the masked prompt in the composer, and only hands it to the
  page if placement succeeds. If masking fails, the gateway is unreachable, no
  workspace is signed in, or policy blocks, the prompt is not submitted and an
  error is shown; for a block only entity types are shown. When an assistant
  reply contains Tijori placeholders, it asks the background worker to restore
  them through `/ui/restore` for the same workspace and shows the restored
  reply in a local panel. Restoration works only while the in-memory session is
  alive (10 minutes default). Raw restored text stays in that local panel and is
  not written to browser storage. The bridge covers only the current composer
  prompt on those two origins, not earlier turns or other sites, and a ChatGPT
  DOM redesign can break it.

### Chat preflight and proof diagram (H)

```mermaid
flowchart TD
  A["User types or pastes in composer"] --> B["400 ms debounce"]
  B --> C["POST /ui/preflight"]
  C --> D["Detector and policy on throwaway vault"]
  D -->|"blocked"| E["Show Blocked - nothing will be sent"]
  D -->|"masked or has mask/block finding"| F["Show sensitive data card: Before masking and After masking"]
  D -->|"allowed only"| G["Hide preflight card"]
  F --> H["User presses Send, no confirmation click required"]
  E --> H
  G --> H
  H --> I["POST /ui/chat with provider and document context"]
  I --> J["Gateway re-runs detection, policy, masking"]
  J -->|"blocked"| K["422 entity types only, Gateway proof shows nothing sent"]
  J -->|"masked or allowed"| L["Forward masked payload to provider"]
  L --> M["Stream or return raw and restored reply"]
  M --> N["Gateway proof: Before masking, After masking, counts, decision, raw vs restored"]
```

### Extension flow diagram

```mermaid
flowchart LR
  subgraph ChatGPT["ChatGPT page (top frame only)"]
    Bridge["chatgpt-bridge.js"]
  end
  subgraph Extension["Extension"]
    Panel["Side panel"]
    BG["Background service worker"]
    LocalStore["storage.local: gateway, tray, provider settings"]
    SessionStore["storage.session: key, workspace, online key"]
  end
  Gateway["Tijori Lite gateway"]

  Panel -->|"UI API calls with bearer key"| Gateway
  Panel --> LocalStore
  Panel --> SessionStore
  Bridge -->|"mask or restore request"| BG
  BG --> SessionStore
  BG --> LocalStore
  BG -->|"POST /ui/mask or /ui/restore"| Gateway
  Gateway -->|"masked messages or restored text"| BG
  BG -->|"masked prompt or restored reply"| Bridge
```

---

## 14. Audit design

### SQLite schema

`tijori_lite/audit/log.py` creates:

```sql
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    key_id TEXT,
    entity_counts TEXT NOT NULL,
    decision TEXT NOT NULL,
    latency_ms REAL NOT NULL
);
```

`entity_counts` is a JSON object string such as `{"PAN":1,"EMAIL":2}`, written
with sorted keys and compact separators.

SQLite connection settings: `check_same_thread=False`, `timeout=30.0`,
`PRAGMA busy_timeout = 30000`, `journal_mode = WAL`, `synchronous = NORMAL`.
One connection is shared behind a `threading.Lock`. The parent directory is
created automatically unless the path is `:memory:` or starts with `file:`. On
`close()`, WAL is checkpointed (truncate) and the connection is closed.

### What is intentionally not stored

No prompt text, reply text, matched values, placeholders, originals, masks,
session ids or provider keys. The audit layer validates:

- `ts` must be non-empty ISO string or datetime; `None` becomes current UTC.
- `key_id` string or `None`.
- `entity_counts` must map known `ENTITY_TYPES` values to non-negative integers
  (booleans rejected).
- `decision` must be a valid `Decision`.
- `latency_ms` must be finite and non-negative.

Errors are static and never include the offending value.

### Decision values and write points

`Decision` values: `allowed`, `masked`, `blocked`, `rejected_auth`,
`rejected_invalid`, `rejected_oversize`, `rejected_detector_error`,
`upstream_error`.

Rows are written by the pipeline and UI service on every outcome that records:
success (`masked`/`allowed`), `blocked`, early rejections, detector/policy
errors and `upstream_error`. `/ui/mask` records success or rejection; a blocked
`/ui/mask` writes a `blocked` row before raising 422. `/ui/documents/process`
records `blocked`, `masked` or `allowed`, plus rejection/oversize/detector-error
rows. `/ui/workspaces` writes an `allowed` row for the new workspace. Preflight,
scope, restore, export, model listing and key management do not write rows.
Audit write failures log a static warning and do not fail the request.

Latency is measured from the request start (`time.perf_counter`) to just before
the audit insert, in milliseconds. The audit row is the last step before the
response is returned.

### CLI viewer

```bash
python -m tijori_lite.audit --db data/audit.db --tail 20
```

Prints a table with columns `id`, `ts`, `key_id`, `entity_counts`, `decision`,
`latency_ms`, newest first, then a row count. `--tail` must be ≥ 1. An empty
database prints “No audit records in …”.

### Privacy properties and limits

- Metadata-only means the audit log cannot reconstruct or replay a request. It
  can show that an entity type was seen and how often, not what the value was.
- `key_id` identifies the client key id, not the raw key.
- The database file is not encrypted at rest. File-system access to the audit
  DB or keys file is outside the gateway's control.
- The audit DB is one file for the single process; there is no per-tenant
  separation, retention policy or tamper-proof anchoring.

### Audit write points diagram (I)

```mermaid
flowchart TD
  A["Request start"] --> B{"Auth failure?"}
  B -->|"yes"| C["Audit rejected_auth"]
  B -->|"no"| D{"Oversize or bad JSON?"}
  D -->|"oversize"| E["Audit rejected_oversize"]
  D -->|"bad JSON or schema"| F["Audit rejected_invalid"]
  D -->|"valid"| G{"Detector or policy exception?"}
  G -->|"yes"| H["Audit rejected_detector_error"]
  G -->|"no"| I{"Block finding?"}
  I -->|"yes"| J["Audit blocked"]
  I -->|"no"| K{"Provider call"}
  K -->|"failed"| L["Audit upstream_error"]
  K -->|"ok"| M{"Any mask replacement?"}
  M -->|"yes"| N["Audit masked"]
  M -->|"no"| O["Audit allowed"]
  P["/ui/preflight, /ui/scope, /ui/restore, /ui/export, /ui/models, /ui/keys"] --> Q["No audit row"]
```

---

## 15. Security and privacy controls

### Hashed keys and constant-time comparison

- Only SHA-256 hex digests of client keys are stored in the keys file. The raw
  key is printed once by `genkey`, `POST /ui/keys` or `POST /ui/workspaces` and
  is not recoverable from the server.
- `verify_key()` hashes the presented key and compares against every stored
  digest with `hmac.compare_digest`, continuing through all entries instead of
  exiting early. One match id is returned.
- Key file writes are atomic (temporary file then `replace`), and the file is
  chmod `0600` where the OS allows.
- A non-localhost bind requires a non-empty keys file or startup fails.

### Fail-closed behavior

- Detector exceptions, policy processing exceptions, invalid policies, oversized
  bodies, invalid JSON/schema and block findings stop before the provider call.
- A detector returning or throwing during `/ui/mask`, `/ui/documents/process`,
  `/ui/preflight` or `/ui/chat` stops that operation with a static error.
- Missing neural extras when `TIJORI_NEURAL=1` stop startup rather than
  silently running rules only.
- The audit write is the one deliberate exception: its failure logs a warning
  and does not block the reply.

### Field allow-listing

- Only `model`, `temperature`, `max_tokens`, `n=1` and masked `messages` are
  forwarded. Every message is rebuilt with only `role` and `content`. Tools,
  functions, `tool_choice`, `stream=true` on `/v1`, `name`, `user`, `metadata`
  and all other unknown request fields are rejected or dropped.

### Metadata-only audit

- Schema columns have no text field; `entity_counts` is validated to known
  entity types and non-negative integer counts. No matched value can be stored
  in an audit row.

### Scope-bound restoration

- Request vaults are per request; a placeholder issued for request A is not
  restored by request B, even with the same client key.
- Browser sessions are bound to `key_id` and TTL; wrong-key sessions return the
  same 404 as unknown sessions. Expired sessions return 410.
- `Vault` refuses pickling and hides its mapping from `repr`/`str`.
- Restore is single-pass and only replaces exact issued tokens; never-issued or
  lookalike tokens stay as text. `unrestored_warning` reports only types and
  counts.

### No sensitive values in logs, errors or audit

- Detector exceptions use static messages; policy errors name keys, not values;
  upstream logs include only exception class name or status code; the unhandled
  error handler logs only the exception class name.
- API error bodies use static messages and, for a block, sorted entity types
  only.
- Acceptance test 9 checks logs, audit rows and error responses for synthetic
  canary values.

### Local vs provider retention boundaries

- Gateway-side vaults are memory only. Browser workspace data is local and
  unencrypted in IndexedDB or `chrome.storage.local`; raw client keys and online
  provider keys are session-only.
- Local provider: text stays on the machine network boundary, but the local
  model server's own logs/retention are outside the gateway's control.
- Online provider: the masked payload and provider key leave the machine. The
  provider's retention and use are outside the gateway's control. Text that was
  not detected or was allowed by policy is sent as written.

### What these controls do not establish

They do not establish compliance with any law or standard, do not make the
system penetration-test certified, and do not guarantee that every sensitive
value is detected. See Section 18.

---

## 16. Testing and evaluation

### Test layers

| Layer | Location | What it verifies |
|---|---|---|
| Detection unit tests | `tests/detection/` | Pattern matching, validators (Verhoeff, GSTIN checksum, PAN/IFSC/UPI/mobile/email/JWT), document-field labels and layouts, free-prose PERSON rules, neural adapter wiring and skip behaviour, fixture integrity, imports. |
| Policy tests | `tests/policy/` | Policy loading, schema validation, duplicate/unknown keys, invalid actions, startup failure. |
| Masking tests | `tests/masking/` | Overlap resolution, policy application, placeholder format, vault restore boundaries, pipeline shape. |
| Audit tests | `tests/audit/` | Audit schema, validation, fetch order, CLI formatting, eval harness shape and metrics. |
| API tests | `tests/api/` | Auth, size limits, schema, endpoint behaviour, UI routes, preflight/scope, mask/restore sessions, workspaces, streaming provider, packaging. |
| Leak/canary tests | `tests/leak/` | Canary values do not appear in logs, errors, audit rows or upstream payloads for the paths tested; scan helper checks. |
| Integration/acceptance | `tests/integration/` | The 10 acceptance checks T1–T10 against the real modules and mock provider; AgentMail adapter tests. |
| UI/workspace tests | `tests/api/test_ui_*.py` | Served HTML/CSS labels, proof panels, scope modal, preflight route, workspaces, static assets. |

Tests use loopback servers or fakes only; no external network calls. The
optional neural tests use `pytest.importorskip("presidio_analyzer")` and
`pytest.importorskip("gliner")` and are the two skipped tests when those extras
are not installed.

### Acceptance checks T1–T10

| ID | File test | What it verifies |
|---|---|---|
| T1 | `test_acceptance_01_401_means_zero_upstream_calls` | Wrong bearer key gives `401` and the mock provider receives nothing. |
| T2 | `test_acceptance_02_413_means_zero_upstream_calls` | Body over `max_body_bytes` gives `413` and zero upstream calls. |
| T3 | `test_acceptance_03_block_rule_gives_422_and_zero_upstream_calls` | PEM private key under block policy gives `422` with `entity_types == ["PEM_PRIVATE_KEY"]` and zero upstream calls. |
| T4 | `test_acceptance_04_bad_verhoeff_is_not_aadhaar` | A valid Verhoeff Aadhaar is detected; a number with a changed check digit is not detected and reaches the mock provider without an Aadhaar placeholder. |
| T5 | `test_acceptance_05_mock_provider_never_receives_originals` | With a mask policy for secrets, the mock provider body contains no synthetic PAN, Aadhaar, GitHub token, OpenAI key or PEM body; placeholders appear and the reply restores originals. |
| T6 | `test_acceptance_06_placeholder_never_issued_is_untouched` | A token never issued by a vault is left untouched in the reply. |
| T7 | `test_acceptance_07_request_b_cannot_restore_request_a_placeholder` | Request B cannot restore request A's placeholder; B gets its own placeholder and only its own PAN is restored. |
| T8 | `test_acceptance_08_detector_exception_rejects_locally` | A detector exception gives a generic `500 detection failed`, no canary in the response, zero upstream calls, and one `rejected_detector_error` audit row. |
| T9 | `test_acceptance_09_no_matched_values_in_logs_audit_or_errors` | Synthetic canary values do not appear in logs, audit rows or error bodies across success, oversize and blocked paths. |
| T10 | `test_acceptance_10_invalid_policy_file_stops_startup` | An unknown entity type and a missing policy file both raise `PolicyError` during app startup. |

### Current verified result

- `.venv/bin/python -m pytest -q`: **617 passed, 2 skipped in 4.11s** on the
  last verified run in this workspace.
- The two skipped tests are the optional neural tests that require
  `presidio_analyzer` and `gliner`; the tests use `pytest.importorskip` and are
  not installed in the default environment.
- `.venv/bin/ruff check .`: **All checks passed!**

### Synthetic detector evaluation

From `eval/REPORT.md` / `eval/results.json`, generated with the real
`build_detector(neural=False)` on `tests/detection/fixtures/synthetic_samples.jsonl`:

- Corpus: **286 rows**, **210 gold spans**, tags `code`, `hinglish`, `json`,
  `near_miss`, `plain`. Each of the 14 patterned entity types has 15 gold spans.
- Matching rule: same entity type and span IoU ≥ 0.5; one-to-one greedy match.
- Overall: 210 predicted, 210 TP, 0 FP, 0 FN, precision 100.0%, recall 100.0%,
  F1 100.0%, 95% Wilson interval **98.2%–100.0%** for both precision and recall.
- Per entity type: each of the 14 types has 15 gold and 15 predicted, P/R/F1
  100.0%, 95% interval **79.6%–100.0%**.
- Slices: `plain` 57 gold (P/R/F1 100.0%, CI 93.7–100.0), `hinglish` 57 gold
  (100.0%, CI 93.7–100.0), `json` 52 gold (100.0%, CI 93.1–100.0), `code` 44
  gold (100.0%, CI 92.0–100.0), `near_miss` 0 gold (0 predicted; P/R/F1 0.0,
  CI 0.0–100.0 — no items, not a score).
- Deterministic latency on the reporting machine (286 calls): median **0.04 ms**,
  p95 **0.08 ms**, max **0.21 ms**. Percentiles are nearest-rank; wall-clock
  values are not comparable across hosts.
- Errors: 0. The optional neural path was not measured.

### Baseline evaluation distinction

The numbers above are the current Tijori Lite rule-detector evaluation. An older
version of the project shipped evaluation numbers from a stand-in
`FakeDetector` before the real detection package was integrated. Those historical
stand-in numbers were: 10 gold spans, 8 TP, 1 FP, 2 FN, precision 88.9% (95% CI
56.5%–98.0%), recall 80.0% (95% CI 49.0%–94.3%), F1 84.2%, and latency median
0.08 ms, p95 0.13 ms over 10 calls. They describe a stand-in, not the current
detector, and must not be quoted as Tijori Lite results. The fix log records
that the old numbers were replaced when the real detector was wired in.

### Interpretation limit

The evaluation corpus is tiny, synthetic and highly regular, and the rule
detector scores perfectly on fixtures written alongside it. That is not
evidence that arbitrary text is fully covered. Real traffic, adversarial
obfuscation, other languages, document layouts, OCR noise and the optional
neural path are not evaluated. Read the confidence intervals and
`LIMITATIONS.md` before using any number.

### Test/evaluation summary

| Item | Result |
|---|---|
| pytest | 617 passed, 2 skipped (optional neural extras) |
| ruff | All checks passed |
| Acceptance T1–T10 | Covered by `tests/integration/test_acceptance.py` |
| Synthetic corpus | 286 rows, 210 gold spans |
| Overall P/R/F1 | 100.0% / 100.0% / 100.0%, 95% Wilson CI 98.2%–100.0% |
| Per-entity CI | 79.6%–100.0% (15 gold per type) |
| Latency | median 0.04 ms, p95 0.08 ms, max 0.21 ms |
| Neural path | Not measured; tests skipped without extras |
| Old stand-in baseline | 10 gold, P 88.9%, R 80.0%, F1 84.2% — historical only |

---

## 17. Complete Mermaid diagram set

The diagrams are embedded in their sections above:

| ID | Title | Section |
|---|---|---|
| A | Overall architecture | 4 |
| B | End-to-end request pipeline | 10 |
| C | Input validation flow | 7 |
| D | Policy decision flow | 8 |
| E | Masking/restoration and vault fail-closed lifecycle | 9 |
| F | Online provider vs local/offline provider flow with trust boundary | 11 |
| G | Document upload/extraction/masking workflow | 12 |
| H | Browser chat preflight and Gateway proof flow | 13 |
| I | Audit write points | 14 |
| J | Sequence diagram for one online request and one local request | 4 |

**Note on J.** The Section 4 sequence diagram shows one online request and one
local request in separate `alt` branches. Both branches run the same auth,
validation, detection, policy, masking, restoration and audit steps. The online
branch sends the provider key header; the local branch sends `keep_alive` to
the localhost provider, as described in Section 11. For a compact
online-vs-local trust-boundary picture, see diagram F in Section 11.

---

## 18. Limitations and non-goals

- **Supported entity types only.** Detection covers the 18 entity types in
  `ENTITY_TYPES` and nothing else. Card numbers, bank account numbers, passport,
  voter ID and driving licence numbers, PIN codes, IP/device identifiers,
  arbitrary passwords/passphrases, non-Indian phone numbers and unlabelled
  free-prose addresses/DOB/gender are out of scope. Any unrecognized value can
  reach the provider.
- **Free-prose PERSON heuristics.** Single-word names without an explicit cue
  phrase are not detected; lowercase names outside explicit cue phrases are
  missed; names containing stopwords are missed; capitalized phrases can be false
  positives; names in scripts without case may not match the capitalization
  requirement; repeats are only for multi-word names. The optional neural path
  is not measured.
- **Checksum side effects.** Regex candidates that fail validation (for example
  a wrong Verhoeff digit) are not masked; conversely a non-sensitive value that
  satisfies a checksum/shape can be masked. `AWS_SECRET_KEY` depends on nearby
  context words and can miss secrets without context or flag unrelated 40-char
  strings near that context. IFSC is structural only.
- **Synthetic evaluation.** The 286-row / 210-span corpus is hand-written and
  regular; perfect scores on it do not predict real-world performance. No real
  traffic, adversarial evasion, homoglyphs, encodings, splitting tricks or
  broad language coverage were evaluated.
- **Single-process local deployment.** Static API keys only, one process, one
  SQLite audit file, one policy for all keys. No multi-tenancy, rate limiting,
  key rotation, per-key scope, retries, failover, horizontal scaling or high
  availability.
- **No encryption at rest.** Keys file, audit DB and browser workspace records
  are plain files/storage. Anyone with file-system or browser-profile access can
  read them; protect the device and profile yourself.
- **Audit is metadata only.** It cannot replay or prove what a request
  contained. Audit write failures are logged but do not block replies.
- **OCR/document limits.** OCR accuracy depends on image quality, Tesseract
  language packs and ffmpeg availability. PDF OCR covers only the first 50
  pages needing OCR. Extraction caps at `TIJORI_UI_MAX_EXTRACTED_CHARS`, upload
  caps at `TIJORI_MAX_UPLOAD_BYTES`, and context caps at
  `TIJORI_UI_CONTEXT_CHARS`; text beyond the caps is not scanned. Legacy `.doc`,
  PDF and image tools come from the host and may be missing. OCR can miss or
  misread values, and warnings ask the user to check the original.
- **Provider-side retention is outside gateway control.** Once the masked
  payload leaves the machine, provider logging, retention, training and access
  are governed by the provider. Local providers have their own local logging
  and retention. Text not detected or allowed by policy is sent as written.
- **Streaming and protocol limits.** `/v1/chat/completions` is non-streaming and
  text only. `/ui/chat` streams over SSE and has one non-streaming retry when a
  provider rejects stream mode. Tools, function calling, images, audio, files
  and non-text parts are unsupported. Prompt injection and tool/MCP behaviour
  are not inspected.
- **Extension limits.** The side panel is Chromium Manifest V3 only (no Firefox
  variant). The ChatGPT bridge works only on `chatgpt.com` and
  `chat.openai.com`, only for the current composer prompt, depends on page DOM
  selectors, and can break if ChatGPT changes. Restored bridge replies stay in
  a local panel; if the mask session expired or the workspace changed,
  restoration fails and the masked reply is shown.
- **No legal compliance or complete leak-prevention claim.** The scope note in
  `ui_service.py` says it directly: “This is what the policy and detector cover.
  It is not a legal compliance guarantee.” No certification, penetration test,
  SLA, uptime history or cost measurement exists. The project was not fuzzed or
  red-teamed.

---

## 19. Quick-reference tables

### Entity type → detector → validation → default action

| Entity type | Detector | Validation | Default action |
|---|---|---|---|
| `AADHAAR` | Regex + separators | 12 digits, first 2–9, Verhoeff | mask |
| `PAN` | Regex + optional separators | 10 chars, 4th letter in `ABCFGHLJPTK` | mask |
| `GSTIN` | Regex (uppercase) | State code, embedded PAN valid, entity char, `Z`, mod-36 checksum | mask |
| `IFSC` | Regex | Exact 11-char shape | mask |
| `UPI_ID` | Regex from PSP allow-list (IGNORECASE) | Local-part rules, provider in 28-handle allow-list | mask |
| `IN_MOBILE` | Regex | Strip prefix/spaces, 10 digits, first 6–9 | mask |
| `EMAIL` | Regex | Full shape, local ≤64, dot rules | allow |
| `AWS_ACCESS_KEY` | Regex | None | block |
| `AWS_SECRET_KEY` | Regex 40 chars + context window | Context keyword within 80 chars | block |
| `GITHUB_TOKEN` | Regex | None | block |
| `OPENAI_KEY` | Regex | None | block |
| `ANTHROPIC_KEY` | Regex | None | block |
| `JWT` | Regex | 3 parts, header `eyJ`, base64url JSON object | mask |
| `PEM_PRIVATE_KEY` | Regex with DOTALL and label backreference | None | block |
| `PERSON` | Labels/layout + prose cues + capitalized runs + optional neural | Name token/stopword/capitalization/length/overlap rules | mask |
| `ADDRESS` | Labels + continuation lines | 3–600 chars, alphanumeric, stop lines | mask |
| `DOB` | Labels + date regex | Valid calendar date, year 1900–2100 | mask |
| `GENDER` | Labels + standalone token in document context | Whole-token regex, single letters only after label | mask |

`AWS_SECRET_KEY` and the other secrets have no separate validator; the regex
and, where noted, context/overlap checks are the validation. All entity types
are additionally subject to overlap resolution, repeat propagation for masked
values, and policy action lookup.

### Endpoint → purpose

| Method and path | Purpose | Auth? | Audit row? |
|---|---|---|---|
| `GET /` | Browser workspace app HTML (no-cache). | No | No |
| `GET /manifest.webmanifest` | PWA manifest. | No | No |
| `GET /sw.js` | Service worker. | No | No |
| `GET /healthz` | `{"status":"ok"}`. | No | No |
| `GET /ui/status` | `auth_enabled`, key count, `ui_context_chars`. | No | No |
| `GET /ui/keys` | List key ids and current key id. | If enabled | No |
| `POST /ui/keys` | Generate a named client key; raw key returned once. | If enabled | No |
| `POST /ui/workspaces` | Create a workspace key; localhost self-service, network bind requires auth. | Conditional | Yes (`allowed`) |
| `DELETE /ui/keys/{key_id}` | Revoke a client key; refuses last key on network bind. | If enabled | No |
| `POST /ui/models` | Fetch local `/api/tags` or online `/v1/models`. | If enabled | No |
| `POST /v1/chat/completions` | OpenAI-compatible non-streaming masked chat completion. | If enabled | Yes |
| `POST /ui/documents/process` | Extract, detect, mask/block a document. | If enabled | Yes |
| `POST /ui/chat` | Browser chat with document context, optional SSE, trace/preview. | If enabled | Yes |
| `POST /ui/mask` | Mask messages locally, create short-lived session, no model call. | If enabled | Yes |
| `POST /ui/restore` | Restore placeholders for a same-key mask session. | If enabled | No |
| `GET /ui/scope` | In-scope/out-of-scope metadata from current policy. | No | No |
| `POST /ui/preflight` | Preview detection and masking without model, session or audit. | If enabled | No |
| `POST /ui/export` | Build `.docx`, `.md` or `.txt` attachment from supplied content. | If enabled | No |

### Config / environment variable → purpose

| Variable | Default | Purpose |
|---|---|---|
| `TIJORI_HOST` | `127.0.0.1` | Bind address. Non-localhost requires a non-empty keys file. |
| `TIJORI_PORT` | `8080` | Listen port. Launcher picks the next free port if busy. |
| `TIJORI_KEYS_FILE` | `config/keys.yaml` | YAML/JSON list of `{id, sha256}` client keys. |
| `TIJORI_POLICY_PATH` | `config/policy.yaml` | YAML policy. Invalid/missing stops startup. |
| `TIJORI_AUDIT_DB` | `data/audit.db` | SQLite audit database path. |
| `TIJORI_UPSTREAM_URL` | `http://localhost:9000` | Server-side provider base URL (no `/v1` needed). |
| `TIJORI_UPSTREAM_API_KEY` | empty | Bearer token for server-side provider; empty sends no Authorization header. |
| `TIJORI_MAX_BODY_BYTES` | `1000000` | Max JSON/request body bytes; larger returns 413. |
| `TIJORI_NEURAL` | `0` | `1` enables optional Presidio/GLiNER PERSON detector; missing extras stop startup. |
| `TIJORI_UPSTREAM_TIMEOUT` | `180` | Provider timeout in seconds (connect capped at 30). |
| `TIJORI_MAX_UPLOAD_BYTES` | `5000000` | Max decoded size of one uploaded document. |
| `TIJORI_UI_MAX_EXTRACTED_CHARS` | `200000` | Max extracted characters per document scanned/masked. |
| `TIJORI_UI_CONTEXT_CHARS` | `12000` | Chat document-context character budget. |
| `TIJORI_BROWSER` | empty | Launcher override for the Chromium browser path to open in app mode. |
| `AGENTMAIL_API_KEY` | empty | Optional AgentMail adapter key; unused by proxy routes. |

The launcher also accepts `--host`, `--port` and `--no-browser`; `TIJORI_HOST`
and `TIJORI_PORT` supply defaults.

### Audit field → meaning

| Field | Type | Meaning |
|---|---|---|
| `id` | INTEGER PK | Auto-increment row id. |
| `ts` | TEXT | UTC ISO-8601 timestamp with milliseconds and `Z` (or caller-supplied string). |
| `key_id` | TEXT nullable | Client key id, or `NULL` for unauthenticated localhost calls or auth failures. |
| `entity_counts` | TEXT | JSON object mapping known entity types to non-negative integer counts, including allowed findings. |
| `decision` | TEXT | One of `allowed`, `masked`, `blocked`, `rejected_auth`, `rejected_oversize`, `rejected_invalid`, `rejected_detector_error`, `upstream_error`. |
| `latency_ms` | REAL | Non-negative finite milliseconds from request start to audit. |

### Technology → role

| Technology | Role |
|---|---|
| Python 3.11+ | Backend language. |
| FastAPI | Routes, static serving, SSE, error handling. |
| Uvicorn | ASGI server. |
| httpx | Provider HTTP and SSE client. |
| Pydantic v2 | Installed dependency; request validation is manual Python. |
| PyYAML | Safe policy/keys parsing. |
| SQLite | Metadata-only audit log. |
| `re`, `datetime`, `base64`, `json` | Detection, DOB validation, JWT header parsing, serialization. |
| Presidio / GLiNER | Optional PERSON neural backends, lazily imported. |
| `pdftotext`, `pdfinfo`, `pdftoppm`, `tesseract`, `ffmpeg`, `soffice` | Host document extraction and OCR pipeline. |
| `zipfile`, `xml.etree.ElementTree` | DOCX read and minimal DOCX write. |
| Plain HTML/CSS/JS + IndexedDB + Cache API | Browser workspace, local persistence, PWA shell. |
| Manifest V3 side panel + content script + service worker | Chromium extension and ChatGPT composer bridge. |
| pytest / ruff | Tests and lint. |
| setuptools / zip build | Package and extension packaging. |
| Docker / Compose | Demo deployment with gateway and mock provider. |

### Failure mode → response → upstream called?

| Failure mode | Response | Upstream called? | Audit decision |
|---|---|---|---|
| Missing/invalid bearer key | 401 `invalid_api_key` | No | `rejected_auth` |
| Body over limit | 413 `payload_too_large` | No | `rejected_oversize` |
| Invalid UTF-8/JSON | 400 `invalid_json` | No | `rejected_invalid` |
| Unsupported schema (`stream=true` on `/v1`, tools, non-text part, `n != 1`, bad role/content/model/temperature/max_tokens) | 400 `invalid_request` | No | `rejected_invalid` |
| Policy block | 422 `blocked`, `entity_types` only | No | `blocked` |
| Detector exception | 500 `detection failed` (`detector_error`) | No | `rejected_detector_error` |
| Policy processing exception | 500 `policy processing failed` (`policy_error`) | No | `rejected_detector_error` |
| Invalid/missing policy or keys file at startup | Startup failure (`PolicyError` / RuntimeError) | No app | No row |
| Neural enabled but extras missing | Startup failure (`DetectorError`) | No app | No row |
| Provider HTTP error/timeout/invalid JSON | 502 `upstream_unavailable` with static guidance | Yes (masked payload sent) | `upstream_error` |
| Stream rejected with 400/415/422/501 before content | One non-streaming retry; if that fails, 502 | Yes | `upstream_error` on failure |
| Stream error mid-response | SSE `error` event with partial restored reply | Yes | `upstream_error` |
| Audit write failure | Request still returns; warning logged | Depends on stage | Row missing |
| Bad document extension/base64/empty | 400 `unsupported_file_type` / `invalid_document` / extraction error | No document forwarded to model | `rejected_invalid` |
| Document too large | 413 `payload_too_large` | No model call | `rejected_oversize` |
| `/ui/restore` unknown/wrong-key session | 404 `session_not_found` | No | No row |
| `/ui/restore` expired session | 410 `session_expired` | No | No row |
| `/ui/chat` invalid provider settings | 400 `invalid_provider` | No model call | `rejected_invalid` |
| Unhandled route exception | 500 `internal_error`, class name logged | Unknown/stopped | Depends |

---

*End of document. For setup and usage, see `README.md`, `SETUP.md` and
`docs/USAGE.md`. For the full limitation list, see `LIMITATIONS.md`.*
