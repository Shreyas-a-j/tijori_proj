# Report Assets (`docs/report-assets/`)

This directory holds rendered architecture/flow diagrams, Mermaid source files (`.mmd`), and the checklist of real application screenshots required to replace placeholders in `Final Report.pdf`.

## Diagrams (Generated)

| Figure | PNG File | Mermaid Source | Description |
|---|---|---|---|
| Fig. 5.4 | `fig_5_4_architecture.png` | `fig_5_4_architecture.mmd` | Overall architecture: web app + extension → local FastAPI gateway → online provider or local Ollama; policy YAML, keys file, in-memory vault, metadata-only SQLite audit |
| Fig. 5.5 | `fig_5_5_pipeline.png` | `fig_5_5_pipeline.mmd` | Internal request pipeline: auth → body limit → JSON validation → detection → policy → masking → upstream → restore → audit |
| Fig. 5.6 | `fig_5_6_online_vs_local.png` | `fig_5_6_online_vs_local.mmd` | Online provider flow vs local/offline (Ollama) flow showing the machine trust boundary |
| Fig. 5.7 | `fig_5_7_chat_gateway_proof.png` | `fig_5_7_chat_gateway_proof.mmd` | Chat preflight, automatic masking and Gateway proof (Before / After masking) |
| Fig. 5.8 | `fig_5_8_document_workflow.png` | `fig_5_8_document_workflow.mmd` | Document upload → text extraction → detection → policy → masked download / blocked exclusion |
| Fig. 5.9 | `fig_5_9_vault_fail_closed.png` | `fig_5_9_vault_fail_closed.mmd` | Vault/restore lifecycle and fail-closed rejection paths |

## Screenshot Placeholders (To Capture)

Save real screenshots under `docs/report-assets/` with the filenames below (use synthetic/demo data only — never real personal data or live API keys):

| Figure | Expected Filename | Capture Instruction |
|---|---|---|
| Fig. 7.1 | `screenshot_7_1_welcome_workspace.png` | Start gateway (`uvicorn tijori_lite.app:app --host 127.0.0.1 --port 8080`), open `http://127.0.0.1:8080/`, capture the Welcome / Workspace setup screen showing *Generate a new workspace* and *Enter with an existing client key*. |
| Fig. 7.2 | `screenshot_7_2_chat_before_masking.png` | Enter a synthetic prompt containing sample PII (e.g., synthetic PAN `ABCPE1234F`, sample mobile number) in the chat composer before sending; capture the full chat window. |
| Fig. 7.3 | `screenshot_7_3_gateway_proof.png` | Send the synthetic prompt and open the **Gateway proof** panel showing *Before masking*, *After masking* (`<TJ_...>` placeholders), policy decision, entity counts, and raw vs restored reply. |
| Fig. 7.4 | `screenshot_7_4_scope_panel.png` | Open the sensitive-data scope / policy view or sidebar panel showing masked, blocked, and allowed entity types; capture clearly with readable labels. |
| Fig. 7.5 | `screenshot_7_5_document_upload.png` | Upload a synthetic `.txt`/`.pdf`/`.docx` containing labelled fields (Name, DOB, PAN, Aadhaar) in **Documents**; capture highlighted findings, masked preview, and `.docx`/`.md` download buttons. |
| Fig. 7.6 | `screenshot_7_6_model_provider.png` | Open **Model provider** in the sidebar; capture the local (Ollama) vs online OpenAI-compatible provider selector and base URL/model controls (do not show any real API key). |
| Fig. 7.7 | `screenshot_7_7_audit_log.png` | Run `python -m tijori_lite.audit --db data/audit.db --tail 10` in a terminal; capture the metadata-only rows (`id`, `ts`, `key_id`, `entity_counts`, `decision`, `latency_ms`). |
| Fig. 7.8 | `screenshot_7_8_extension_sidepanel.png` | Load `extension/` unpacked in Chrome/Edge, click the Tijori Lite toolbar icon, and capture the side panel with Chat/Documents/Model/Keys tabs and Session tray handle visible. |
| Fig. 7.9 | `screenshot_7_9_comparison.png` | Capture a side-by-side comparison of local Ollama vs online provider (or ChatGPT bridge local masked/restored panel) using synthetic data only. |
