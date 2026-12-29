# Tijori Lite masking-proof UI and document workflow — design

Date: 2026-12-28

## Intent and why

The current page at `GET /` is a chat form, but it does not show what the
gateway actually did. The user wants strong, visible evidence that private
information is being masked before an upstream model sees it, together with a
document workflow:

1. Chat with the model through the gateway.
2. See the original input, the masked payload sent upstream, the policy decision
   and the restored reply for every request.
3. Upload several documents at once, have their text extracted and masked, and
   use them as context for the chat instruction.
4. Download masked versions of uploaded documents and an answer document.
5. If an answer is more than 500 words, deliver it as a downloadable document
   instead of rendering the whole answer in the chat.

## Goals

- A single-page browser UI served at `GET /` with three areas: chat, document
  upload queue, and export/download actions.
- A per-turn "Gateway proof" view showing:
  - original text with detected spans highlighted and labelled by entity type;
  - the exact masked payload sent upstream (placeholders visible);
  - policy decision badge, entity counts, blocked entity types and latency;
  - the raw upstream reply containing placeholders (when the model echoed them)
    next to the restored reply returned to the user.
- Bulk document upload from the browser for `.txt`, `.md`, `.markdown`, `.pdf`,
  `.docx`, `.doc`, `.jpg`, `.jpeg`, `.png`.
- Per-file result showing extraction status, detected spans, masked text,
  decision, warnings and a masked-document download.
- Chat requests include the extracted text of non-blocked uploaded documents as
  context, with a visible context-budget warning when the text is truncated.
- Answers over 500 words are shown in the chat only as a short preview plus a
  word count, and are delivered as a downloadable `.docx` (with `.md` as an
  alternative). Short answers render in the chat and are still downloadable.
- Output documents are generated server-side as `.docx` (minimal OOXML built
  with Python's standard library) and as `.md`/`.txt` text where useful.
- Existing `POST /v1/chat/completions` contract and OpenAI-compatible response
  shape stay unchanged.

## Non-goals

- No streaming responses.
- No vector search, embeddings, RAG indexing or multi-turn document memory on
  the server.
- No server-side storage of uploaded files or extracted text. Files are processed
  in memory / temporary files that are deleted immediately.
- No preservation of PDF page layout or image formatting in masked outputs;
  masked documents are text documents (`.docx`, `.md`, `.txt`).
- No new Python packages. Text extraction uses system tools already present
  (`pdftotext`, `tesseract`, `libreoffice`/`soffice`) and standard library
  parsing, with a clear per-file error if a tool is unavailable.
- No promise that OCR or extraction is perfect; extraction warnings are shown
  in the UI.
- No compliance or leak-prevention claims.

## Constraints and existing state

- `tijori_lite/app.py` serves `GET /`, `GET /healthz` and
  `POST /v1/chat/completions`; `tijori_lite/static/index.html` is a plain
  HTML/JS page with no external assets.
- `Pipeline.process` returns `(status, response_json, AuditRecord)`; it masks
  each message, forwards allow-listed fields, restores placeholders and writes
  one metadata-only audit row.
- The audit log must stay metadata-only. No request text, reply text or matched
  values may be logged, audited or placed in error messages.
- The vault is per request. Chat context must therefore be sent as original
  text on every turn so each request masks it with its own vault.
- `config.py` owns environment configuration; new settings must keep existing
  defaults and tests working.
- The proxy body limit (`TIJORI_MAX_BODY_BYTES`, default 1,000,000 bytes) still
  protects chat requests. Uploads need a separate per-file cap.

## Parts decided with the user

- Chat interface with visible before-masking, masked payload and returned data.
- Bulk upload of multiple documents at once.
- After upload, the user can give instructions in the chat (for example, analyse
  the documents).
- Outputs include masked documents and an answered document.
- Supported upload types: PDF, DOC/DOCX, TXT, MD, JPEG/JPG/PNG.
- Answers over 500 words are delivered as a document instead of a long chat
  message.

## Builder's calls (not explicitly chosen by the user)

- **New endpoints under `/ui/*`** rather than changing the OpenAI response shape:
  - `POST /ui/documents/process`: authenticate, decode one uploaded file,
    extract text, run the detector/policy/masking, write one metadata-only audit
    row, and return the trace for the UI. The browser sends selected files one
    at a time so a bulk upload does not depend on one giant request; the UI
    still presents and handles them as one bulk upload queue.
  - `POST /ui/chat`: authenticate, accept chat messages plus optional uploaded
    document text, build the context message, run the same pipeline with trace
    capture, and return restored reply plus proof data.
  - `POST /ui/export`: authenticate and return a generated `.docx`, `.md` or
    `.txt` document for the requested content.
- **Trace capture in the pipeline**: add an optional trace output to
  `Pipeline.process` (default `None`, so existing callers and responses are
  unchanged). Trace contains per-message findings (type/offset/action only, no
  values), masked messages, decision/entity counts, raw upstream reply content
  before restoration and restored content. Trace is returned only to the
  authenticated UI caller and is never logged or audited.
- **Document extraction**:
  - `.txt`/`.md`/`.markdown`: UTF-8 decode (BOM tolerant, invalid bytes
    replaced with a warning).
  - `.docx`: read `word/document.xml` from the zip with the standard library.
  - `.doc`: convert to text with a temporary `soffice --headless` call; report a
    clear error if unavailable.
  - `.pdf`: `pdftotext -layout` on a temporary file; if it yields no text, try
    `pdftoppm` + `tesseract` OCR when available, otherwise report no extractable
    text.
  - Images (`.jpg`, `.jpeg`, `.png`): `tesseract` OCR on a temporary file with
    a timeout; report a clear error if tesseract is missing or no text is found.
  - All subprocesses use argument lists (no shell), temporary directories and
    timeouts. Limits: per-file upload size `TIJORI_MAX_UPLOAD_BYTES` (default
    5,000,000 bytes) and extracted text cap per file (default 200,000
    characters) with a visible warning when truncated. No new Python packages.
- **Context budget**: chat context from uploaded documents is truncated to
  `TIJORI_UI_CONTEXT_CHARS` (default 12,000 characters total) with a visible
  notice. Documents marked `blocked` are not included as context.
- **Document processing audit**: each processed document writes one
  metadata-only audit row (`allowed`, `masked` or `blocked`, entity counts,
  key id, latency). Exports make no model call and need no audit row.
- **Long-answer rule**: count words by whitespace (`content.split()`). If 500
  or more? The requirement says "more than 500", so strictly `> 500`: show a
  short preview and a note in chat, and provide a `.docx` download (attempt to
  start it automatically once, with a persistent manual button too) plus `.md`.
- **Upload formats**: accept the requested extensions; unknown extensions or
  malformed files are rejected per file without stopping the rest of the bulk
  upload.

## Builder-check resolutions

- Context budget is shared across active uploaded documents with a per-document
  share (`max(500, budget // active_docs)`), and document chips are interactive
  so the user can include or exclude each non-blocked document. Every truncation
  is reported per document in the response/UI.
- The 200,000-character extraction cap is applied before detection. Anything
  past the cap is not scanned or exported, and the document is marked truncated.
- Rejections on the UI endpoints write metadata-only audit rows where the
  existing pipeline records them (`rejected_auth`, `rejected_oversize`,
  `rejected_invalid`); `/ui/export` writes no audit row.
- The Gateway proof shows the current user message prominently and lists all
  outbound messages (including the masked document-context message) in a
  collapsible section. For long replies only a preview is rendered in chat and
  in the proof card; the full restored answer stays in the answer document.
- A blocked document returns HTTP 200 with a normal per-file result
  (`decision: "blocked"`, empty `masked_text`) and includes the extracted text
  and finding offsets so the UI can highlight what triggered the block. The
  document is excluded from chat context.

## Security and fail-closed rules

- All `/ui/*` endpoints use the same bearer key verification as
  `/v1/chat/completions`; auth is required whenever keys are configured.
- `/ui/chat` uses the same body-size check, JSON validation and pipeline as
  `/v1/chat/completions`.
- `/ui/documents/process` enforces the upload size cap and allowed extensions
  before extraction; extraction failures reject that file locally.
- Policy `block` findings on a document mark that document blocked; masked text
  is not produced and it is excluded from chat context.
- Detector or policy failures fail closed for that request; no upstream call.
- Uploaded text, extracted text and replies are never written to logs, audit
  rows or error messages. Error responses use generic reasons and entity types
  only.
- Temporary files are removed after extraction; uploads are not persisted.
- Filenames are shown in the UI, escaped as text (no HTML injection).

## UI shape

A single page with header, key/model controls, and three stacked panels:

1. **Documents** — multi-file picker, upload queue with per-file status, then a
   result card per file with decision badge, entity counts, warnings, before
   text with highlighted spans, masked text, and "Download masked .docx" /
   ".md" buttons. Non-blocked files are added to the chat context list.
2. **Chat** — message log with input box and attached-document chips. Each user
   turn has a collapsible "Gateway proof" card:
   - **Before** (original message with highlighted entity spans and type tags)
   - **Sent to model** (masked message with placeholders)
   - **Decision** (masked/allowed/blocked, counts, latency, audit note)
   - **Model reply before restore** (placeholders) and **Returned to you**
     (restored reply)
   For blocked requests, show "Stopped at gateway — upstream not called" with
   entity types and no "sent" payload.
3. **Outputs** — list of downloadable masked documents and answer documents
   generated during the session, including the auto-generated long-answer
   document.

The page stays dependency-free (inline CSS/JS, no external assets) and works
with the existing `GET /` route.

## Tests

- Unit tests for document extraction (txt/md, docx built in-test, pdf/image via
  fake subprocess or skip when system tools are unavailable), truncation,
  unsupported extension and size limit.
- API tests for `/ui/documents/process` (auth, masked result, blocked result,
  findings offsets/types without values in error paths, audit row, no raw text
  in audit/logs), `/ui/chat` (trace shows masked upstream payload and restored
  reply, blocked does not call upstream, auth/body limit), `/ui/export` (docx
  zip contents, auth) and the updated UI page markers.
- Existing 431 tests remain passing; `ruff check .` clean.

## Verification

- Run `pytest -q` and `ruff check .`.
- Exercise the running local proxy against Ollama/mock: upload a synthetic
  document set, send a chat instruction with the fake PAN, confirm the proof
  panel data shows placeholders sent upstream and restored reply, confirm masked
  download document and a >500 word answer document, and confirm no raw values
  appear in audit rows or logs.
