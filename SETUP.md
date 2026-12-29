# Tijori Lite setup

This guide starts from a fresh clone and gets the proxy running with a local
Ollama model (`qwen2.5:3b`). The mock provider path is also covered below and is
the fastest way to check the install.

For day-to-day usage after setup, see [docs/USAGE.md](docs/USAGE.md).

Tijori Lite is an OpenAI-compatible HTTP proxy for `POST /v1/chat/completions`
only. It is non-streaming and text-only. It detects a fixed list of Indian
identifiers and secrets in the request text, applies a YAML policy
(`mask` / `block` / `allow`), forwards the masked request upstream, restores
placeholders in the reply for the same request, and writes one metadata-only
SQLite audit row.

## 1. Requirements

- Python 3.11 or newer
- Git
- Optional for real replies: Ollama with `qwen2.5:3b` (about 2 GB download)

## 2. Clone, virtualenv and install

### Linux / macOS

```bash
git clone <this-repo-url> tijori-lite
cd tijori-lite
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

### Windows PowerShell

```powershell
git clone <this-repo-url> tijori-lite
cd tijori-lite
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

If PowerShell blocks the activation script, run this once in the same shell:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

## 3. Create a client key

`config/keys.yaml` is not committed (it is in `.gitignore`). Generate a key once;
the raw key is printed one time and only its SHA-256 hash is written to the file.

Linux:

```bash
python -m tijori_lite.auth genkey --id demo --out config/keys.yaml
```

Windows PowerShell:

```powershell
python -m tijori_lite.auth genkey --id demo --out config/keys.yaml
```

Copy the printed line that starts with `key-` into an environment variable:

```bash
export TIJORI_API_KEY='key-...'
```

```powershell
$env:TIJORI_API_KEY = 'key-...'
```

`config/keys.yaml` looks like this:

```yaml
- id: demo
  sha256: <64 hex characters>
```

## 4. Install and start Ollama

Install Ollama from <https://ollama.com/download> (Linux and Windows installers
are on that page). After install, check it and pull the model:

```bash
ollama --version
ollama pull qwen2.5:3b
ollama list
```

Start the Ollama service if the installer did not start it. `ollama list` should
show `qwen2.5:3b`. The proxy calls `TIJORI_UPSTREAM_URL` and adds
`/v1/chat/completions`; for Ollama the URL is `http://localhost:11434` with **no**
`/v1` suffix.

## 5. Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `TIJORI_HOST` | `127.0.0.1` | Proxy bind address. A non-localhost address requires a non-empty keys file. |
| `TIJORI_PORT` | `8080` | Proxy listen port. |
| `TIJORI_KEYS_FILE` | `config/keys.yaml` | YAML list of `{id, sha256}` client keys. |
| `TIJORI_POLICY_PATH` | `config/policy.yaml` | YAML policy file. Invalid or missing policy stops startup. |
| `TIJORI_AUDIT_DB` | `data/audit.db` | SQLite audit database path. Parent directories are created. |
| `TIJORI_UPSTREAM_URL` | `http://localhost:9000` | Upstream base URL without `/v1`; the client adds `/v1/chat/completions`. |
| `TIJORI_UPSTREAM_API_KEY` | empty | Key sent as `Authorization: Bearer <key>`. If empty, **no** Authorization header is sent. |
| `TIJORI_MAX_BODY_BYTES` | `1000000` | Maximum request body size in bytes. Larger requests get 413. |
| `TIJORI_NEURAL` | `0` | `0` = rules only; `1` = also use optional Presidio/GLiNER extras (must be installed). |
| `TIJORI_UPSTREAM_TIMEOUT` | `180` | Upstream timeout in seconds. Keep it at 180 or more for CPU model replies. |
| `TIJORI_MAX_UPLOAD_BYTES` | `5000000` | Maximum size in bytes of one file uploaded through the browser UI. |
| `TIJORI_UI_MAX_EXTRACTED_CHARS` | `200000` | Maximum extracted characters per uploaded document before detection/masking; longer text is truncated with a warning. |
| `TIJORI_UI_CONTEXT_CHARS` | `12000` | Total character budget for uploaded document text included as chat context. |

The shipped `config/policy.yaml` blocks private keys, AWS/GitHub/OpenAI/Anthropic
secrets and AWS access keys, masks Aadhaar, PAN, GSTIN, IFSC, UPI, mobile, JWT
and PERSON, and allows EMAIL.

### Free credentials only

No step in this guide needs a paid key or a credit card:

- Client keys (`config/keys.yaml`) are generated locally with `genkey`.
- Ollama and `qwen2.5:3b` run on this machine at no cost.
- `TIJORI_UPSTREAM_API_KEY` stays empty for Ollama and the mock provider.
- `AGENTMAIL_API_KEY` is optional. The AgentMail free plan includes 3 inboxes
  and 100 emails per day, with no credit card. Do not upgrade to a paid plan
  for this project.

## 6. Start with Ollama (`qwen2.5:3b`)

Linux:

```bash
export TIJORI_UPSTREAM_URL=http://localhost:11434
export TIJORI_UPSTREAM_API_KEY=
export TIJORI_UPSTREAM_TIMEOUT=180
export TIJORI_KEYS_FILE=config/keys.yaml
export TIJORI_POLICY_PATH=config/policy.yaml
uvicorn tijori_lite.app:app --host 127.0.0.1 --port 8080
```

Windows PowerShell:

```powershell
$env:TIJORI_UPSTREAM_URL = 'http://localhost:11434'
$env:TIJORI_UPSTREAM_API_KEY = ''
$env:TIJORI_UPSTREAM_TIMEOUT = '180'
$env:TIJORI_KEYS_FILE = 'config/keys.yaml'
$env:TIJORI_POLICY_PATH = 'config/policy.yaml'
uvicorn tijori_lite.app:app --host 127.0.0.1 --port 8080
```

Check health in another terminal:

```bash
curl http://127.0.0.1:8080/healthz
```

```powershell
Invoke-RestMethod http://127.0.0.1:8080/healthz
```

### Browser workspace

Open `http://127.0.0.1:8080/` in a browser. With no active workspace you see a
welcome screen with two actions:

- **Generate a new workspace** creates a fresh client key named
  `workspace-…` on the gateway. On localhost this is self-service; on a
  non-localhost bind it requires an already-authenticated key. The raw key is
  shown once — copy it and keep it safe. The gateway writes only its SHA-256
  hash to the keys file. The new workspace opens blank and is separate from
  other workspaces.
- **Enter with an existing client key** validates the key against the gateway
  and reopens that workspace's browser data, or opens a blank workspace if this
  browser has not used that key before.

The raw key stays in this browser tab's session storage. Workspace
conversations, documents, outputs, provider settings and masked export tray
entries are stored in this browser's IndexedDB, keyed by workspace id; the
gateway does not store that content. Online provider API keys are session-only
and never persisted. Theme preference is browser-wide.

Inside the workspace, choose a model provider (local Ollama or an online
OpenAI-compatible provider), type a message, and press **Send**. Browser chat
uses the gateway's `/ui/chat` endpoint, so auth, policy, masking, streaming
restoration and audit follow the same rules as API clients. Use **Documents**
to upload files, **Outputs** to manage downloads, **Client keys** to create or
revoke keys, and the sidebar **Select & export tray** to select masked
exchanges and export them as a `.docx`. Nothing in the tray exports
automatically.

## 7. Sample request

Use the OpenAI Python SDK (installed with the `dev` extra):

```bash
python scripts/sdk_smoke.py
```

The script uses `http://localhost:8080/v1`, model `qwen2.5:3b`, and the fake PAN
`ABCPE1234F`. It reads `TIJORI_API_KEY` from the environment. Optional variables:
`TIJORI_SMOKE_BASE_URL` and `TIJORI_SMOKE_MODEL`.

Raw curl example (Linux):

```bash
curl -sS http://127.0.0.1:8080/v1/chat/completions \
  -H "Authorization: Bearer $TIJORI_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"qwen2.5:3b","messages":[{"role":"user","content":"Mera PAN ABCPE1234F hai. Repeat it."}]}'
```

PowerShell:

```powershell
$body = @{
  model = 'qwen2.5:3b'
  messages = @(@{ role = 'user'; content = 'Mera PAN ABCPE1234F hai. Repeat it.' })
} | ConvertTo-Json -Depth 5
Invoke-RestMethod http://127.0.0.1:8080/v1/chat/completions `
  -Method Post `
  -Headers @{ Authorization = "Bearer $env:TIJORI_API_KEY" } `
  -ContentType 'application/json' `
  -Body $body
```

The upstream sees a placeholder such as `<TJ_PAN_1_ab12cd>`, and the proxy
restores `ABCPE1234F` in the reply for that request only.

Inspect the metadata-only audit rows:

```bash
python -m tijori_lite.audit --db data/audit.db --tail 10
```

## 8. Run with the mock provider instead

The mock provider needs no model and echoes `[mock] ` plus the last user message.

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

Terminal 3:

```bash
export TIJORI_API_KEY='key-...'
python scripts/sdk_smoke.py
curl http://127.0.0.1:9000/_received
```

`GET /_received` shows the raw bodies the mock provider received (test-only) and
should show placeholders, not the original values. `DELETE /_received` clears
that list.

## 9. Docker Compose (optional)

The demo stack runs the proxy and the mock provider:

```bash
cp .env.example .env
# Generate the key first: the proxy refuses to start on 0.0.0.0 without it.
docker compose run --rm --no-deps tijori \
  python -m tijori_lite.auth genkey --id demo --out /data/keys.yaml
docker compose up --build --detach
```

The policy comes from `config/policy.yaml`, which is already present in a
fresh clone and mounted at `/config/policy.yaml`. Point `scripts/sdk_smoke.py`
at `http://localhost:8080/v1` with the printed key. `docker compose down`
stops the stack.

## 10. Common errors

| Symptom | Cause and fix |
|---|---|
| `401 invalid_api_key` | Missing or wrong `Authorization: Bearer <key>`. Generate a key with `genkey` and check the raw key matches `config/keys.yaml`. |
| Startup fails: `refusing to start on a non-localhost address without a keys file` | `TIJORI_HOST` is not `127.0.0.1`/`localhost`/`::1` and the keys file is missing or empty. Create `config/keys.yaml`. |
| Startup fails with `PolicyError` | `TIJORI_POLICY_PATH` is missing, unreadable, not valid YAML, has an unknown action/entity, a duplicate key or a version other than `1`. Fix the policy file. |
| `413 request body is too large` | Body exceeds `TIJORI_MAX_BODY_BYTES`. Raise the limit or shorten the request. |
| `400` for `stream=true`, images or tools | Only non-streaming text requests are supported. Use string content or a list of `{"type":"text","text":"..."}` parts, and do not send `tools`. |
| `422 request blocked by policy` | A finding matched a `block` rule. The response lists entity types only, never values. Change the action in the policy if needed. |
| `502 upstream request failed` | Upstream is unreachable, returned non-200, or timed out. For Ollama check `ollama list` and that `TIJORI_UPSTREAM_URL` is `http://localhost:11434` with no `/v1`. Raise `TIJORI_UPSTREAM_TIMEOUT` if a CPU reply is slow. |
| Reply is empty or slow | The first CPU reply loads the model and can take a while. Keep the timeout at 180 s or more. |
| Port already in use | Change `TIJORI_PORT` or stop the process using the port. |
| PowerShell cannot run `Activate.ps1` | Run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in that shell. |
| `genkey` key not saved | The raw key is printed once. If you lost it, generate another entry with `genkey` and use the new raw key. |
| `docker compose down` fails with `permission denied` while stopping a container | On a Snap Docker install, the daemon may fail to stop a non-root container user. Stop the stack with administrator rights, or run `docker update --restart=no tijori-lite-tijori-1 tijori-lite-mock-provider-1` first. If `restart: unless-stopped` restarts the container, run `docker compose down` after the admin stop. |

## 11. AgentMail inbox adapter (optional)

The module `tijori_lite/agentmail_adapter.py` is an optional helper for reading
AgentMail inbox messages. It is separate from the proxy routes. Inbound mail is
only stored as a pending reply. Sending or replying needs `approved=True`.

1. Create a free AgentMail account at <https://console.agentmail.to> (no credit
   card) and make an API key.
2. Set the key in the environment:

```bash
export AGENTMAIL_API_KEY='...'
```

```powershell
$env:AGENTMAIL_API_KEY = '...'
```

3. Use the factory in your own script:

```python
from tijori_lite.agentmail_adapter import build_agentmail_adapter

adapter = build_agentmail_adapter()
adapter.ensure_inbox()
for pending in adapter.listen_for_inbound():
    print(pending.event_id)
    # Review the message, then reply with adapter.reply_to_pending(pending, text="...", approved=True)
```

The module does not call AgentMail when it is imported. If
`AGENTMAIL_API_KEY` is empty, `build_agentmail_adapter()` raises
`AgentMailConfigError`. The adapter tests use a fake SDK and need no key:

```bash
python -m pytest -q tests/integration/test_agentmail_adapter.py
```
