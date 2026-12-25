# Limitations

This file lists what Tijori Lite does not do. Read it before you deploy it or
quote a number from `eval/REPORT.md`. The project is an experiment. Say "it masks
the listed identifiers in the tested scenarios", not more.

## Shape of the API

- **One endpoint, non-streaming.** It answers a single OpenAI-style request and
  returns one complete reply. `stream: true` is out of scope.
- **Text only.** Images, files, audio and tool call arguments are out of scope.
- **One upstream call per request.** No retries, failover or fan-out.
- **Prompt injection is out of scope.** Text that tells the model to leak data is
  not detected as an attack.
- **Tool and MCP enforcement is out of scope.** Nothing here inspects or limits
  what a model asks a tool to do.

## Detection

- **Covered entities only.** Detection covers the entity types listed in
  `README.md` and nothing else. An identifier outside that list passes through
  unchanged.
- **Synthetic corpus only.** All quality numbers come from a hand-written corpus
  of **10 samples** and **10 gold spans**, tagged `code`, `hinglish`, `json` and
  `near_miss`. That is far too small to describe real traffic. The 95% intervals
  in the report are wide for the same reason: for AADHAAR, precision is 50.0%
  with an interval of 9.5% – 90.5%.
- **The published numbers came from a stand-in detector.** The detection package
  was not merged when `eval/REPORT.md` was generated. The report says so at the
  top. Those numbers do not describe any shipped detector.
- **Adversarial evasion was not evaluated.** No one tested obfuscation, spacing
  or splitting tricks, encodings, homoglyphs, invisible characters or
  translation. A value written in a way the patterns do not expect can pass
  through.
- **Near misses and false positives are real.** On the 10-sample corpus there was
  1 false positive and 2 false negatives. A delivery code that looks like an
  Aadhaar can be masked; a phone number split across lines can be missed.
- **Languages were not studied.** Only the languages in the corpus were tried.
- **Names need the optional neural path.** `PERSON` is not found by the default
  build. With the neural extras it can be found, but that path was not measured:
  no neural latency or quality number exists in the report.
- **The upstream provider still receives all non-detected text.** Masking removes
  the values that were found. The rest of your prompt — context, names of
  places, account details, medical facts, free text — reaches the provider as
  written.

## Identity, keys and data

- **Static API keys only.** A key is a static string in a keys file. There is no
  rotation, expiry, scope or revocation flow.
- **No tenant isolation.** All keys share one process, one policy and one audit
  database. There is no per-tenant policy, quota, rate limit or data separation.
  Do not serve two customers from one instance.
- **The vault is per request, in memory.** Placeholders are mapped back to values
  for the reply of the same request only. Nothing is stored for a later request,
  so a follow-up call cannot re-use an earlier placeholder.
- **The audit log is metadata only, by design.** It keeps timestamp, key id,
  entity counts, decision and latency. Because it keeps no request text, you
  cannot replay a request or prove after the fact what a specific request
  contained.
- **Keys and the audit database live in plain files.** The keys file and the
  SQLite database are not encrypted at rest. Protect the volume yourself.
- **One process, one SQLite file.** It is not built for many writers or for
  horizontal scaling.

## Claims this project does not make

- **No compliance claims.** Nothing here shows conformance with the DPDP Act, the
  GDPR or any other rule, and no certification, audit or attestation exists.
  Masking fields is not the same as a lawful basis, consent, retention policy or
  data-processing agreement.
- **Not penetration-tested.** No external review, fuzzing campaign or red-team
  exercise was done. The leak tests check the paths they cover on this code, at
  this commit.
- **No availability promise.** No SLA, no uptime history, no load test.
- **No cost claim.** Token counts, provider billing and model behaviour were not
  measured.

## If you need more than this

This project was built to be small and readable. If you need streaming,
tenancy, key rotation, a managed vault, policy review or an evaluation on your
own traffic, use a system built for that, and run your own measurement before
you rely on it.
