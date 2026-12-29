# Using Tijori Lite

This is the day-to-day usage guide. For a fresh install, see
[`SETUP.md`](../SETUP.md). For the full list of things this project does not
do, see [`LIMITATIONS.md`](../LIMITATIONS.md).

Tijori Lite is a small local proxy that exposes:

- `POST /v1/chat/completions` — non-streaming, text-only OpenAI-style endpoint
- `GET /healthz` — returns `{"status":"ok"}`
- `GET /` — a small browser chat page

Requests pass through authentication, detection, policy and masking before
being forwarded upstream. The reply is restored for that request only, and one
metadata-only audit row is written.

## 1. Start the proxy

You need two processes: an upstream provider and the proxy.

### Option A: mock provider (no model download)

Terminal 1:

```bash
python -m mock_provider --port 9000
```

Terminal 2:

```bash
export TIJORI_UPSTREAM_URL=http://localhost:9000
export TIJORI_UPSTREAM_API_KEY=
export TIJORI_KEYS_FILE=config/keys.yaml
export TIJORI_POLICY_PATH=config/policy.yaml
uvicorn tijori_lite.app:app --host 127.0.0.1 --port 8080
```

The mock provider echoes `[mock] ` plus the last user message. Inspect what it
received with:

```bash
curl -s http://localhost:9000/_received
```

Clear the received list with `curl -X DELETE http://localhost:9000/_received`.

### Option B: local Ollama

Install Ollama and pull `qwen2.5:3b` (see [`SETUP.md`](../SETUP.md)), then:

```bash
export TIJORI_UPSTREAM_URL=http://localhost:11434
export TIJORI_UPSTREAM_API_KEY=
export TIJORI_UPSTREAM_TIMEOUT=180
uvicorn tijori_lite.app:app --host 127.0.0.1 --port 8080
```

Use `http://localhost:11434` with no `/v1` suffix; the client appends
`/v1/chat/completions`. CPU replies can be slow on the first request.

### Option C: Docker Compose

The demo stack runs the proxy on `0.0.0.0:8080` and the mock provider. Create a
keys file in the data volume first because the proxy refuses to start on a
non-localhost address without one:

```bash
cp .env.example .env
docker compose run --rm --no-deps tijori \
  python -m tijori_lite.auth genkey --id demo --out /data/keys.yaml
docker compose up --build --detach
```

`docker compose down` stops the stack.

### Client key

`config/keys.yaml` stores `{id, sha256}` entries; the raw key is printed once.
Generate one with:

```bash
python -m tijori_lite.auth genkey --id demo --out config/keys.yaml
```

On localhost with no keys file, authentication is disabled and a warning is
logged. On any non-localhost bind address, a missing or empty keys file stops
startup.

## 2. Make a request

Set the key printed by `genkey`:

```bash
export TIJORI_API_KEY='key-...'
```

### curl

```bash
curl -sS http://127.0.0.1:8080/v1/chat/completions \
  -H "Authorization: Bearer $TIJORI_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"mock-model","messages":[{"role":"user","content":"Mera PAN ABCPE1234F hai."}]}'
```

The upstream receives a placeholder such as `<TJ_PAN_1_ab12cd>`. The proxy
restores the original fake PAN in the reply returned to you.

### OpenAI Python SDK

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8080/v1",
    api_key="key-...",
)
reply = client.chat.completions.create(
    model="mock-model",
    messages=[{"role": "user", "content": "Mera PAN ABCPE1234F hai."}],
)
print(reply.choices[0].message.content)
```

A ready-made check is included:

```bash
export TIJORI_API_KEY='key-...'
export TIJORI_SMOKE_BASE_URL=http://127.0.0.1:8080/v1
export TIJORI_SMOKE_MODEL=mock-model   # or qwen2.5:3b for Ollama
python scripts/sdk_smoke.py
```

### Browser workspace app

Open `http://127.0.0.1:8080/` in a browser. A workspace is tied to a client key
and keeps its own conversations, documents, outputs, provider settings and
masked export tray in this browser.

- **Welcome screen**: choose **Generate a new workspace** to create a fresh
  client key and blank workspace. On localhost this works without an existing
  key; on a network bind it requires an already-authenticated key. The raw key
  is shown once; only a SHA-256 hash is stored in the keys file. Or enter an
  existing key under **Enter with an existing client key** to restore that
  workspace's saved browser data. Raw keys stay in session storage for the
  browser tab only.
- **Sidebar**: collapsible on desktop and an off-canvas tray on narrow screens.
  It contains the workspace menu, **New chat**, the conversation list,
  **Documents**, **Outputs**, **Client keys**, **Model provider**, the masked
  export tray, active provider/access cards, and a Light/Dark/System theme
  switch. Theme preference is browser-wide; workspace data is stored locally in
  IndexedDB and never on the gateway.
- **Chat**: write a message and choose which non-blocked documents are attached
  with the context chips; the bottom composer shows the active model pill.
  Replies stream in through `/ui/chat`. The **Gateway proof** panel shows the
  original message with detected spans highlighted, the masked payload sent to
  the model, the policy decision, entity counts, and the masked upstream reply
  next to the restored reply returned to the browser. A blocked request shows
  that nothing was sent upstream. **Clear chat** empties the active
  conversation; **New chat** starts another persisted conversation. Multiple
  conversations per workspace are kept in the sidebar.
- **Documents**: upload PDF, DOC/DOCX, TXT, MD or JPG/JPEG/PNG files in bulk.
  Each file is extracted, scanned and masked for identifiers, secrets and
  labelled document fields (name/father's name, address, DOB, gender, PAN,
  Aadhaar and similar identifiers). The result card shows the extracted text
  with highlighted findings next to the masked text, warnings,
  download buttons (`.docx` / `.md`), a context toggle, and **Remove**. **Clear
  all documents** removes every document in the workspace. Blocked files are
  excluded from chat context. Uploads are not stored by the server.
- **Outputs**: masked documents and answer documents are listed for download as
  `.docx` or `.md`. Every output item has **Remove**, and **Clear all outputs**
  removes them all. Counts and context chips update immediately.
- **Model provider**: switch between a local model (Ollama or a compatible
  server) and an online OpenAI-compatible provider, set the model/base URL, and
  optionally load available models. Online provider keys stay in session
  storage for this tab and workspace only.
- **Client keys**: generate extra named keys for API clients and revoke keys.
  The keys file stores only hashes. On a non-localhost bind the last key cannot
  be revoked.
- **Select & export tray**: lists masked exchanges from this workspace with
  timestamp, decision, entity types/counts, the masked prompt sent upstream and
  the masked upstream reply. It never stores or exports the restored/raw prompt
  or reply. Use per-entry checkboxes, **Select all**, **Select none**, then
  **Export selected (.docx)**. Nothing exports automatically.

If an answer is more than 500 words, the chat shows a short preview instead of
the whole reply, attempts to download the answer as a `.docx`, and keeps
download buttons for `.docx` and `.md`. Document context is capped by
`TIJORI_UI_CONTEXT_CHARS`; truncation is shown in the upload/chat response.

The browser app uses the same auth, policy, masking and audit rules as the API.
The legacy OpenAI-compatible endpoint `POST /v1/chat/completions` is unchanged
and remains non-streaming. Authenticated browser helper endpoints under `/ui/`
include `/ui/chat`, `/ui/documents/process`, `/ui/export`, `/ui/models`,
`/ui/keys`, workspace creation at `POST /ui/workspaces` (localhost
self-service; network bind requires an authenticated key), and local masking
helpers at `POST /ui/mask` and `POST /ui/restore`. `/ui/mask` masks supplied
messages without calling a model, returns an opaque session id plus metadata
only, and returns `422` with entity types when policy blocks a value.
`/ui/restore` restores placeholders only for the same client key while that
short-lived in-memory session is alive; unknown, expired or other-key sessions
are rejected. Raw matched values are never logged, audited or written to disk.

### Supported request shape

Supported fields: `model`, `messages` (roles `system`, `user`, `assistant`;
content as a string or a list of `{"type":"text","text":"..."}` parts),
`temperature`, `max_tokens`, and `n=1`. Unknown fields are dropped and are
never forwarded.

Rejected with `400`: `stream=true`, images/audio/files/non-text content parts,
`tools`/function calling, and `n` other than 1. Oversized bodies return `413`.
Missing or wrong client keys return `401`. A policy `block` returns `422` with
entity types only, never the matched values.

## 3. Configure policy

The policy file is YAML at `TIJORI_POLICY_PATH` (default
`config/policy.yaml`):

```yaml
version: 1
default_action: mask
entities:
  PAN: mask
  AADHAAR: mask
  PERSON: mask
  ADDRESS: mask
  DOB: mask
  GENDER: mask
  EMAIL: allow
  PEM_PRIVATE_KEY: block
  AWS_SECRET_KEY: block
```

Each entity action is `mask`, `block` or `allow`:

- `mask` — replace the value with a request-scoped placeholder, forward the
  placeholder, and restore the value in that request's reply.
- `block` — stop the request locally with `422`; nothing is forwarded.
- `allow` — pass the value through unchanged.

`version` must be `1`. Unknown entity types, invalid actions, duplicate keys or
unknown top-level keys stop startup with a `PolicyError`. Restart the proxy
after editing the policy.

Detected entity types: `AADHAAR`, `PAN`, `GSTIN`, `IFSC`, `UPI_ID`,
`IN_MOBILE`, `EMAIL`, `AWS_ACCESS_KEY`, `AWS_SECRET_KEY`, `GITHUB_TOKEN`,
`OPENAI_KEY`, `ANTHROPIC_KEY`, `JWT`, `PEM_PRIVATE_KEY`, and document fields
`PERSON` (holder and father/mother/spouse/guardian names), `ADDRESS`, `DOB` and
`GENDER` detected from labels and common ID-card layouts. Optional neural
`PERSON` detection is also available when the `neural` extra is installed and
`TIJORI_NEURAL=1`.

## 4. Inspect the audit log

Every outcome writes one row to the SQLite audit database
(`TIJORI_AUDIT_DB`, default `data/audit.db`). Rows contain only `id`, `ts`,
`key_id`, `entity_counts`, `decision` and `latency_ms` — no prompt text, reply
text or matched values.

```bash
python -m tijori_lite.audit --db data/audit.db --tail 10
```

Decisions include `allowed`, `masked`, `blocked`, `rejected_auth`,
`rejected_invalid`, `rejected_oversize`, and upstream/detector error outcomes.

## 5. Run tests and evaluation

```bash
python -m pytest -q
ruff check .
python -m eval.run_eval --out-dir eval
```

Tests use loopback servers or fakes only. The optional neural tests skip when
Presidio/GLiNER are not installed. `eval.run_eval` rewrites
`eval/results.json` and `eval/REPORT.md`; those numbers come from the synthetic
corpus in `tests/detection/fixtures/synthetic_samples.jsonl`, not real traffic.

## 6. Optional AgentMail adapter

`tijori_lite/agentmail_adapter.py` is separate from the proxy endpoints. It
reads AgentMail inbox messages, stores inbound events as pending replies, and
requires `approved=True` before sending or replying. Set `AGENTMAIL_API_KEY`
and call `build_agentmail_adapter()` from your own script. Importing the module
makes no network calls. See [`SETUP.md`](../SETUP.md) section 11.

## 7. Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `TIJORI_HOST` | `127.0.0.1` | Bind address; non-localhost needs a keys file. |
| `TIJORI_PORT` | `8080` | Listen port. |
| `TIJORI_KEYS_FILE` | `config/keys.yaml` | YAML list of `{id, sha256}` client keys. |
| `TIJORI_POLICY_PATH` | `config/policy.yaml` | YAML policy; invalid/missing stops startup. |
| `TIJORI_AUDIT_DB` | `data/audit.db` | SQLite audit database path. |
| `TIJORI_UPSTREAM_URL` | `http://localhost:9000` | Upstream base URL without `/v1`. |
| `TIJORI_UPSTREAM_API_KEY` | empty | Sent as Bearer token; empty sends no header. |
| `TIJORI_MAX_BODY_BYTES` | `1000000` | Maximum request body size; larger gets `413`. |
| `TIJORI_NEURAL` | `0` | `1` enables optional Presidio/GLiNER detection. |
| `TIJORI_UPSTREAM_TIMEOUT` | `180` | Upstream timeout in seconds. |
| `TIJORI_MAX_UPLOAD_BYTES` | `5000000` | Maximum size of one UI-uploaded document in bytes. |
| `TIJORI_UI_MAX_EXTRACTED_CHARS` | `200000` | Maximum extracted characters per document before masking. |
| `TIJORI_UI_CONTEXT_CHARS` | `12000` | Character budget for document context in UI chat. |
| `AGENTMAIL_API_KEY` | empty | Optional AgentMail adapter key. |

## 8. Troubleshooting quick reference

| Symptom | Likely cause and fix |
|---|---|
| `401 invalid_api_key` | Missing or wrong `Authorization: Bearer <key>`; regenerate and use the printed raw key. |
| Startup refuses to start | Non-localhost host without `config/keys.yaml`; run `genkey`. |
| Startup `PolicyError` | Invalid policy YAML, unknown entity/action, duplicate key or wrong version. |
| `413` | Body exceeds `TIJORI_MAX_BODY_BYTES`. |
| `400` on a normal-looking request | Check for `stream=true`, images/tools or `n != 1`. |
| `422` | A policy `block` matched; the response lists entity types only. |
| `502` | Upstream unreachable, non-200 or timed out; check URL (no `/v1`) and provider process. |
| Provider sees raw value | That entity type is `allow` or not covered by detection; check policy and limits. |
| Audit table empty | Request never reached the proxy; check server logs. |
| Upload says PDF/OCR/DOC tool unavailable | Install the system tool (`pdftotext`, `pdftoppm`, `tesseract`, `libreoffice`/`soffice`) and retry that file. Other files still process independently. |
| Upload says no readable text found | The file had no extractable text (for example an image-only PDF without OCR output, or a blank image). Try a clearer image or text-based file. |
| Uploaded file is truncated | It exceeded `TIJORI_MAX_UPLOAD_BYTES` or `TIJORI_UI_MAX_EXTRACTED_CHARS`; only the capped text was scanned and exported. |
| Document chips have no effect | Blocked files cannot be added to context. Check the chip checkbox for non-blocked files and the context badge above the chat. |

## 9. What this guide does not promise

See [`LIMITATIONS.md`](../LIMITATIONS.md). Detection covers only the listed
entity types, evaluation used a small synthetic corpus, adversarial evasion was
not tested, the audit log is metadata only, keys and the SQLite file are not
encrypted at rest, and there is no tenancy, key rotation or rate limiting. No
compliance or availability claim is made.
