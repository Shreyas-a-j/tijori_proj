# config/

Read-only mount for the proxy container. The compose file mounts this folder at
`/config` and sets `TIJORI_POLICY_PATH=/config/policy.json`.

Put your policy file here as `policy.json`. It is not in git: it can hold
per-entity rules for your deployment. `policy.json` is required when
`TIJORI_HOST` is not localhost, which is always true inside the container.

Do not put API keys here. Client keys go in the keys file
(`TIJORI_KEYS_FILE`, default `/data/keys.json` in the `tijori-data` volume),
and upstream keys go in `.env`.
