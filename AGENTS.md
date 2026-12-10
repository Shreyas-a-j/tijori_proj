# Tijori Lite — Agent Rules

Read `ROLE.md` if present. It contains the shared context, the frozen contract, and each person's prompt sequence. `ROLE.md` is gitignored and must not be committed.

## Global rules

1. **Never log, print, store or put in an exception message any matched sensitive value.** Use only entity type, counts and offsets.
2. Fail closed: any detector error, oversized body or invalid policy means the request is rejected locally and nothing is forwarded.
3. Only edit files you own (table below). If you need a change elsewhere, write it in your PR description instead.
4. Write tests first or alongside. Run `pytest -q` before every commit.
5. Python 3.11+, type hints, no network calls in tests (use the mock provider or fakes).
6. Don't make claims such as "prevents data leaks", "DPDP compliant" or "production ready" anywhere (code comments, docs, README).

## Roles and file ownership (never edit files you don't own)

| ID | Person (swap names freely) | Owns | Directories / files |
|---|---|---|---|
| **P1** | Shreyas Jadhav (repo owner) | API, auth, upstream proxy, pipeline wiring, mock provider, CI, contract | `tijori_lite/{contracts,app,config,auth,pipeline,upstream,errors}.py`, `mock_provider/`, `tests/api/`, `tests/integration/`, `docs/MINI_*.md`, `pyproject.toml`, `.github/`, `AGENTS.md` |
| **P2** | Shashidhar B K | Detection | `tijori_lite/detection/`, `tests/detection/` |
| **P3** | Shreya S Hiremath | Policy, masking, vault, restoration | `tijori_lite/policy/`, `tijori_lite/masking/`, `config/policy.yaml`, `tests/policy/`, `tests/masking/` |
| **P4** | Shweta | Audit, evaluation, leak tests, packaging, docs | `tijori_lite/audit/`, `eval/`, `tests/audit/`, `tests/leak/`, `Dockerfile`, `docker-compose.yml`, `.env.example`, `README.md`, `LIMITATIONS.md`, `docs/DEMO.md` |

`pyproject.toml` is owned by P1 and already lists every dependency. Nobody else edits it. If you need a new dependency, ask P1 in the group chat.
