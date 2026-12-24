# Tijori Lite

> **Read the limits first.**
>
> Tijori Lite is a small experiment, not a finished product. It masks a short
> list of Indian identifiers and secrets in the text it is given, in the
> scenarios it was tested on.
>
> - One non-streaming endpoint. No streaming, no tool calling.
> - Text only. No images, files or audio.
> - Detection covers the listed entity types only, and is measured only on a
>   synthetic corpus of **10 samples**.
> - Adversarial evasion was **not** tested. Obfuscation, spacing tricks,
>   encodings and homoglyphs can get past it.
> - The upstream provider still receives **all text that was not detected**.
> - No tenancy, no key rotation, no compliance claims.
>
> Full list: [LIMITATIONS.md](LIMITATIONS.md).

## What Tijori Lite is

Tijori Lite is a small HTTP proxy that sits between your code and a model
provider. It reads the text you send, finds the identifiers and secrets it knows
how to find, and applies the action your policy asks for to each one: mask it,
block the request, or let it pass. It writes one metadata-only audit row per
request. Because it speaks the OpenAI-style `/v1` API, you point an existing
client at it with `base_url` and change nothing else.

## 15-minute quick start

You need Docker with the compose plugin, and Python 3.11 or newer for the client
snippet.

```bash
git clone <this-repo> tijori-lite
cd tijori-lite

# 1. Environment file. Placeholders only; no key needed for the demo stack.
cp .env.example .env

# 2. Policy file. See "Policy file example" below.
cp config/policy.example.json config/policy.json   # or write your own

# 3. Build and start the proxy (:8080) and the mock provider (:9000).
docker compose up --build --detach

# 4. Generate a client key. A keys file is mandatory because the container
#    listens on 0.0.0.0. It is written to the data volume.
docker compose run --rm --no-deps tijori \
  python -m tijori_lite.auth genkey --id demo --out /data/keys.json
```

`genkey` prints the new key. Keep it; the snippets below need it. Then start
your app:

```python
# pip install openai
from openai import OpenAI

client = OpenAI(
    base_url="http://localhost:8080/v1",
    api_key="key-the-one-genkey-printed",   # from step 4
)

reply = client.chat.completions.create(
    model="mock-model",
    messages=[
        {
            "role": "user",
            "content": "Mera PAN ABCDE1234F hai, uska status batao.",
        }
    ],
)

print(reply.choices[0].message.content)
```

The provider receives `Mera PAN [PAN] hai, uska status batao.` and the proxy puts
the real value back into the reply before you see it. When you are done:

```bash
docker compose down
```

> **Note:** the exact endpoint path and model name are set by the proxy
> package (`tijori_lite.app`). If your build differs, use the path that package
> documents. This README was written while that package was still missing from
> the tree, so the path `/v1` and the `/v1/chat/completions` call shape come
> from the OpenAI client defaults, not from a running proxy.

If Docker is not an option, `bash scripts/demo.sh` runs the same three requests
for you. It needs Docker too, so it is not an alternative for a Docker-free run.

## Policy file example

The proxy reads a JSON policy at `TIJORI_POLICY_PATH` (default
`/config/policy.json`, mounted read-only from `./config`). One action per entity
type, plus a default:

```json
{
  "default_action": "mask",
  "entities": {
    "PAN": "mask",
    "AADHAAR": "mask",
    "IN_MOBILE": "mask",
    "EMAIL": "mask",
    "PERSON": "allow",
    "PEM_PRIVATE_KEY": "block",
    "AWS_SECRET_KEY": "block",
    "OPENAI_KEY": "block",
    "ANTHROPIC_KEY": "block",
    "GITHUB_TOKEN": "block"
  }
}
```

- `mask` replaces the value with a placeholder and lets the request through.
- `block` stops the request. The upstream provider is not called.
- `allow` leaves the text as it is.

> **Note:** this is an example shape, not a verified schema. The policy package
> (`tijori_lite.policy`) was missing from the tree when this was written, so
> check its example file before you rely on this one.

## What gets detected

| Entity type | What it is | Method |
|---|---|---|
| `AADHAAR` | 12-digit Indian ID, spaces or hyphens allowed | digits + Verhoeff checksum |
| `PAN` | Income-tax ID, 5 letters + 4 digits + 1 letter | pattern + format check |
| `GSTIN` | 15-character GST number | pattern + checksum digit |
| `IFSC` | Bank branch code, 4 letters + `0` + 6 characters | pattern |
| `UPI_ID` | Payment handle such as `name@bank` | pattern |
| `IN_MOBILE` | 10-digit Indian mobile, `+91` optional | pattern + first-digit check |
| `EMAIL` | Email address | pattern |
| `JWT` | JSON Web Token, three dot-separated parts | pattern |
| `PEM_PRIVATE_KEY` | `-----BEGIN ... PRIVATE KEY-----` block | begin/end markers |
| `AWS_SECRET_KEY` | 40-character AWS secret | pattern |
| `OPENAI_KEY` | `sk-` style key | prefix + pattern |
| `ANTHROPIC_KEY` | `sk-ant-` style key | prefix + pattern |
| `GITHUB_TOKEN` | `ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_` token | prefix + pattern |
| `PERSON` | A person's name | optional neural path only |

> **Note:** the detection package was not in the tree when this was written. The
> Method column describes the intended method from the project contract and is
> **not verified** against a build.

## Audit contents

The audit log is one SQLite table, `audit`, with these columns:

| Column | Holds |
|---|---|
| `id` | row number, assigned by SQLite |
| `ts` | timestamp, ISO-8601 UTC, milliseconds |
| `key_id` | id of the client key that made the request |
| `entity_counts` | JSON object of count per entity type, for example `{"PAN": 1}` |
| `decision` | value of `tijori_lite.contracts.Decision`, for example `masked`, `blocked`, `allowed`, a `rejected_*` code or `upstream_error` |
| `latency_ms` | request time in milliseconds |

The table never holds prompts, responses or matched values. It has no free-text
column, and the leak tests check that. See the rows with:

```bash
docker compose exec tijori python -m tijori_lite.audit --db /data/audit.db --tail 20
```

## How to run the tests

```bash
python -m pytest tests -q
```

The suite covers the audit log, the evaluation harness and the leak checks. The
leak tests plant fake personal data and secrets in requests, then scan the
provider bodies, the logs, the audit rows, the database bytes and the error
responses for them.

Last run on this machine: 112 passed, 1 skipped. The skip is the whole-stack test
that waits for the app, detection and policy packages to land.

The full end-to-end leak test needs the whole stack. Until then it runs against a
named stand-in, and a guard test fails as soon as the real packages import.

## How to run the evaluation

```bash
python -m eval.run_eval --corpus eval/sample_stub.jsonl --out-dir eval
```

It writes `eval/results.json` and `eval/REPORT.md`. Add `--neural` to measure the
optional name path as a separate latency row.

**Measured numbers, copied from `eval/REPORT.md`.** They came from the stand-in
detector, because the detection package was not available. They say nothing
about the real detector.

| Scope | n gold | TP | FP | FN | Precision | Precision 95% CI | Recall | Recall 95% CI | F1 |
|---|---|---|---|---|---|---|---|---|---|
| ALL | 10 | 8 | 1 | 2 | 88.9% | 56.5% – 98.0% | 80.0% | 49.0% – 94.3% | 84.2% |

Latency of one `detect()` call, 10 calls: median 0.08 ms, p95 0.13 ms, max
0.13 ms. No neural latency was measured.

The corpus is synthetic: 10 hand-written samples with 10 gold spans, tagged
`code`, `hinglish`, `json` and `near_miss`. Read the confidence intervals before
you compare anything; at these counts they are wide.

## Project layout

```
.
├── Dockerfile              # python:3.11-slim, non-root, proxy on :8080
├── docker-compose.yml      # mock-provider (:9000) + tijori (:8080), profile "real"
├── .env.example            # placeholder env file; copy to .env, never commit .env
├── config/                 # read-only mount for the policy file
├── scripts/demo.sh         # build, start, 3 requests, print audit rows
├── docs/DEMO.md            # 3-minute timed demo script
├── LIMITATIONS.md          # the full list of what this does not do
├── tijori_lite/
│   ├── contracts.py        # entity types, Finding, MaskResult, Action
│   └── audit/              # metadata-only SQLite audit log + CLI
├── eval/                   # harness, metrics, stub corpus, REPORT.md
└── tests/
    ├── audit/              # audit log, metrics, eval harness
    └── leak/               # canaries + end-to-end no-leak checks
```
