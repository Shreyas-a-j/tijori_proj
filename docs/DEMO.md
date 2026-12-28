# 3-minute demo script

A timed walkthrough for one person at a terminal and one viewer.

**Before you start (once, not part of the 3 minutes):**

```bash
cp .env.example .env
# The proxy needs a keys file on a non-localhost address, so make the key first.
docker compose run --rm --no-deps tijori \
  python -m tijori_lite.auth genkey --id demo --out /data/keys.yaml
docker compose up --build --detach
docker compose ps
```

The policy is `config/policy.yaml` and is mounted read-only at
`/config/policy.yaml`. Put the key that `genkey` printed in a shell variable:

```bash
export TIJORI_KEY='key-...'
export TIJORI_BASE='http://localhost:8080/v1'
```

The fake values used here are synthetic: PAN `ABCPE1234F` and Aadhaar
`2345 6789 0124`. Never put a real key or a real ID on screen.

---

## 0:00 - 0:30 — the problem and the architecture

> Teams send prompts to a model provider, and the prompts hold PAN numbers,
> Aadhaar numbers and API keys. Tijori Lite is a proxy: your code points at it,
> it finds the identifiers it knows, masks the ones your policy says to mask,
> blocks the ones you say to block, and writes one metadata-only audit row.

Architecture:

```
your code  ->  tijori-lite :8080  ->  mock-provider :9000
                    |
                    +-> config/policy.yaml  (mask / block / allow per entity type)
                    +-> data/audit.db       (metadata only)
```

Check the provider has received nothing yet:

```bash
curl -s http://localhost:9000/_received
```

Expected shape: `{"bodies": []}`.

---

## 0:30 - 1:15 — mask, call, restore

```python
# demo_mask.py  —  pip install openai
from openai import OpenAI
import json, urllib.request

client = OpenAI(base_url="http://localhost:8080/v1", api_key="REPLACE_WITH_KEY")

reply = client.chat.completions.create(
    model="mock-model",
    messages=[{
        "role": "user",
        "content": "Mera PAN ABCPE1234F hai, Aadhaar 2345 6789 0124. Status batao.",
    }],
)
print("reply to the app:", reply.choices[0].message.content)

seen = json.load(urllib.request.urlopen("http://localhost:9000/_received"))
print("what the provider received:", seen["bodies"][-1])
```

Expected output shapes:

```
reply to the app: [mock] Mera PAN ABCPE1234F hai, Aadhaar 2345 6789 0124. Status batao.
what the provider received: {"model":"mock-model","messages":[{"role":"user","content":"Mera PAN <TJ_PAN_1_xxxxxx> hai, Aadhaar <TJ_AADHAAR_1_xxxxxx>. Status batao."}]}
```

The provider saw placeholders, and the app got its own values back in the reply.
The placeholder map lives in memory for that one request only.

---

## 1:15 - 1:50 — block, and zero upstream calls

Send a private key. The fake value below is built from pieces so no real secret
is on screen:

```bash
HEAD='-----BEGIN RSA'; TAIL='PRIVATE KEY-----'; BODY='MIIBOgIBAAJBAK'
fake_key=$(printf '%s %s\n%s\n%s %s' "$HEAD" "$TAIL" "$BODY" "$HEAD" "$TAIL")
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
{"error": {"message": "request blocked by policy", "type": "policy_error", "code": "blocked"}, "entity_types": ["PEM_PRIVATE_KEY"]}
```

The provider body count did not grow: the policy said `block` for
`PEM_PRIVATE_KEY`, so the request stopped at the proxy.

---

## 1:50 - 2:30 — the audit table

```bash
docker compose exec tijori python -m tijori_lite.audit --db /data/audit.db --tail 5
```

Expected shape:

```
id  ts                        key_id  entity_counts              decision  latency_ms
--  ------------------------  ------  -------------------------  --------  ----------
2   2026-01-01T10:00:00.123Z  demo    {"PEM_PRIVATE_KEY":1}      blocked   0.401
1   2026-01-01T09:59:12.004Z  demo    {"PAN":1,"AADHAAR":1}      masked    2.118
2 row(s) from /data/audit.db (newest first).
```

Six fields, no prompt, no response, no matched value. Counts by type, the
decision, and how long the request took.

---

## 2:30 - 3:00 — the evaluation and the limits

```bash
python -m eval.run_eval --out-dir eval
sed -n '1,25p' eval/REPORT.md
```

The shipped report is generated with the real rule detector on the synthetic
corpus. Say the honest part, and do not skip it:

> That is a synthetic corpus, not real traffic. Nothing was tested against
> evasion or other languages. The provider still gets every value we did not
> detect. We make no compliance claim.

Close on `LIMITATIONS.md`:

```bash
sed -n '1,20p' LIMITATIONS.md
```

Stop here. Total: about 3 minutes.

---

## If something goes wrong

| Symptom | Check |
|---|---|
| `docker compose up` fails at once | `docker compose logs tijori`; a missing `config/policy.yaml` stops the proxy |
| `401` or `invalid_api_key` from the proxy | the key in `$TIJORI_KEY` is not in `/data/keys.yaml`; run `genkey` again |
| `413` from the proxy | request body is larger than `TIJORI_MAX_BODY_BYTES` |
| `502` from the proxy | `TIJORI_UPSTREAM_URL` is wrong or the provider is not running |
| Provider body is not masked | the policy default may be `allow`; check `config/policy.yaml` |
| Audit table is empty | the request never reached the app; check the proxy logs |
