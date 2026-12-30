# Limitations

This file lists what Tijori Lite does not do. Read it before you deploy it or
quote a number from `eval/REPORT.md`. The project is an experiment. Say "it masks
the listed identifiers in the tested scenarios", not more.

## Shape of the API

- **API endpoint is non-streaming.** `POST /v1/chat/completions` answers one
  OpenAI-style request with one complete reply; `stream: true` is out of scope
  there. The browser app's `/ui/chat` endpoint streams over SSE and restores
  placeholders incrementally in the browser.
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
- **Synthetic corpus only.** All quality numbers come from a generated
  hand-written corpus of **286 rows** and **210 gold spans**, tagged `code`,
  `hinglish`, `json`, `near_miss` and `plain`. That is far too small and too
  regular to describe real traffic, and the rule detector scores perfectly on
  the synthetic fixtures it was built against. Read the 95% intervals in
  `eval/REPORT.md` before comparing anything.
- **The published numbers come from the rule detector on that synthetic
  corpus.** The optional neural `PERSON` path is not included and was not
  measured. The report says which detector ran at the top.
- **Adversarial evasion was not evaluated.** No one tested obfuscation, spacing
  or splitting tricks, encodings, homoglyphs, invisible characters or
  translation. A value written in a way the patterns do not expect can pass
  through.
- **Near misses and false positives can happen.** A delivery code that looks
  like an Aadhaar can be masked; a phone number split across lines can be
  missed.
- **Languages were not studied.** Only the languages in the corpus were tried.
- **Document-field and self-identification detection is rule/layout based.**
  The default build finds `PERSON`, `ADDRESS`, `DOB` and `GENDER` from labelled
  fields (including label-only lines whose value is on the next line) and from
  common identity-card layouts, such as a name line next to DOB or gender on an
  Aadhaar/PAN-like card. For `PERSON` only, it also detects common
  self-identification phrases (`<Name> is my name`, `my name is <Name>`,
  `I am <Name>`, `I'm <Name>`, `call me <Name>`, `this is <Name>`, and
  `<Name> is a Person`) and multi-word capitalized name sequences in free
  prose (for example `Shreyas Jadhav is a human.` or `Please contact
  Shreyas Jadhav about the report.`), plus repeats of those names within the
  same message. Single-word names without an explicit cue phrase, lowercase
  names outside cue phrases, names containing stopwords, and unlabelled
  addresses/DOB/gender in free
  prose can still pass through; capitalized phrases can produce false
  positives. The optional neural `PERSON` path was not measured: no neural
  latency or quality number exists in the report.
- **The upstream provider still receives all non-detected text.** Masking removes
  the values that were found. The rest of your prompt — context, names of
  places, account details, medical facts, free text — reaches the provider as
  written.

## Identity, keys and data

- **Static API keys only.** A key is a static string in a keys file. The browser
  app can generate named keys and revoke them, but there is no automatic
  rotation, expiry or per-key scope.
- **No tenant isolation.** All keys share one process, one policy and one audit
  database. There is no per-tenant policy, quota, rate limit or data separation.
  Do not serve two customers from one instance. Browser workspaces are separate
  local records keyed by client key in one browser profile; they are not a
  server-side tenancy boundary.
- **Browser workspace data is local and unencrypted.** In the web app,
  conversations, uploaded document text, outputs, provider settings and the
  masked export tray are stored in this browser's IndexedDB. The extension
  stores per-workspace provider settings and the masked-only session tray in
  `chrome.storage.local`. Raw client keys stay in session storage; online
  provider API keys are session-only and are not persisted in the workspace
  record. Anyone with access to the browser profile can read the workspace
  data, so use a separate browser profile and device controls.
- **The ChatGPT bridge is DOM- and path-specific.** Its content script runs
  only on `chatgpt.com` and `chat.openai.com`, relies on the current composer,
  send-control and reply selectors, and only masks the prompt submitted from
  that composer. It does not cover other sites, earlier conversation turns,
  requests made outside the composer, other extensions or browser changes, and
  a ChatGPT redesign can break interception or restoration. Restored replies
  are shown in a local panel; if restoration is unavailable, the masked reply
  is shown instead.
- **Vaults are short-lived and in memory.** Chat and document requests map
  placeholders back to values only for that response. The separate `/ui/mask`
  helper keeps a transient, client-key-bound session in process memory (with a
  TTL and session cap) so `/ui/restore` can restore placeholders for the same
  key; nothing is written to disk or the audit log, and the mapping is lost on
  expiry, eviction or gateway restart. A follow-up chat request cannot re-use an
  earlier placeholder.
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
