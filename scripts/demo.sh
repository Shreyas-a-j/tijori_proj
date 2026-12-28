#!/usr/bin/env bash
# Demo: build the image, start the stack, generate a client key, send three
# requests (one masked, one blocked, one clean) and print the audit rows.
#
#   bash scripts/demo.sh
#
# Needs: docker with the compose plugin, curl.
set -euo pipefail

started=$(date +%s)
cd "$(dirname "$0")/.."

KEY_ID="${TIJORI_DEMO_KEY_ID:-demo}"
BASE_URL="${TIJORI_DEMO_URL:-http://127.0.0.1:8080}"
DB_IN_CONTAINER=/data/audit.db
KEYS_IN_CONTAINER=/data/keys.yaml

if ! command -v docker >/dev/null 2>&1; then
  echo "error: docker is not installed or not on PATH." >&2
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "error: the docker compose plugin is not available." >&2
  exit 1
fi
if ! command -v curl >/dev/null 2>&1; then
  echo "error: curl is not installed." >&2
  exit 1
fi

if [ ! -f config/policy.yaml ]; then
  echo "error: config/policy.yaml is missing; the proxy needs a policy file to start." >&2
  exit 1
fi
if [ ! -f .env ]; then
  cp .env.example .env
  echo "created .env from .env.example (add your upstream key for the real profile)"
fi

echo "== generating a client key for '${KEY_ID}' =="
# The proxy refuses to start on a non-localhost address without a keys file,
# so create the key in the data volume before starting the stack.
key_out=$(docker compose run --rm --no-deps tijori \
  python -m tijori_lite.auth genkey --id "$KEY_ID" --out "$KEYS_IN_CONTAINER")
client_key=$(printf '%s\n' "$key_out" | grep -oE '[A-Za-z0-9_.-]*key[-_][A-Za-z0-9._-]+' | tail -n 1 || true)
if [ -z "$client_key" ]; then
  echo "error: could not read the generated key from genkey output." >&2
  exit 1
fi

echo "== building and starting the stack =="
docker compose up --build --detach

echo "== waiting for the proxy on ${BASE_URL} =="
ready=0
for _ in $(seq 1 60); do
  if curl -fsS "${BASE_URL}/healthz" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done
if [ "$ready" -ne 1 ]; then
  echo "error: the proxy did not answer. Recent logs:" >&2
  docker compose logs --tail 40 tijori >&2 || true
  exit 1
fi

send() {
  local label=$1
  local body=$2
  echo "-- ${label}"
  curl -sS -o /tmp/tijori-demo-body.json -w '   HTTP %{http_code}\n' \
    -X POST "${BASE_URL}/v1/chat/completions" \
    -H "Authorization: Bearer ${client_key}" \
    -H "Content-Type: application/json" \
    -d "$body" || true
  echo -n "   body: "
  head -c 400 /tmp/tijori-demo-body.json
  echo
}

echo "== three requests =="
# 1. Entities that the demo policy masks.
send "masked request (PAN, Aadhaar, mobile)" \
  '{"model":"mock-model","messages":[{"role":"user","content":"Customer PAN ABCPE1234F, Aadhaar 2345 6789 0124, mobile +91 90000 00001"}]}'

# 2. An entity that the demo policy blocks. The PEM markers are built from
#    parts so this file holds no key-shaped string for a secret scanner.
PEM_HEAD='-----BEGIN RSA'
PEM_TAIL='PRIVATE KEY-----'
PEM_BODY='MIIBOgIBAAJBAK'
blocked_body=$(printf '{"model":"mock-model","messages":[{"role":"user","content":"here is my key %s %s\\n%s\\n%s %s"}]}' \
  "$PEM_HEAD" "$PEM_TAIL" "$PEM_BODY" "$PEM_HEAD" "$PEM_TAIL")
send "blocked request (private key)" "$blocked_body"

# 3. Text with no entity.
send "clean request" \
  '{"model":"mock-model","messages":[{"role":"user","content":"Summarise the quarterly report in three bullet points."}]}'

echo "== audit rows =="
docker compose exec -T tijori python -m tijori_lite.audit --db "$DB_IN_CONTAINER" --tail 10

echo "== logs: check the provider never saw a raw value =="
curl -sS "http://127.0.0.1:9000/_received" | head -c 600 || true
echo

echo
echo "Demo finished in $(( $(date +%s) - started ))s."
echo "Stop the stack with: docker compose down"
