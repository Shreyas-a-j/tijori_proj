# config/

This folder holds the default policy and, on a local machine, the client keys
file.

- `policy.yaml` is the default YAML policy (`version: 1`, `default_action`,
  `entities`). Point `TIJORI_POLICY_PATH` at another file to change rules. In
  Docker Compose this folder is mounted read-only at `/config` and
  `TIJORI_POLICY_PATH=/config/policy.yaml`.
- `keys.yaml` is the client keys file: a YAML list of `{id, sha256}` entries.
  It is listed in `.gitignore` and must not be committed. Generate an entry with:

  ```bash
  python -m tijori_lite.auth genkey --id demo --out config/keys.yaml
  ```

Do not put upstream API keys in this folder. Use `TIJORI_UPSTREAM_API_KEY` or
the local `.env` file (which is also gitignored).
