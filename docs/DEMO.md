# 3-minute demo script

A timed walkthrough for one person at a terminal and one viewer.

**Before you start (once, not part of the 3 minutes):**

```bash
cp .env.example .env
cp config/policy.example.json config/policy.json
docker compose up --build --detach          # first build takes a few minutes
docker compose run --rm --no-deps tijori \
  python -m tijori_lite.auth genkey --id demo --out /data/keys.json
docker compose ps                            # both services: running, mock-provider healthy
```

Put the key that `genkey` printed in a shell variable so you do not retype it:

```bash
export TIJORI_KEY='key-...'      # the value genkey printed
export TIJORI_BASE='http://localhost:8080/v1'
```

Note the fake values used here: PAN `ABCDE1234F`, Aadhaar `2345 6789 0124`. They
are invented. Never put a real key or a real ID on screen.

> Every status code and body shape below comes from the API contract of
> `tijori_lite.app`. That package was missing when this script was written, so
> check the shapes against your build before you demo.

---

## 0:00 – 0:30 — the problem and the architecture

Say this, in your own words:

> Teams send prompts to a model provider, and the prompts hold PAN numbers,
> Aadhaar numbers and API keys. We want those to leave the building only when
> the team meant it. Tijori Lite is a proxy: your code points at it, it finds
> the identifiers it knows, masks the ones your policy says to mask, blocks the
> ones you say to block, and writes one metadata-only audit row.

Show the architecture on the whiteboard or in this list:

```
your code  ->  tijori-lite :8080  ->  mock-provider :9000
                    |
                    +-> policy.json   (mask / block / allow per entity type)
                    +-> audit.db      (metadata only)
```

One command proves the stack is up:

```bash
curl -s http://localhost:9000/_received
```

Expected shape:

```json
{"bodies": []}
```

Empty list: the provider has received nothing yet.

---

## 0:30 – 1:15 — mask, call, restore

Point the OpenAI SDK at the proxy. No other change:

```python
# demo_mask.py  —  pip install openai
from openai import OpenAI
import json, urllib.request

client = OpenAI(base_url="http://localhost:8080/v1", api_key="REPLACE_WITH_KEY")

reply = client.chat.completions.create(
    model="mock-model",
    messages=[{
        "role": "user",
        "content": "Mera PAN ABCDE1234F hai, Aadhaar 2345 6789 0124. Status batao.",
    }],
)
print("reply to the app:", reply.choices[0].message.content)

seen = json.load(urllib.request.urlopen("http://localhost:9000/_received"))
print("what the provider received:", seen["bodies"][-1])
```

Run it. Expected output shapes:

```
reply to the app: Mera PAN ABCDE1234F hai, Aadhaar 2345 6789 0124. Status batao.
what the provider received: Mera PAN [PAN] hai, Aadhaar [AADHAAR]. Status batao.
```

Make the point in one sentence: the provider saw placeholders, and the app got
its own values back in the reply. The placeholder map lives in memory for that
one request only.

---

## 1:15 – 1:50 — block, and zero upstream calls

Send a private key. The fake value below is built from pieces so no real secret
is ever on screen:

```bash
# The PEM markers are built from parts, so this file holds no key-shaped string
# for a secret scanner to flag. The body is not a key.
HEAD='-----BEGIN RSA'; TAIL='PRIVATE KEY-----'; BODY='MIIBOgIBAAJBAK'
fake_key=$(printf '%s %s\n%s\n%s %s' "$HEAD" "$TAIL" "$BODY" "$HEAD" "$TAIL")
# Build the JSON with python so the newlines in the fake key are escaped.
payload=$(FAKE_KEY="$fake_key" python -c 'import json, os; print(json.dumps({"model": "mock-model", "messages": [{"role": "user", "content": "here is my key: " + os.environ["FAKE_KEY"]}]}))')

curl -s -o /tmp/block.json -w 'HTTP %{http_code}\n' \
  -X POST "${TIJORI_BASE}/chat/completions" \
  -H "Authorization: Bearer ${TIJORI_KEY}" \
  -H 'Content-Type: application/json' \
  -d "$payload"
```

Expected output shapes:

```
HTTP 422
{"error": "...", "entity_types": ["PEM_PRIVATE_KEY"]}
```

Show that the provider was not called:

```bash
curl -s http://localhost:9000/_received | head -c 200
```

The body count is the same as before the blocked request: `bodies` did not grow.
The policy said `block` for `PEM_PRIVATE_KEY`, so the request stopped at the
proxy.

---

## 1:50 – 2:30 — the audit table

```bash
docker compose exec tijori python -m tijori_lite.audit --db /data/audit.db --tail 5
```

Expected shape:

```
id  ts                        key_id  entity_counts              decision  latency_ms
--  ------------------------  ------  -------------------------  --------  ----------
6   2026-01-01T10:00:00.123Z  demo    {"PEM_PRIVATE_KEY":1}      blocked   0.401
5   2026-01-01T09:59:12.004Z  demo    {"PAN":1,"AADHAAR":1}      masked    2.118
3 row(s) from /data/audit.db (newest first).
```

Say this: six fields, no prompt, no response, no matched value. Counts by type,
the decision, and how long the request took. You can see that a request happened
without seeing what was in it.

---

## 2:30 – 3:00 — the evaluation and the limits

```bash
python -m eval.run_eval --corpus eval/sample_stub.jsonl --out-dir eval
sed -n '1,25p' eval/REPORT.md
```

Expected numbers on screen, copied from `eval/REPORT.md`:

| Scope | n gold | TP | FP | FN | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|
| ALL | 10 | 8 | 1 | 2 | 88.9% | 80.0% | 84.2% |

Then say the honest part, and do not skip it:

> That is 10 hand-written samples and 10 gold spans, measured with a stand-in
> detector, so the numbers say nothing about a real build. The intervals are
> wide. Nothing was tested against evasion, real traffic or other languages.
> The provider still gets every value we did not detect. We make no compliance
> claim.

Close on `LIMITATIONS.md`:

```bash
sed -n '1,20p' LIMITATIONS.md
```

Stop here. Total: about 3 minutes.

---

## If something goes wrong

| Symptom | Check |
|---|---|
| `docker compose up` fails at once | `docker compose logs tijori`; a missing `config/policy.json` stops the proxy |
| `401` or `unauthorized` from the proxy | the key in `$TIJORI_KEY` is not in `/data/keys.json`; run `genkey` again |
| `404` from the proxy | the path is not the one your build serves; check the app package docs |
| Provider body is not masked | the policy default may be `allow`; check `config/policy.json` |
| Audit table is empty | the request never reached the app path; check the proxy logs |
