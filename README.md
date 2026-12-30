# Tijori Lite

Tijori Lite is a small self-hosted proxy with an OpenAI-compatible endpoint:
`POST /v1/chat/completions` and `GET /healthz`. It is non-streaming and
text-only. It finds a fixed list of Indian identifiers and secrets in request
text, applies a YAML policy (`mask` / `block` / `allow`), forwards only
allow-listed masked fields to an upstream model provider, restores placeholders
in the reply for that same request, and writes one metadata-only SQLite audit
row. It fails closed: detector errors, invalid policies and oversized bodies
stop the request before anything is forwarded.

Read [LIMITATIONS.md](LIMITATIONS.md) before relying on it. This is a small
project, not a finished product. It does not claim compliance with any law or
standard, and it does not claim to prevent all leaks.

## Request flow

1. Authenticate `Authorization: Bearer <key>` against hashes in the keys file
   (401 on failure).
2. Enforce `TIJORI_MAX_BODY_BYTES` on Content-Length and on bytes read (413).
3. Parse JSON and validate the supported subset: `stream=true`, non-text
   content parts, tools and `n != 1` get 400. Unknown fields such as `name`,
   `user`, `metadata` and `tools` are dropped and never forwarded.
4. For every message (`system`, `user`, `assistant`; content string or list of
   text parts), run the detector on the text. Any detector exception returns a
   generic 500 and nothing is forwarded.
5. Apply policy with one `Vault` per request. A `block` finding returns 422 with
   entity types only (never values) and nothing is forwarded. `mask` replaces
   values with `<TJ_{ENTITY_TYPE}_{n}_{nonce}>`.
6. Forward only `model`, `messages` (masked text), `temperature`, `max_tokens`
   and `n=1` to `TIJORI_UPSTREAM_URL + /v1/chat/completions`. An empty
   `TIJORI_UPSTREAM_API_KEY` sends no Authorization header.
7. Restore only placeholders issued by this request's vault in
   `choices[].message.content`. Unknown placeholders are left as they are.
8. Write one audit row for every outcome (allowed, masked, blocked, rejected
   auth/invalid/oversize/detector error, upstream error). The table has only
   `id`, `ts`, `key_id`, `entity_counts`, `decision`, `latency_ms`.

## Supported and unsupported

Supported:

- `POST /v1/chat/completions` (non-streaming) and `GET /healthz`
- Browser app at `GET /` (plain HTML and JavaScript, installable PWA): welcome
  screen to generate a new workspace or enter an existing client key, workspace
  persistence in this browser (IndexedDB), multiple conversations, streaming
  browser chat with a moment-by-moment Gateway proof (before masking, masked
  payload sent upstream, policy decision, raw vs restored reply), bulk document
  upload (PDF/DOC/DOCX/TXT/MD/JPG/JPEG/PNG) with masked-document downloads,
  document context for chat, and answer documents (answers over 500 words are
  delivered as downloadable documents instead of long chat messages). Also
  includes collapsible sidebar, document/output removal, model-provider
  switching, in-browser client-key management, a masked-only select-and-export
  `.docx` tray, and light/dark/system theme. Uploaded files and workspace chat
  text stay in the browser workspace; the gateway does not store them.
- Message roles `system`, `user`, `assistant`
- Content as a string or a list of `{"type": "text", "text": "..."}` parts
- `model`, `temperature`, `max_tokens`, `n=1`
- Rule detection for: `AADHAAR` (Verhoeff), `PAN`, `GSTIN` (checksum), `IFSC`,
  `UPI_ID`, `IN_MOBILE`, `EMAIL`, `AWS_ACCESS_KEY`, `AWS_SECRET_KEY` (needs
  context keyword), `GITHUB_TOKEN`, `OPENAI_KEY`, `ANTHROPIC_KEY`, `JWT`,
  `PEM_PRIVATE_KEY`, plus document-field detection for `PERSON` (holder and
  father/mother/spouse/guardian names), `ADDRESS`, `DOB` and `GENDER` from
  labels and common ID-card layouts. Free-prose `PERSON` detection also covers
  common self-identification phrases and multi-word capitalized name sequences
  in chat text. Optional neural `PERSON` detection is available when the
  `neural` extra is installed and `TIJORI_NEURAL=1`.
- Policy actions `mask`, `block`, `allow` per entity type with a default action
- Mock provider for local tests and demos
- Local Ollama support (for example `qwen2.5:3b` at `http://localhost:11434`)

Unsupported:

- Streaming on `/v1/chat/completions` (`stream=true` gives 400; the browser
  `/ui/chat` endpoint streams over SSE)
- Images, audio, files, non-text content parts (400)
- Tool/function calling (400)
- Fields outside the allow-list (`name`, `user`, `metadata`, etc. are dropped)
- `n` other than 1 (400)
- Responses/embeddings/models endpoints, retries, failover, tenancy, key
  rotation, rate limits, encryption at rest

## Quick start

See [SETUP.md](SETUP.md) for Linux and Windows PowerShell steps, all environment
variables, Ollama setup, mock-provider mode, the sample request and common
errors. See [docs/USAGE.md](docs/USAGE.md) for the day-to-day usage guide
(requests, browser chat page, policy changes, audit log, evaluation and
troubleshooting), and [docs/EXTENSION.md](docs/EXTENSION.md) for the browser
extension (workspaces, masked session tray, `.docx` export and the optional
ChatGPT composer bridge).

Minimal Linux path:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
python -m tijori_lite.auth genkey --id demo --out config/keys.yaml
export TIJORI_API_KEY='key-...'
export TIJORI_UPSTREAM_URL=http://localhost:11434
export TIJORI_UPSTREAM_TIMEOUT=180
uvicorn tijori_lite.app:app --host 127.0.0.1 --port 8080
python scripts/sdk_smoke.py
```

## Policy example

The policy is YAML at `TIJORI_POLICY_PATH` (default `config/policy.yaml`):

```yaml
version: 1
default_action: mask
entities:
  AADHAAR: mask
  PAN: mask
  GSTIN: mask
  IFSC: mask
  UPI_ID: mask
  IN_MOBILE: mask
  EMAIL: allow
  JWT: mask
  PERSON: mask
  ADDRESS: mask
  DOB: mask
  GENDER: mask
  PEM_PRIVATE_KEY: block
  AWS_ACCESS_KEY: block
  AWS_SECRET_KEY: block
  GITHUB_TOKEN: block
  OPENAI_KEY: block
  ANTHROPIC_KEY: block
```

`version` must be `1`. Unknown entity types, invalid actions, duplicate keys and
unknown top-level keys raise `PolicyError` and stop startup. Error messages name
the key, never a value from the file.

## Running tests

```bash
python -m pytest -q
ruff check .
```

Tests use local loopback servers or fakes only; they do not call external
services. The two optional neural tests skip when Presidio/GLiNER are not
installed. The 10 acceptance checks are in
`tests/integration/test_acceptance.py`.

## Evaluation

The evaluation harness can run on the synthetic corpus:

```bash
python -m eval.run_eval --out-dir eval
```

It writes `eval/results.json` and `eval/REPORT.md`. The shipped report was
regenerated with the real rule detector on the synthetic corpus; the corpus is
tiny and hand-written, so read the confidence intervals and
[LIMITATIONS.md](LIMITATIONS.md) before comparing anything.

## Known limitations

See [LIMITATIONS.md](LIMITATIONS.md) for the full list. Key points:

- Detection covers only the listed entity types and is evaluated on a synthetic
  corpus, not real traffic.
- Adversarial evasion (obfuscation, spacing, encodings, homoglyphs) was not
  tested.
- Text that was not detected still reaches the upstream provider.
- Rule-based `PERSON`, `ADDRESS`, `DOB` and `GENDER` detection relies on visible
  document labels, common card layouts, or (for `PERSON` only) heuristics for
  self-identification phrases and multi-word capitalized names in free prose.
  Single-word names without an explicit cue phrase and unlabelled addresses in
  free prose may still be missed, and capitalized phrases can be false
  positives; the optional neural `PERSON` path exists for extra name detection
  but was not measured.
- Static keys only, single process, one SQLite audit file, no tenancy or key
  rotation, no encryption at rest.
- Audit rows hold metadata only (counts, decision, latency), so requests cannot
  be replayed from the audit log.
- No compliance, certification or uptime claim is made.
