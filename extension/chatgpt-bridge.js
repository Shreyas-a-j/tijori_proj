/* Tijori Lite bridge for ChatGPT: mask before sending and restore locally. */
(function () {
  "use strict";

  const HOST_ID = "tijori-bridge-host";
  const PLACEHOLDER_HINT_RE = /<TJ_[A-Z0-9_]+_\d+/;
  const SESSION_TTL_MS = 10 * 60 * 1000;
  const MAX_PENDING_SESSIONS = 20;
  const COMPOSER_SELECTOR = "#prompt-textarea, div.ProseMirror[contenteditable='true'], form textarea";
  const SEND_SELECTOR = "#composer-submit-button, button[data-testid='send-button'], form button[type='submit']";
  const ASSISTANT_SELECTOR = "[data-message-author-role='assistant']";

  let pendingSessions = [];
  let busy = false;
  let allowedMaskedText = "";
  let allowedMaskedUntil = 0;
  let panel = null;
  let scanTimer = 0;
  const restoredByNode = new WeakMap();
  const scanningNodes = new WeakSet();

  function delay(ms) {
    return new Promise(function (resolve) { window.setTimeout(resolve, ms); });
  }

  function describeCounts(counts) {
    if (!counts || typeof counts !== "object") return "";
    const parts = Object.keys(counts).map(function (type) {
      return type + " × " + counts[type];
    });
    return parts.length ? "Entity types: " + parts.join(", ") + "." : "";
  }

  function ensurePanel() {
    if (panel) return panel;
    const host = document.createElement("div");
    host.id = HOST_ID;
    host.setAttribute("data-tijori-status", "idle");
    host.style.position = "fixed";
    host.style.right = "16px";
    host.style.bottom = "16px";
    host.style.zIndex = "2147483647";

    const shadow = host.attachShadow({ mode: "closed" });
    const style = document.createElement("style");
    style.textContent = [
      ":host { all: initial; }",
      ".card { width: min(360px, calc(100vw - 32px)); max-height: 46vh; overflow: auto;",
      "  font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;",
      "  font-size: 12.5px; line-height: 1.5; color: #eaf2ed; background: #10241e;",
      "  border: 1px solid rgba(255,255,255,.16); border-radius: 14px; padding: 12px 13px;",
      "  box-shadow: 0 20px 44px -20px rgba(0,0,0,.65); }",
      ".head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 6px; }",
      ".title { font-size: 10px; font-weight: 800; letter-spacing: .09em; text-transform: uppercase; color: #d9b66f; }",
      ".close { border: 0; background: rgba(255,255,255,.08); color: #dce8e1; width: 22px; height: 22px;",
      "  border-radius: 7px; cursor: pointer; font-size: 14px; line-height: 1; }",
      ".status { color: #dce8e1; overflow-wrap: anywhere; }",
      ".status.blocked, .status.error { color: #ffb4ad; }",
      ".status.restored { color: #9fe4c8; }",
      ".restored-wrap { margin-top: 9px; border-top: 1px solid rgba(255,255,255,.12); padding-top: 8px; }",
      ".restored-label { font-size: 9.5px; font-weight: 800; letter-spacing: .07em; text-transform: uppercase;",
      "  color: #9fb5ab; margin-bottom: 4px; }",
      ".restored { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; font-family: ui-monospace, SFMono-Regular, Menlo, monospace;",
      "  font-size: 11px; line-height: 1.55; color: #f1f7f3; }"
    ].join("\n");
    shadow.appendChild(style);

    const card = document.createElement("div");
    card.className = "card";
    card.hidden = true;

    const head = document.createElement("div");
    head.className = "head";
    const title = document.createElement("span");
    title.className = "title";
    title.textContent = "Tijori Lite bridge";
    const close = document.createElement("button");
    close.className = "close";
    close.type = "button";
    close.setAttribute("aria-label", "Close Tijori bridge panel");
    close.textContent = "×";
    close.addEventListener("click", function () {
      clearRestored();
      card.hidden = true;
      host.setAttribute("data-tijori-status", "idle");
      host.removeAttribute("data-tijori-restored");
    });
    head.appendChild(title);
    head.appendChild(close);

    const status = document.createElement("div");
    status.className = "status";
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");

    const restoredWrap = document.createElement("div");
    restoredWrap.className = "restored-wrap";
    restoredWrap.hidden = true;
    const restoredLabel = document.createElement("div");
    restoredLabel.className = "restored-label";
    restoredLabel.textContent = "Restored reply (kept local to this panel)";
    const restored = document.createElement("pre");
    restored.className = "restored";
    restoredWrap.appendChild(restoredLabel);
    restoredWrap.appendChild(restored);

    card.appendChild(head);
    card.appendChild(status);
    card.appendChild(restoredWrap);
    shadow.appendChild(card);

    const root = document.body || document.documentElement;
    if (root) root.appendChild(host);
    panel = {
      host: host,
      card: card,
      status: status,
      restoredWrap: restoredWrap,
      restored: restored
    };
    return panel;
  }

  function clearRestored() {
    if (!panel) return;
    panel.restored.textContent = "";
    panel.restoredWrap.hidden = true;
    panel.host.removeAttribute("data-tijori-restored");
  }

  function setStatus(kind, message) {
    const p = ensurePanel();
    p.host.setAttribute("data-tijori-status", kind);
    p.card.hidden = false;
    p.status.className = "status " + kind;
    p.status.textContent = message || "";
    if (kind !== "restored") clearRestored();
  }

  function warningMessage(warning) {
    if (!warning || typeof warning !== "object") return "";
    return typeof warning.message === "string" ? warning.message.slice(0, 300) : "";
  }

  function showRestored(text, warning) {
    const p = ensurePanel();
    p.host.setAttribute("data-tijori-status", "restored");
    p.host.setAttribute("data-tijori-restored", "true");
    p.card.hidden = false;
    p.status.className = "status restored";
    const extra = warningMessage(warning);
    p.status.textContent = "Reply restored locally by Tijori." + (extra ? " " + extra : "");
    p.restored.textContent = text;
    p.restoredWrap.hidden = false;
  }

  function showUnrestored(maskedText, warning) {
    const p = ensurePanel();
    p.host.setAttribute("data-tijori-status", "restored-masked");
    p.host.setAttribute("data-tijori-restored", "masked");
    p.card.hidden = false;
    p.status.className = "status error";
    const extra = warningMessage(warning);
    p.status.textContent = "Placeholders could not be restored locally. Showing the masked reply." + (extra ? " " + extra : "");
    p.restored.textContent = maskedText;
    p.restoredWrap.hidden = false;
  }

  function sendBridgeMessage(payload) {
    return new Promise(function (resolve) {
      try {
        if (!chrome || !chrome.runtime || !chrome.runtime.sendMessage) {
          resolve({ ok: false, code: "bridge_unavailable" });
          return;
        }
        chrome.runtime.sendMessage(payload, function (response) {
          if (chrome.runtime.lastError) {
            resolve({ ok: false, code: "bridge_unavailable" });
            return;
          }
          resolve(response && typeof response === "object" ? response : { ok: false, code: "bridge_unavailable" });
        });
      } catch (error) {
        resolve({ ok: false, code: "bridge_unavailable" });
      }
    });
  }

  function closestComposer(target) {
    if (!(target instanceof Element)) return null;
    return target.closest(COMPOSER_SELECTOR);
  }

  function findComposer() {
    return document.querySelector("#prompt-textarea") ||
      document.querySelector("div.ProseMirror[contenteditable='true']") ||
      document.querySelector("form textarea");
  }

  function findSendButton() {
    return document.querySelector("#composer-submit-button") ||
      document.querySelector("button[data-testid='send-button']") ||
      document.querySelector("form button[type='submit']");
  }

  function isSendControl(target) {
    return target instanceof Element ? target.closest(SEND_SELECTOR) : null;
  }

  function composerText(node) {
    if (!node) return "";
    if (node.tagName === "TEXTAREA" || node.tagName === "INPUT") {
      return String(node.value || "").trim();
    }
    return String(node.innerText || node.textContent || "").replace(/\u00a0/g, " ").trim();
  }

  function normalizedText(value) {
    return String(value || "").replace(/\r\n?/g, "\n").trim();
  }

  function composerMatches(node, text) {
    return normalizedText(composerText(node)) === normalizedText(text);
  }

  function setComposerText(node, text) {
    if (!node) return false;
    if (node.tagName === "TEXTAREA" || node.tagName === "INPUT") {
      const proto = node.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const descriptor = Object.getOwnPropertyDescriptor(proto, "value");
      try {
        node.focus();
        if (descriptor && descriptor.set) descriptor.set.call(node, text);
        else node.value = text;
      } catch (error) {
        return false;
      }
      try {
        node.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: text }));
      } catch (error) {
        node.dispatchEvent(new Event("input", { bubbles: true }));
      }
      return node.value === text;
    }
    try {
      node.focus();
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(node);
      selection.removeAllRanges();
      selection.addRange(range);
      if (!document.execCommand("insertText", false, text)) return false;
    } catch (error) {
      return false;
    }
    return normalizedText(composerText(node)) === normalizedText(text);
  }

  function isAllowedMaskedSubmission(composer) {
    return !!(
      allowedMaskedText &&
      Date.now() < allowedMaskedUntil &&
      composerMatches(composer, allowedMaskedText)
    );
  }

  function clearAllowedMaskedSubmission() {
    allowedMaskedText = "";
    allowedMaskedUntil = 0;
  }

  function addPendingSession(sessionId) {
    prunePendingSessions();
    pendingSessions = pendingSessions.filter(function (item) { return item.id !== sessionId; });
    pendingSessions.push({ id: sessionId, created: Date.now() });
    if (pendingSessions.length > MAX_PENDING_SESSIONS) {
      pendingSessions = pendingSessions.slice(-MAX_PENDING_SESSIONS);
    }
  }

  function prunePendingSessions() {
    const cutoff = Date.now() - SESSION_TTL_MS;
    pendingSessions = pendingSessions.filter(function (item) { return item.created >= cutoff; });
  }

  function failureMessage(response) {
    const code = response && response.code;
    if (code === "blocked") {
      const types = response && Array.isArray(response.entity_types)
        ? response.entity_types.filter(function (item) { return typeof item === "string"; }).slice(0, 12)
        : [];
      return "Blocked by policy" + (types.length ? ": " + types.join(", ") : "") + ". The prompt was not sent.";
    }
    if (code === "no_workspace") {
      return "Open the Tijori Lite side panel and create or enter a workspace before sending.";
    }
    if (code === "auth") {
      return "The workspace client key was not accepted. Re-enter a key in the side panel.";
    }
    if (code === "too_large") {
      return "The prompt is too large to mask. The prompt was not sent.";
    }
    if (code === "invalid_request") {
      return "The prompt could not be validated. The prompt was not sent.";
    }
    if (code === "bridge_unavailable") {
      return "Tijori bridge is unavailable. The prompt was not sent.";
    }
    return "Masking failed. The prompt was not sent.";
  }

  function dispatchEnter(composer) {
    composer.dispatchEvent(new KeyboardEvent("keydown", {
      key: "Enter",
      code: "Enter",
      keyCode: 13,
      which: 13,
      bubbles: true,
      cancelable: true
    }));
  }

  async function waitForSendButton(timeoutMs) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const button = findSendButton();
      if (button && !button.disabled) return button;
      await delay(50);
    }
    return null;
  }

  async function submitMasked(composer, masked, original, sessionId) {
    clearAllowedMaskedSubmission();
    if (!setComposerText(composer, masked) || !composerMatches(composer, masked)) {
      setComposerText(composer, original);
      pendingSessions = pendingSessions.filter(function (item) { return item.id !== sessionId; });
      setStatus("error", "Could not place the masked prompt in the composer. The prompt was not sent.");
      return false;
    }
    allowedMaskedText = masked;
    allowedMaskedUntil = Date.now() + 5000;
    const button = await waitForSendButton(900);
    if (button) {
      button.click();
    } else {
      composer.focus();
      dispatchEnter(composer);
    }
    const deadline = Date.now() + 1600;
    while (Date.now() < deadline) {
      await delay(100);
      if (!composerMatches(composer, masked)) {
        clearAllowedMaskedSubmission();
        return true;
      }
    }
    clearAllowedMaskedSubmission();
    if (composerMatches(composer, masked)) {
      setComposerText(composer, original);
      pendingSessions = pendingSessions.filter(function (item) { return item.id !== sessionId; });
      setStatus("error", "Could not send the masked prompt. The prompt was not sent.");
      return false;
    }
    return true;
  }

  async function handleSubmit(composer) {
    if (busy) return;
    const original = composerText(composer);
    if (!original) return;
    busy = true;
    try {
      clearAllowedMaskedSubmission();
      setStatus("masking", "Masking prompt through the Tijori gateway…");
      const response = await sendBridgeMessage({
        type: "tijori.mask",
        messages: [{ role: "user", content: original }]
      });
      if (!response || response.ok !== true) {
        setStatus(
          response && response.code === "blocked" ? "blocked" : "error",
          failureMessage(response)
        );
        return;
      }
      const messages = Array.isArray(response.messages) ? response.messages : [];
      const masked = messages[0] && typeof messages[0].content === "string" ? messages[0].content : "";
      if (!masked || typeof response.session_id !== "string" || !response.session_id) {
        setStatus("error", failureMessage({ code: "gateway_error" }));
        return;
      }
      if (composerText(composer) !== original) {
        setStatus("error", "Prompt changed before masking finished. Nothing was sent.");
        return;
      }
      addPendingSession(response.session_id);
      const counts = response.entity_counts && typeof response.entity_counts === "object"
        ? response.entity_counts
        : {};
      clearRestored();
      setStatus("masked", "Masked prompt sent. " + describeCounts(counts));
      await submitMasked(composer, masked, original, response.session_id);
    } catch (error) {
      setStatus("error", "Masking failed. The prompt was not sent.");
    } finally {
      busy = false;
    }
  }

  function onKeyDown(event) {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
    const composer = closestComposer(event.target);
    if (!composer) return;
    if (isAllowedMaskedSubmission(composer)) return;
    if (!composerText(composer)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    handleSubmit(composer);
  }

  function onClick(event) {
    const button = isSendControl(event.target);
    if (!button) return;
    const composer = findComposer();
    if (!composer) return;
    if (!composerText(composer)) return;
    if (isAllowedMaskedSubmission(composer)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    handleSubmit(composer);
  }

  function onSubmit(event) {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    const composer = form.querySelector("#prompt-textarea, div.ProseMirror[contenteditable='true'], textarea");
    if (!composer) return;
    if (!composerText(composer)) return;
    if (isAllowedMaskedSubmission(composer)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    handleSubmit(composer);
  }

  async function restoreReplyText(text) {
    prunePendingSessions();
    if (!pendingSessions.length) return { text: "", warning: null };
    let lastWarning = null;
    const candidates = pendingSessions.slice().reverse();
    for (const item of candidates) {
      const response = await sendBridgeMessage({
        type: "tijori.restore",
        session_id: item.id,
        text: text
      });
      if (response && response.ok === true) {
        const warning = response.restore_warning || null;
        if (typeof response.text === "string" && response.text !== text) {
          return { text: response.text, warning: warning };
        }
        if (warning) lastWarning = warning;
        continue;
      }
      if (!response || response.code !== "session_unavailable") {
        return { text: "", warning: lastWarning };
      }
    }
    return { text: "", warning: lastWarning };
  }

  async function scanReplies() {
    scanTimer = 0;
    prunePendingSessions();
    if (!pendingSessions.length) return;
    const nodes = Array.from(document.querySelectorAll(ASSISTANT_SELECTOR));
    for (const node of nodes) {
      if (scanningNodes.has(node)) continue;
      const text = String(node.innerText || node.textContent || "").trim();
      if (!text || !PLACEHOLDER_HINT_RE.test(text)) continue;
      if (restoredByNode.get(node) === text) continue;
      scanningNodes.add(node);
      try {
        const result = await restoreReplyText(text);
        restoredByNode.set(node, text);
        if (result.text) showRestored(result.text, result.warning);
        else showUnrestored(text, result.warning);
      } finally {
        scanningNodes.delete(node);
      }
    }
  }

  function scheduleScan() {
    if (scanTimer) window.clearTimeout(scanTimer);
    scanTimer = window.setTimeout(function () {
      scanReplies().catch(function () {});
    }, 650);
  }

  function startObserver() {
    const root = document.body || document.documentElement;
    if (!root) return;
    const observer = new MutationObserver(function () {
      prunePendingSessions();
      if (pendingSessions.length) scheduleScan();
    });
    observer.observe(root, { childList: true, subtree: true, characterData: true });
  }

  document.addEventListener("keydown", onKeyDown, true);
  document.addEventListener("click", onClick, true);
  document.addEventListener("submit", onSubmit, true);

  if (document.body) startObserver();
  else document.addEventListener("DOMContentLoaded", startObserver, { once: true });
})();
