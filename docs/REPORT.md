# Tijori Lite — Mini Project Report

**Title:** Tijori Lite: A Local Privacy Gateway for LLM Requests  
**Course:** Mini Project (BCS586)  
**Department:** Computer Science and Engineering  
**Academic year:** 2026–27

## Abstract

Tijori Lite is a self-hosted FastAPI gateway for OpenAI-compatible chat requests. It detects a fixed set of sensitive values, applies a YAML policy, masks or blocks those values, forwards only allow-listed masked text to a model provider, restores placeholders in the reply, and writes one metadata-only SQLite audit row. It is a small experiment with a finite, tested scope. It does not claim compliance with any law or standard, and it does not claim to prevent all leaks.

## 1. Problem context

People paste identifiers and credentials into LLM chats. Those prompts can reach a model provider. India's Digital Personal Data Protection Act, 2023 provides regulatory context for personal-data handling. This project is not a compliance solution.

## 2. System architecture

Figure 1 shows the overall architecture. Browser clients and the Chromium side panel call the local FastAPI gateway. The gateway authenticates the request, enforces body limits, parses JSON, runs detection and policy, masks with an in-memory vault, forwards allow-listed fields, restores placeholders, and writes metadata-only audit rows. The provider can be an online service or local Ollama.

![Figure 1. System architecture](report-assets/fig_5_4_architecture.png)

## 3. Internal request pipeline

Figure 2 shows the internal pipeline: authenticate, enforce body limit, parse and validate JSON, detect sensitive values, apply policy, mask with placeholders, block before upstream if required, forward allow-listed fields, restore the reply, and audit metadata only.

![Figure 2. Internal request pipeline](report-assets/fig_5_5_pipeline.png)

## 4. Online and local flows

Figure 3 compares the online provider flow with the local Ollama flow. In the local flow, data leaves only to the model running on the same machine.

![Figure 3. Online versus local flow](report-assets/fig_5_6_online_vs_local.png)

## 5. Chat preflight and automatic masking

Figure 4 shows the chat preflight flow: the user types or pastes text, the browser calls `/ui/preflight`, the gateway detects and applies policy, and the UI shows a sensitive-data card with before and after masking. The Gateway proof shows the same two sections after sending.

![Figure 4. Chat preflight and Gateway proof](report-assets/fig_5_7_chat_gateway_proof.png)

![Figure 4b. Gateway proof illustrative render](report-assets/screenshot_7_3_gateway_proof.png)

## 6. Document upload flow

Figure 5 shows document upload: validate size and extension, extract text (TXT, MD, DOCX, DOC, PDF OCR, image OCR), detect sensitive values, apply policy. Blocked documents are excluded from chat context. Masked documents can be downloaded and used as chat context.

![Figure 5. Document upload workflow](report-assets/fig_5_8_document_workflow.png)

## 7. Vault and restore lifecycle

Figure 6 shows the vault lifecycle: per-request vault, placeholder format `<TJ_ENTITY_n_nonce>`, in-memory only, restore only issued placeholders, and short-lived mask sessions for `/ui/mask` and `/ui/restore`. Fail-closed paths stop the request before anything is forwarded.

![Figure 6. Vault and fail-closed paths](report-assets/fig_5_9_vault_fail_closed.png)

## 8. Sensitive-data scope

Figure 7 shows the scope summary.

![Figure 7. Sensitive-data scope summary](report-assets/fig_scope_summary.png)

![Figure 7b. Scope panel illustrative render](report-assets/screenshot_7_4_scope_panel.png)

In scope — masked: AADHAAR, PAN, GSTIN, IFSC, UPI_ID, IN_MOBILE, JWT, and labelled document fields PERSON, ADDRESS, DOB, GENDER.

In scope — blocked: PEM_PRIVATE_KEY, AWS_SECRET_KEY, OPENAI_KEY, ANTHROPIC_KEY, GITHUB_TOKEN, AWS_ACCESS_KEY.

Allowed by default: EMAIL.

Out of scope: credit/debit card numbers, bank account numbers, passport/voter ID/driving licence, PIN code, IP/device identifiers, arbitrary passwords or passphrases not matching patterns, unlabelled names/addresses/DOB/gender in free prose unless optional neural PERSON is enabled, non-Indian phone numbers, adversarial obfuscation, and image content outside the document/OCR workflow.

This is what the policy and detector cover. It is not a legal compliance guarantee.

## 9. Working and design

The web app provides welcome and workspace setup, chat with Gateway proof, document upload and masked downloads, model provider switching between local and online, client-key management, masked-only export tray, and light/dark/system theme. The extension side panel shares the same look and adds a masked session tray and `.docx` export. The optional ChatGPT composer bridge masks prompts on chatgpt.com and chat.openai.com.

Fail-closed behavior: detector errors, invalid policies, oversized bodies, and block-policy findings stop the request before anything is forwarded. Policy validation rejects unknown entity types, invalid actions, duplicate keys, and unknown top-level keys. Body and upload limits are enforced. The audit log stores metadata only: id, timestamp, key id, entity counts, decision, and latency. Placeholders are restored only for the request that issued them. Answers over 500 words are delivered as downloadable documents. Masked-only export uses the session tray.

## 10. Results

Evaluation used a synthetic corpus: 286 rows and 210 gold spans. The rule detector achieved precision, recall, and F1 of 100%, with a 95% Wilson confidence interval of 98.2% to 100%. Detection latency median was 0.04 ms and p95 was 0.08 ms on this machine. This is a tiny synthetic corpus, not real traffic. The optional neural PERSON path was not measured.

Tests were run with `python -m pytest -q`: 595 passed, 2 skipped. `ruff check .` passed.

## 11. Limitations

- Detection covers only the listed entity types.
- Adversarial evasion was not tested.
- Text that was not detected still reaches the upstream provider.
- Rule-based PERSON, ADDRESS, DOB, and GENDER detection relies on visible labels or common card layouts.
- Static API keys only, single process, one SQLite audit file, no tenancy or key rotation, no encryption at rest.
- Browser workspace data is local and unencrypted.
- The ChatGPT bridge is narrow and DOM-specific.
- Vaults are short-lived and in memory.
- The audit log is metadata only and cannot replay a request.
- No compliance claim, certification, penetration test, or SLA is made.

## 12. Conclusion

Tijori Lite masks the listed, detected identifiers before configured LLM calls, restores placeholders in replies, and exposes a Gateway proof panel. It is useful within its tested scope. It is not a guarantee of complete detection or a compliance solution.

![Figure 8. Welcome screen illustrative render](report-assets/screenshot_7_1_welcome_workspace.png)
PY