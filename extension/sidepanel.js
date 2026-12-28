(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  };

  const DEFAULT_GATEWAY = "http://127.0.0.1:8080";
  const PRESETS = {
    openai: { baseUrl: "https://api.openai.com", model: "gpt-4o-mini" },
    openrouter: { baseUrl: "https://openrouter.ai/api", model: "openai/gpt-4o-mini" },
    groq: { baseUrl: "https://api.groq.com/openai", model: "llama-3.3-70b-versatile" },
    custom: { baseUrl: "", model: "" }
  };

  function defaultProvider() {
    return {
      mode: "local",
      local: { baseUrl: "http://localhost:11434", model: "qwen2.5:3b", models: [] },
      online: {
        preset: "openai",
        baseUrl: PRESETS.openai.baseUrl,
        model: PRESETS.openai.model,
        models: [],
        apiKey: ""
      }
    };
  }

  function normalizeGateway(value) {
    let raw = String(value || "").trim().replace(/\/+$/, "");
    if (!raw) return "";
    if (!/^https?:\/\//i.test(raw)) raw = "http://" + raw;
    try {
      const url = new URL(raw);
      if (url.protocol !== "http:" && url.protocol !== "https:") return "";
      return url.origin + (url.pathname === "/" ? "" : url.pathname.replace(/\/+$/, ""));
    } catch (error) {
      return "";
    }
  }

  function gatewayOriginPattern() {
    try {
      return new URL(state.gatewayUrl).origin + "/*";
    } catch (error) {
      return "http://127.0.0.1/*";
    }
  }

  const hasExtensionStorage = typeof chrome !== "undefined" && !!chrome.storage;

  async function storageGet(area, keys) {
    if (!hasExtensionStorage || !chrome.storage[area]) return {};
    try {
      return await chrome.storage[area].get(keys);
    } catch (error) {
      return {};
    }
  }

  async function storageSet(area, values) {
    if (!hasExtensionStorage || !chrome.storage[area]) return;
    try {
      await chrome.storage[area].set(values);
    } catch (error) {}
  }

  async function storageRemove(area, keys) {
    if (!hasExtensionStorage || !chrome.storage[area]) return;
    try {
      await chrome.storage[area].remove(keys);
    } catch (error) {}
  }

  const state = {
    view: "chat",
    gatewayUrl: DEFAULT_GATEWAY,
    gatewayOk: false,
    authEnabled: false,
    contextChars: 12000,
    clientKey: "",
    currentKeyId: null,
    keys: [],
    keysFile: "",
    provider: defaultProvider(),
    messages: [],
    docs: [],
    proofs: [],
    nextId: 1,
    busy: false
  };

  /* ---------- Small helpers ---------- */

  function toast(message) {
    const stack = $("toast-stack");
    if (!stack) return;
    const node = el("div", "toast", message);
    stack.appendChild(node);
    window.setTimeout(function () {
      node.classList.add("leaving");
      window.setTimeout(function () { node.remove(); }, 220);
    }, 3000);
  }

  async function readBody(response) {
    try { return await response.json(); } catch (error) { return null; }
  }

  function errorText(body, status) {
    if (status === 422 && body && Array.isArray(body.entity_types)) {
      return "Blocked by policy. Entity types: " + body.entity_types.join(", ");
    }
    if (body && body.error && body.error.message) {
      return body.error.message + " (" + status + ")";
    }
    return "Request failed with status " + status + ".";
  }

  function duplicateJson(value) {
    return JSON.stringify(value);
  }

  function apiFetch(path, options) {
    const opts = Object.assign({}, options || {});
    const headers = Object.assign({}, opts.headers || {});
    if (state.clientKey) headers.Authorization = "Bearer " + state.clientKey;
    opts.headers = headers;
    return fetch(state.gatewayUrl + path, opts).catch(function () {
      const error = new Error("Cannot reach the gateway at " + state.gatewayUrl + ".");
      error.code = "unreachable";
      throw error;
    });
  }

  function updateChrome() {
    $("gw-url-label").textContent = state.gatewayUrl;
    const mode = state.provider.mode;
    const model = mode === "local" ? state.provider.local.model : state.provider.online.model;
    $("gw-provider-label").textContent = (mode === "local" ? "Local" : "Online") + " · " + (model || "no model");
    const conn = $("conn");
    const connText = $("conn-text");
    conn.classList.toggle("ok", state.gatewayOk);
    conn.classList.toggle("bad", !state.gatewayOk);
    connText.textContent = state.gatewayOk ? "Connected" : "Offline";
    $("offline-banner").classList.toggle("hidden", state.gatewayOk);
    if (!state.gatewayOk) {
      $("offline-text").textContent = "Gateway not reachable at " + state.gatewayUrl + ".";
    }
    renderContextChips();
    updateCounts();
  }

  function updateCounts() {
    const count = state.docs.length;
    if ($("doc-count")) $("doc-count").textContent = String(count);
    if ($("docs-badge")) $("docs-badge").textContent = count + (count === 1 ? " file" : " files");
  }

  function setView(view) {
    if (!["chat", "docs", "keys", "model"].includes(view)) view = "chat";
    state.view = view;
    document.querySelectorAll(".view").forEach(function (node) {
      node.classList.toggle("active", node.id === "view-" + view);
    });
    document.querySelectorAll(".tab-btn").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-view") === view);
    });
    if (view === "keys" && state.gatewayOk) refreshKeys().catch(function () {});
    if (view === "model") {
      renderProviderForm();
      updateHostAccessUi();
      if (state.gatewayOk && state.provider.mode === "local" && !state.provider.local.models.length) {
        fetchModels("local", true);
      }
    }
    if (view === "chat") renderContextChips();
  }

  function setConn(ok) {
    state.gatewayOk = !!ok;
    updateChrome();
  }

  /* ---------- Storage ---------- */

  async function loadState() {
    const local = await storageGet("local", ["gatewayUrl", "provider"]);
    const session = await storageGet("session", ["clientKey", "onlineKey"]);
    if (typeof local.gatewayUrl === "string") {
      const gateway = normalizeGateway(local.gatewayUrl);
      if (gateway) state.gatewayUrl = gateway;
    }
    const base = defaultProvider();
    if (local.provider && typeof local.provider === "object") {
      const saved = local.provider;
      if (saved.mode === "local" || saved.mode === "online") base.mode = saved.mode;
      if (saved.local && typeof saved.local === "object") {
        if (typeof saved.local.baseUrl === "string") base.local.baseUrl = saved.local.baseUrl;
        if (typeof saved.local.model === "string") base.local.model = saved.local.model;
      }
      if (saved.online && typeof saved.online === "object") {
        if (typeof saved.online.preset === "string" && PRESETS[saved.online.preset]) {
          base.online.preset = saved.online.preset;
        }
        if (typeof saved.online.baseUrl === "string") base.online.baseUrl = saved.online.baseUrl;
        if (typeof saved.online.model === "string") base.online.model = saved.online.model;
      }
    }
    if (typeof session.onlineKey === "string") base.online.apiKey = session.onlineKey;
    state.provider = base;
    if (typeof session.clientKey === "string") state.clientKey = session.clientKey;
  }

  function persistProviderConfig() {
    const p = state.provider;
    storageSet("local", {
      provider: {
        mode: p.mode,
        local: { baseUrl: p.local.baseUrl, model: p.local.model },
        online: { preset: p.online.preset, baseUrl: p.online.baseUrl, model: p.online.model }
      }
    });
    storageSet("session", { onlineKey: p.online.apiKey || "" });
  }

  function storeClientKey(key) {
    state.clientKey = key || "";
    if (key) storageSet("session", { clientKey: key });
    else storageRemove("session", ["clientKey"]);
  }

  /* ---------- Gateway connection ---------- */

  function showLock(message) {
    $("lock-message").textContent = message || "Enter a client key to continue.";
    $("lock-error").textContent = "";
    $("lock").classList.remove("hidden");
    window.setTimeout(function () { $("lock-key").focus(); }, 30);
  }

  function hideLock() {
    $("lock").classList.add("hidden");
  }

  function updateGatewayStatus(message, cls) {
    const node = $("gateway-status");
    if (!node) return;
    node.textContent = message || "";
    node.className = "gateway-status" + (cls ? " " + cls : "");
  }

  async function updateHostAccessUi() {
    const button = $("grant-host");
    if (!button) return;
    if (typeof chrome === "undefined" || !chrome.permissions || !chrome.permissions.contains) {
      button.classList.add("hidden");
      return;
    }
    let allowed = false;
    try {
      allowed = await chrome.permissions.contains({ origins: [gatewayOriginPattern()] });
    } catch (error) {
      allowed = false;
    }
    button.classList.toggle("hidden", allowed);
  }

  async function connect() {
    try {
      const response = await fetch(state.gatewayUrl + "/ui/status");
      if (!response.ok) throw new Error("status " + response.status);
      const body = await readBody(response);
      if (!body) throw new Error("invalid status response");
      state.authEnabled = !!body.auth_enabled;
      if (typeof body.ui_context_chars === "number" && body.ui_context_chars > 0) {
        state.contextChars = body.ui_context_chars;
      }
      setConn(true);
      updateGatewayStatus("Connected to " + state.gatewayUrl + " · authentication " + (state.authEnabled ? "enabled" : "off"), "ok");
      updateHostAccessUi();
      if (state.authEnabled && !state.clientKey) {
        showLock("This gateway is protected by a client key. Enter one of your keys to continue.");
      } else {
        await refreshKeys();
        if (!state.authEnabled) hideLock();
      }
      return true;
    } catch (error) {
      setConn(false);
      updateGatewayStatus("Could not reach " + state.gatewayUrl + ". Start the gateway or change the URL above.", "error");
      updateHostAccessUi();
      return false;
    }
  }

  async function refreshKeys() {
    if (state.authEnabled && !state.clientKey) {
      renderKeys();
      return;
    }
    let response;
    try {
      response = await apiFetch("/ui/keys");
    } catch (error) {
      return;
    }
    if (response.status === 401) {
      storeClientKey("");
      state.currentKeyId = null;
      renderKeys();
      if (state.authEnabled) {
        showLock("Your saved client key was not accepted. Enter a valid key to continue.");
      }
      return;
    }
    const body = await readBody(response);
    if (response.ok && body) {
      applyKeys(body);
      if (!state.authEnabled) hideLock();
    }
  }

  function applyKeys(body) {
    state.keys = Array.isArray(body.keys) ? body.keys : [];
    state.currentKeyId = body.current_key_id || null;
    state.authEnabled = !!body.auth_enabled;
    if (typeof body.keys_file === "string" && body.keys_file) state.keysFile = body.keys_file;
    updateCounts();
    renderKeys();
    const mode = state.provider.mode;
    const model = mode === "local" ? state.provider.local.model : state.provider.online.model;
    $("gw-provider-label").textContent = (mode === "local" ? "Local" : "Online") + " · " + (model || "no model");
  }

  function renderKeys() {
    const banner = $("keys-banner");
    if (banner) {
      banner.textContent = "";
      const head = el("h3");
      head.appendChild(document.createTextNode(state.authEnabled ? "Authentication is enabled" : "Authentication is off on localhost"));
      head.appendChild(el(
        "span",
        "badge " + (state.authEnabled ? "allowed" : "neutral"),
        state.authEnabled ? state.keys.length + " active" : "open"
      ));
      banner.appendChild(head);
      banner.appendChild(el(
        "p", "",
        state.authEnabled
          ? "Every API and UI request must present a valid client key. Generate a key for each client without editing config files."
          : "Requests are accepted without a key on this localhost bind. Generate a key below to require authentication immediately."
      ));
      if (state.authEnabled && state.currentKeyId) {
        banner.appendChild(el("p", "", "This extension is signed in with “" + state.currentKeyId + "”."));
      }
    }
    const list = $("keys-list");
    if (!list) return;
    list.textContent = "";
    if (!state.keys.length) {
      list.appendChild(el("div", "doc-list-empty", "No client keys yet."));
    } else {
      state.keys.forEach(function (entry) {
        const item = el("div", "key-item");
        const left = el("div");
        left.style.minWidth = "0";
        left.appendChild(el("div", "key-id", entry.id));
        left.appendChild(el("div", "key-sub", state.currentKeyId === entry.id ? "This extension session" : "Stored as a SHA-256 hash"));
        item.appendChild(left);
        const right = el("div", "key-right");
        if (state.currentKeyId === entry.id) right.appendChild(el("span", "badge allowed", "current"));
        const revoke = el("button", "btn btn-sm", "Revoke");
        revoke.type = "button";
        revoke.addEventListener("click", function () {
          if (revoke.getAttribute("data-armed") !== "1") {
            revoke.setAttribute("data-armed", "1");
            revoke.textContent = "Confirm?";
            revoke.classList.add("btn-danger");
            window.setTimeout(function () {
              if (revoke.isConnected && revoke.getAttribute("data-armed") === "1") {
                revoke.removeAttribute("data-armed");
                revoke.textContent = "Revoke";
                revoke.classList.remove("btn-danger");
              }
            }, 3000);
            return;
          }
          revokeKey(entry.id, revoke);
        });
        right.appendChild(revoke);
        item.appendChild(right);
        list.appendChild(item);
      });
    }
    const pathNode = $("keys-file-path");
    if (pathNode) pathNode.textContent = state.keysFile || "config/keys.yaml";
  }

  async function generateKey() {
    const input = $("new-key-id");
    const msg = $("key-form-msg");
    const id = input.value.trim();
    if (!id) {
      msg.textContent = "Enter a key name.";
      msg.className = "form-msg error";
      input.focus();
      return;
    }
    const button = $("generate-key-btn");
    const wasAuthEnabled = state.authEnabled;
    const hadClientKey = !!state.clientKey;
    button.disabled = true;
    msg.textContent = "";
    msg.className = "form-msg";
    try {
      const response = await apiFetch("/ui/keys", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: duplicateJson({ id: id })
      });
      const body = await readBody(response);
      if (response.status === 401) {
        showLock("Enter a valid existing client key before generating another key.");
        return;
      }
      if (!response.ok || !body) {
        msg.textContent = errorText(body, response.status);
        msg.className = "form-msg error";
        return;
      }
      input.value = "";
      state.keys = Array.isArray(body.keys) ? body.keys : state.keys;
      state.authEnabled = true;
      if (!wasAuthEnabled || !hadClientKey) {
        storeClientKey(body.key || "");
        state.currentKeyId = body.id || null;
        hideLock();
      }
      renderKeys();
      renderReveal(body.id || id, body.key || "");
      msg.textContent = "Generated key “" + (body.id || id) + "”. Copy the raw key now; it will not be shown again.";
      msg.className = "form-msg";
      toast("Client key generated.");
    } catch (error) {
      msg.textContent = error.message || "Could not reach the gateway.";
      msg.className = "form-msg error";
    } finally {
      button.disabled = false;
    }
  }

  function renderReveal(id, key) {
    const card = $("reveal-card");
    if (!card) return;
    $("reveal-key-id").textContent = id;
    $("reveal-key-value").value = key;
    card.classList.remove("hidden");
  }

  async function copyReveal() {
    const input = $("reveal-key-value");
    let copied = false;
    try {
      await navigator.clipboard.writeText(input.value);
      copied = true;
    } catch (error) {
      copied = false;
    }
    if (!copied) {
      try {
        input.focus();
        input.select();
        copied = document.execCommand("copy");
      } catch (error) {
        copied = false;
      }
    }
    toast(copied ? "Key copied to clipboard." : "Select the key and copy manually.");
  }

  async function revokeKey(keyId, button) {
    const msg = $("key-form-msg");
    button.disabled = true;
    try {
      const response = await apiFetch("/ui/keys/" + encodeURIComponent(keyId), { method: "DELETE" });
      const body = await readBody(response);
      if (response.status === 401) {
        showLock("Your client key was not accepted. Enter a valid key to continue.");
        return;
      }
      if (!response.ok || !body) {
        msg.textContent = errorText(body, response.status);
        msg.className = "form-msg error";
        button.disabled = false;
        return;
      }
      const wasCurrent = keyId === state.currentKeyId;
      state.keys = Array.isArray(body.keys) ? body.keys : [];
      state.authEnabled = !!body.auth_enabled;
      msg.textContent = "Revoked key “" + keyId + "”.";
      msg.className = "form-msg";
      if (wasCurrent) {
        state.currentKeyId = null;
        storeClientKey("");
        if (state.authEnabled) {
          showLock("This session's key was revoked. Enter another client key to continue.");
        } else {
          hideLock();
        }
      } else {
        refreshKeys().catch(function () {});
      }
      renderKeys();
      toast("Client key revoked.");
    } catch (error) {
      msg.textContent = error.message || "Could not reach the gateway.";
      msg.className = "form-msg error";
      button.disabled = false;
    }
  }

  async function unlock() {
    const input = $("lock-key");
    const error = $("lock-error");
    const key = input.value.trim();
    if (!key) {
      error.textContent = "Enter a client key.";
      input.focus();
      return;
    }
    const button = $("lock-submit");
    button.disabled = true;
    try {
      const response = await fetch(state.gatewayUrl + "/ui/keys", {
        headers: { Authorization: "Bearer " + key }
      });
      if (!response.ok) {
        error.textContent = "That key was not accepted.";
        input.select();
        return;
      }
      const body = await readBody(response);
      storeClientKey(key);
      input.value = "";
      error.textContent = "";
      hideLock();
      if (body) applyKeys(body);
      await refreshKeys();
      updateChrome();
      toast("Gateway unlocked.");
    } catch (err) {
      error.textContent = "Could not reach the gateway.";
    } finally {
      button.disabled = false;
    }
  }

  /* ---------- Provider settings ---------- */

  function providerCfg(mode) {
    return state.provider[mode || state.provider.mode];
  }

  function renderModelOptions(mode) {
    const list = $(mode + "-model-list");
    if (!list) return;
    list.textContent = "";
    const cfg = providerCfg(mode);
    (cfg.models || []).forEach(function (name) {
      const option = document.createElement("option");
      option.value = name;
      list.appendChild(option);
    });
  }

  function renderProviderForm() {
    const p = state.provider;
    $("local-url").value = p.local.baseUrl || "";
    $("local-model").value = p.local.model || "";
    $("online-url").value = p.online.baseUrl || "";
    $("online-model").value = p.online.model || "";
    $("online-key").value = p.online.apiKey || "";
    $("online-preset").value = p.online.preset || "openai";
    document.querySelectorAll(".seg-btn").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-mode") === p.mode);
    });
    $("provider-local").classList.toggle("hidden", p.mode !== "local");
    $("provider-online").classList.toggle("hidden", p.mode !== "online");
    renderModelOptions("local");
    renderModelOptions("online");
    updateChrome();
  }

  function setProviderMode(mode) {
    if (mode !== "local" && mode !== "online") return;
    state.provider.mode = mode;
    persistProviderConfig();
    renderProviderForm();
  }

  function currentProviderPayload() {
    const mode = state.provider.mode;
    const cfg = providerCfg(mode);
    return {
      mode: mode,
      base_url: String(cfg.baseUrl || "").trim(),
      api_key: mode === "online" ? String(cfg.apiKey || "") : ""
    };
  }

  async function fetchModels(mode, silent) {
    const cfg = providerCfg(mode);
    const status = $(mode + "-models-status");
    if (!state.gatewayOk) {
      if (!silent) toast("Gateway is offline. Start it or fix the gateway URL.");
      return;
    }
    if (status) {
      status.textContent = "Loading models…";
      status.className = "models-status";
    }
    try {
      const response = await apiFetch("/ui/models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: duplicateJson({
          mode: mode,
          base_url: String(cfg.baseUrl || "").trim(),
          api_key: mode === "online" ? String(cfg.apiKey || "") : ""
        })
      });
      const body = await readBody(response);
      if (!response.ok || !body) throw new Error(errorText(body, response.status));
      cfg.models = Array.isArray(body.models) ? body.models : [];
      renderModelOptions(mode);
      if (status) {
        status.textContent = cfg.models.length
          ? cfg.models.length + " models found — pick one or type a model id."
          : "No models returned by the provider.";
        status.className = "models-status ok";
      }
      if (!cfg.model && cfg.models.length) {
        cfg.model = cfg.models[0];
        $(mode + "-model").value = cfg.model;
        persistProviderConfig();
        updateChrome();
      }
    } catch (error) {
      if (status) {
        status.textContent = error.message || "Could not load models.";
        status.className = "models-status";
      }
      if (!silent) toast(error.message || "Could not load models.");
    }
  }

  async function saveGateway() {
    const input = $("gateway-url");
    const normalized = normalizeGateway(input.value);
    if (!normalized) {
      updateGatewayStatus("Enter a valid http(s) gateway URL.", "error");
      return;
    }
    state.gatewayUrl = normalized;
    input.value = normalized;
    await storageSet("local", { gatewayUrl: normalized });
    updateChrome();
    const ok = await connect();
    if (ok) toast("Connected to gateway.");
  }

  async function requestHostAccess() {
    if (typeof chrome === "undefined" || !chrome.permissions || !chrome.permissions.request) {
      toast("Host permissions are not available in this browser.");
      return;
    }
    try {
      const granted = await chrome.permissions.request({ origins: [gatewayOriginPattern()] });
      if (granted) {
        updateHostAccessUi();
        await connect();
      } else {
        toast("Host access was not granted.");
      }
    } catch (error) {
      toast("Could not request host access.");
    }
  }

  /* ---------- Documents ---------- */

  function readFileBase64(file) {
    return new Promise(function (resolve, reject) {
      const reader = new FileReader();
      reader.onload = function () {
        const result = String(reader.result || "");
        const comma = result.indexOf(",");
        resolve(comma >= 0 ? result.slice(comma + 1) : result);
      };
      reader.onerror = function () { reject(new Error("Could not read file.")); };
      reader.readAsDataURL(file);
    });
  }

  function baseName(filename) {
    const name = String(filename || "document");
    const dot = name.lastIndexOf(".");
    return dot > 0 ? name.slice(0, dot) : name;
  }

  function decisionClass(decision) {
    return decision === "blocked" ? "blocked" : decision === "masked" ? "masked" : "allowed";
  }

  function decisionLabel(decision) {
    if (decision === "blocked") return "Blocked";
    if (decision === "masked") return "Masked";
    return "Allowed";
  }

  function renderCounts(counts) {
    const wrap = el("div", "counts");
    if (!counts || typeof counts !== "object") return wrap;
    Object.keys(counts).forEach(function (type) {
      wrap.appendChild(el("span", "chip chip-mask", type + " " + counts[type]));
    });
    return wrap;
  }

  function highlightInto(container, text, findings) {
    const source = String(text || "");
    const list = Array.isArray(findings) ? findings.slice() : [];
    list.sort(function (a, b) { return (a.start || 0) - (b.start || 0); });
    let cursor = 0;
    list.forEach(function (finding) {
      const start = Number(finding.start);
      const end = Number(finding.end);
      if (!Number.isFinite(start) || !Number.isFinite(end) || start < cursor || end <= start || end > source.length) return;
      if (start > cursor) container.appendChild(document.createTextNode(source.slice(cursor, start)));
      const action = finding.action === "block" ? "hl-block" : finding.action === "allow" ? "hl-allow" : "hl-mask";
      const mark = el("mark", "hl " + action, source.slice(start, end));
      container.appendChild(mark);
      cursor = end;
    });
    if (cursor < source.length) container.appendChild(document.createTextNode(source.slice(cursor)));
  }

  function renderContextChips() {
    const list = $("context-chips");
    if (!list) return;
    list.textContent = "";
    const usable = state.docs.filter(function (doc) { return doc.decision !== "blocked"; });
    if (!usable.length) {
      list.appendChild(el("span", "context-empty", state.docs.length ? "No usable documents" : "No documents in context"));
      return;
    }
    usable.forEach(function (doc) {
      const label = el("label", "context-chip");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = !!doc.active;
      checkbox.setAttribute("data-doc-id", String(doc.id));
      checkbox.addEventListener("change", function () {
        doc.active = checkbox.checked;
        const cardCheck = doc._el && doc._el.querySelector('input[data-role="use-context"]');
        if (cardCheck) cardCheck.checked = checkbox.checked;
      });
      label.appendChild(checkbox);
      const name = doc.name.length > 22 ? doc.name.slice(0, 19) + "…" : doc.name;
      label.appendChild(document.createTextNode(name));
      list.appendChild(label);
    });
  }

  function buildDocCard(doc) {
    const card = el("article", "doc-card" + (doc.decision === "blocked" ? " blocked" : ""));
    const top = el("div", "doc-top");
    top.appendChild(el("span", "doc-name", doc.name));
    top.appendChild(el("span", "badge " + decisionClass(doc.decision), decisionLabel(doc.decision)));
    card.appendChild(top);

    card.appendChild(renderCounts(doc.entity_counts));

    if (doc.blocked_types && doc.blocked_types.length) {
      const blocked = el("div", "counts");
      doc.blocked_types.forEach(function (type) {
        blocked.appendChild(el("span", "chip chip-block", type + " blocked"));
      });
      card.appendChild(blocked);
    }
    if (doc.warnings && doc.warnings.length) {
      const warnings = el("ul", "warning-list");
      doc.warnings.forEach(function (warning) { warnings.appendChild(el("li", "", warning)); });
      card.appendChild(warnings);
    }

    const actions = el("div", "doc-actions");
    if (doc.decision !== "blocked") {
      const toggle = el("label", "toggle-label");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = !!doc.active;
      checkbox.setAttribute("data-role", "use-context");
      checkbox.addEventListener("change", function () {
        doc.active = checkbox.checked;
        const chip = $("context-chips").querySelector('input[data-doc-id="' + doc.id + '"]');
        if (chip) chip.checked = checkbox.checked;
        renderContextChips();
      });
      toggle.appendChild(checkbox);
      toggle.appendChild(document.createTextNode("Use as context"));
      actions.appendChild(toggle);

      ["docx", "md"].forEach(function (format) {
        const button = el("button", "btn btn-sm", "Masked ." + format);
        button.type = "button";
        button.addEventListener("click", function () {
          downloadExport({
            title: doc.name + " (masked)",
            filename: baseName(doc.name) + "-masked",
            content: doc.masked_text || "",
            format: format
          });
        });
        actions.appendChild(button);
      });
    }
    const remove = el("button", "btn btn-sm btn-ghost", "Remove");
    remove.type = "button";
    remove.addEventListener("click", function () {
      state.docs = state.docs.filter(function (item) { return item.id !== doc.id; });
      doc._el = null;
      renderDocs();
    });
    actions.appendChild(remove);
    card.appendChild(actions);

    const details = document.createElement("details");
    details.className = "doc-details";
    details.appendChild(el("summary", "", "Inspect extracted and masked text"));
    const pair = el("div", "pair");

    const beforePane = el("div", "doc-pane");
    beforePane.appendChild(el("h4", "", "Before masking — extracted text"));
    const before = el("div", "doc-text before");
    highlightInto(before, doc.original_text || "", doc.findings || []);
    beforePane.appendChild(before);
    pair.appendChild(beforePane);

    const afterPane = el("div", "doc-pane");
    afterPane.appendChild(el("h4", "", doc.decision === "blocked" ? "Blocked — no masked copy" : "Masked text that can be forwarded"));
    const after = el("pre", "doc-text");
    after.textContent = doc.decision === "blocked"
      ? "Policy blocked this document. It is excluded from chat context."
      : (doc.masked_text || "");
    afterPane.appendChild(after);
    pair.appendChild(afterPane);
    details.appendChild(pair);
    card.appendChild(details);
    return card;
  }

  function renderDocs() {
    const box = $("doc-list");
    if (!box) return;
    box.textContent = "";
    if (!state.docs.length) {
      box.appendChild(el("div", "doc-list-empty", "Uploaded documents will appear here after masking."));
    } else {
      state.docs.forEach(function (doc) {
        if (!doc._el) doc._el = buildDocCard(doc);
        const checkbox = doc._el.querySelector('input[data-role="use-context"]');
        if (checkbox) checkbox.checked = !!doc.active;
        box.appendChild(doc._el);
      });
    }
    renderContextChips();
    updateCounts();
  }

  async function downloadExport(payload) {
    if (state.authEnabled && !state.clientKey) {
      showLock("Enter a client key before downloading documents.");
      return;
    }
    try {
      const response = await apiFetch("/ui/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: duplicateJson(payload)
      });
      if (!response.ok) {
        const body = await readBody(response);
        toast(errorText(body, response.status));
        return;
      }
      const blob = await response.blob();
      const disposition = response.headers.get("content-disposition") || "";
      const match = /filename="([^"]+)"/.exec(disposition);
      const filename = match
        ? match[1]
        : baseName(payload.filename || "tijori-document") + "." + (payload.format || "docx");
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(function () { URL.revokeObjectURL(url); }, 30000);
    } catch (error) {
      toast(error.message || "Download failed.");
    }
  }

  function handleFiles(fileList) {
    const files = Array.prototype.slice.call(fileList || []);
    if (!files.length) return;
    if (state.authEnabled && !state.clientKey) {
      showLock("Enter a client key before uploading documents.");
      return;
    }
    const queueBox = $("queue");
    queueBox.textContent = "";
    $("files").value = "";
    const total = files.length;
    const slots = files.map(function (file) {
      const item = el("div", "queue-item");
      item.appendChild(el("span", "", file.name));
      const badge = el("span", "badge neutral", "queued");
      item.appendChild(badge);
      queueBox.appendChild(item);
      return { file: file, badge: badge };
    });
    let cursor = 0;
    let finished = 0;

    async function processOne(slot) {
      slot.badge.textContent = "reading";
      slot.badge.className = "badge neutral";
      const base64 = await readFileBase64(slot.file);
      slot.badge.textContent = "masking";
      const response = await apiFetch("/ui/documents/process", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: duplicateJson({ name: slot.file.name, data_base64: base64 })
      });
      const body = await readBody(response);
      if (response.status === 401) {
        showLock("Enter a valid client key to process documents.");
        throw new Error("Client key required.");
      }
      if (!response.ok || !body) throw new Error(errorText(body, response.status));
      const doc = body;
      doc.id = state.nextId++;
      doc.active = doc.decision !== "blocked";
      state.docs.push(doc);
      renderDocs();
      slot.badge.textContent = decisionLabel(doc.decision);
      slot.badge.className = "badge " + decisionClass(doc.decision);
    }

    async function worker() {
      while (true) {
        const index = cursor++;
        if (index >= total) return;
        const slot = slots[index];
        $("upload-status").textContent = "Processing " + (finished + 1) + " of " + total + ": " + slot.file.name;
        try {
          await processOne(slot);
        } catch (error) {
          slot.badge.textContent = "failed";
          slot.badge.className = "badge error";
          const fail = el("div", "queue-item");
          fail.appendChild(el("span", "", slot.file.name + ": " + (error.message || "upload failed")));
          queueBox.appendChild(fail);
        }
        finished++;
      }
    }

    const concurrency = Math.min(2, total);
    const workers = [];
    for (let i = 0; i < concurrency; i++) workers.push(worker());
    Promise.all(workers).then(function () {
      $("upload-status").textContent = "Batch finished — " + total + " file" + (total === 1 ? "" : "s") + " processed.";
      updateCounts();
    });
  }

  /* ---------- Chat ---------- */

  function renderChatEmpty() {
    const log = $("chat-log");
    log.textContent = "";
    const hero = el("div", "chat-hero");
    const mark = el("div", "chat-hero-mark");
    mark.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l8 4v6c0 5-3.5 8.2-8 10-4.5-1.8-8-5-8-10V7l8-4z"/><circle cx="12" cy="11" r="2"/><path d="M12 13v3"/></svg>';
    hero.appendChild(mark);
    hero.appendChild(el("h2", "", "Ask through the mask"));
    hero.appendChild(el("p", "", "Messages are scanned, masked and forwarded to your chosen model. Placeholders are restored only in the reply returned to you."));
    log.appendChild(hero);
  }

  function addMessage(role, text, extraNode) {
    const log = $("chat-log");
    const hero = log.querySelector(".chat-hero");
    if (hero) hero.remove();
    const row = el("div", "msg-row " + role);
    row.appendChild(el("div", "msg-avatar", role === "user" ? "You" : role === "error" ? "!" : "TJ"));
    const content = el("div", "msg-content");
    content.appendChild(el("div", "msg-who", role === "user" ? "You" : role === "error" ? "Gateway" : "Tijori"));
    const bubble = el("div", "msg-bubble");
    if (extraNode) bubble.appendChild(extraNode);
    else bubble.textContent = text || "";
    content.appendChild(bubble);
    const meta = el("div", "msg-meta");
    content.appendChild(meta);
    row.appendChild(content);
    log.appendChild(row);
    log.scrollTop = log.scrollHeight;
    return { row: row, bubble: bubble, meta: meta, content: content };
  }

  function totalCounts(trace) {
    const total = {};
    if (!trace || !Array.isArray(trace.messages)) return total;
    trace.messages.forEach(function (message) {
      if (!message || !message.entity_counts) return;
      Object.keys(message.entity_counts).forEach(function (key) {
        total[key] = (total[key] || 0) + message.entity_counts[key];
      });
    });
    return total;
  }

  function tracesFindings(trace) {
    if (!trace) return [];
    if (Array.isArray(trace.findings)) return trace.findings;
    if (Array.isArray(trace.messages) && trace.messages.length) {
      const last = trace.messages[trace.messages.length - 1];
      if (last && Array.isArray(last.findings)) return last.findings;
    }
    return [];
  }

  function buildProofBody(proof) {
    const trace = proof.trace || {};
    const wrap = el("div", "proof-body");

    if (proof.errorData && proof.errorData.error && proof.errorData.error.message) {
      wrap.appendChild(el(
        "div",
        "proof-error",
        proof.errorData.error.message +
          (proof.errorData.entity_types && proof.errorData.entity_types.length
            ? " — " + proof.errorData.entity_types.join(", ")
            : "")
      ));
    }

    const meta = el("div", "counts");
    if (trace.decision) {
      meta.appendChild(el("span", "badge " + (trace.decision === "blocked" ? "blocked" : trace.decision === "masked" ? "masked" : "allowed"), trace.decision));
    }
    const counts = totalCounts(trace);
    Object.keys(counts).forEach(function (type) {
      meta.appendChild(el("span", "chip chip-mask", type + " " + counts[type]));
    });
    if (typeof trace.latency_ms === "number") {
      meta.appendChild(el("span", "chip chip-type", Math.round(trace.latency_ms) + " ms"));
    }
    if (meta.childNodes.length) wrap.appendChild(meta);

    if (proof.before) {
      const original = el("div", "proof-block");
      original.appendChild(el("h4", "", "Original message — highlighted"));
      const text = el("div", "proof-text proof-before");
      highlightInto(text, proof.before, tracesFindings(trace));
      original.appendChild(text);
      wrap.appendChild(original);
    }

    const outboundMessages = trace.outbound && Array.isArray(trace.outbound.messages)
      ? trace.outbound.messages
      : [];
    const sent = el("div", "proof-block");
    sent.appendChild(el("h4", "", "Masked payload sent upstream"));
    if (!outboundMessages.length) {
      sent.appendChild(el("pre", "proof-text", "Nothing was sent upstream."));
    } else {
      outboundMessages.forEach(function (message) {
        const role = el("div", "outbound-role", message.role || "");
        role.style.fontSize = "9.5px";
        role.style.fontWeight = "700";
        role.style.color = "var(--muted)";
        role.style.marginTop = "6px";
        role.style.marginBottom = "2px";
        sent.appendChild(role);
        sent.appendChild(el("pre", "proof-text", message.content || ""));
      });
    }
    wrap.appendChild(sent);

    const rawReply = trace.upstream_reply_raw || trace.raw_upstream_reply;
    if (rawReply) {
      const rawBlock = el("div", "proof-block");
      rawBlock.appendChild(el("h4", "", "Model reply — before restoring placeholders"));
      rawBlock.appendChild(el("pre", "proof-text", typeof rawReply === "string" ? rawReply : duplicateJson(rawReply)));
      wrap.appendChild(rawBlock);
    }
    if (proof.reply) {
      const restored = el("div", "proof-block");
      restored.appendChild(el("h4", "", "Restored reply returned to you"));
      restored.appendChild(el("pre", "proof-text", proof.reply));
      wrap.appendChild(restored);
    }
    return wrap;
  }

  function attachProof(node, proof) {
    if (!node || !node.meta) return;
    const details = document.createElement("details");
    details.className = "proof";
    details.appendChild(el("summary", "", "Gateway proof" + (proof.trace && proof.trace.decision ? " · " + proof.trace.decision : "")));
    details.appendChild(buildProofBody(proof));
    node.meta.appendChild(details);
  }

  function setBusy(busy, message) {
    state.busy = !!busy;
    const send = $("send");
    if (send) {
      send.disabled = !!busy;
      send.textContent = busy ? "Sending…" : "Send";
    }
    if ($("status")) $("status").textContent = message || "";
  }

  async function send() {
    if (state.busy) return;
    const input = $("chat-text");
    const text = input.value.trim();
    if (!text) return;
    if (state.authEnabled && !state.clientKey) {
      showLock("Enter a client key before sending a message.");
      return;
    }
    const mode = state.provider.mode;
    const cfg = providerCfg(mode);
    const model = String(cfg.model || "").trim();
    if (!model) {
      addMessage("error", "Choose a model in the Model tab first.");
      return;
    }
    if (!String(cfg.baseUrl || "").trim()) {
      addMessage("error", "Set a base URL for the selected provider in the Model tab.");
      return;
    }
    if (mode === "online" && !cfg.apiKey) {
      addMessage("error", "Enter an API key for the online provider, or switch to Local.");
      return;
    }

    state.messages.push({ role: "user", content: text });
    addMessage("user", text);
    input.value = "";
    input.style.height = "auto";
    setBusy(true, "Waiting for the model…");

    const activeDocs = state.docs.filter(function (doc) {
      return doc.active && doc.decision !== "blocked";
    });
    const perDoc = Math.max(500, Math.floor(state.contextChars / Math.max(1, activeDocs.length)));
    const contextDocs = activeDocs.map(function (doc) {
      const full = String(doc.original_text || "");
      return { name: doc.name, text: full.length > perDoc ? full.slice(0, perDoc) : full };
    });

    let streamNode = null;
    let streamText = "";
    let lastPaint = 0;

    try {
      const response = await apiFetch("/ui/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: duplicateJson({
          model: model,
          messages: state.messages,
          document_context: contextDocs,
          provider: currentProviderPayload(),
          stream: true
        })
      });

      if (!response.ok) {
        const rawBody = await response.text();
        let data = null;
        try { data = JSON.parse(rawBody); } catch (error) {}
        if (response.status === 401 && state.authEnabled) {
          showLock("Your client key was not accepted. Enter a valid key to continue.");
        }
        state.messages.pop();
        const proof = {
          before: text,
          trace: data && data.tijori_trace ? data.tijori_trace : {},
          errorData: data,
          reply: "",
          model: model,
          providerMode: mode
        };
        state.proofs.push(proof);
        const errorNode = addMessage("error", errorText(data, response.status));
        attachProof(errorNode, proof);
        setBusy(false, "");
        return;
      }

      let reply = "";
      let traceData = {};
      let wordCount = 0;
      const contentType = response.headers.get("content-type") || "";

      if (contentType.indexOf("text/event-stream") === -1 || !response.body) {
        const data = await readBody(response);
        if (data && data.choices && data.choices[0] && data.choices[0].message) {
          reply = data.choices[0].message.content || "";
        }
        if (typeof reply !== "string") reply = duplicateJson(reply);
        traceData = (data && data.tijori_trace) || {};
        wordCount = typeof data.word_count === "number"
          ? data.word_count
          : reply.split(/\s+/).filter(Boolean).length;
        streamText = reply;
      } else {
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let finalEvent = null;
        let streamError = null;

        const paintStream = function (force) {
          if (!streamNode) return;
          const now = performance.now();
          if (!force && now - lastPaint < 50) return;
          lastPaint = now;
          streamNode.bubble.textContent = streamText;
          const log = $("chat-log");
          if (log) log.scrollTop = log.scrollHeight;
        };

        const handleEvent = function (event) {
          if (!event || typeof event !== "object") return;
          if (event.type === "delta" && typeof event.content === "string") {
            streamText += event.content;
            if (!streamNode) {
              streamNode = addMessage("assistant", "");
              $("status").textContent = "Streaming response…";
            }
            paintStream(false);
          } else if (event.type === "done") {
            finalEvent = event;
          } else if (event.type === "error") {
            streamError = event;
          }
        };

        const processBlock = function (block) {
          block.split(/\r?\n/).forEach(function (rawLine) {
            const line = rawLine.trim();
            if (!line.startsWith("data:")) return;
            const payload = line.slice(5).trim();
            if (!payload || payload === "[DONE]") return;
            try { handleEvent(JSON.parse(payload)); } catch (error) {}
          });
        };

        let doneReading = false;
        while (!doneReading) {
          const chunk = await reader.read();
          if (chunk.done) {
            doneReading = true;
            break;
          }
          buffer += decoder.decode(chunk.value, { stream: true });
          let boundary = buffer.indexOf("\n\n");
          while (boundary !== -1) {
            processBlock(buffer.slice(0, boundary));
            buffer = buffer.slice(boundary + 2);
            boundary = buffer.indexOf("\n\n");
          }
        }
        buffer += decoder.decode();
        if (buffer.trim()) processBlock(buffer);
        paintStream(true);

        if (streamError) {
          if (streamNode) streamNode.row.remove();
          state.messages.pop();
          const proof = {
            before: text,
            trace: streamError.trace || {},
            errorData: streamError.payload || null,
            reply: streamError.reply || "",
            model: model,
            providerMode: mode
          };
          state.proofs.push(proof);
          const errorNode = addMessage("error", errorText(streamError.payload, streamError.status || 502));
          attachProof(errorNode, proof);
          setBusy(false, "");
          return;
        }
        if (!finalEvent) {
          if (streamNode) streamNode.row.remove();
          state.messages.pop();
          addMessage("error", "The stream ended before a reply arrived.");
          setBusy(false, "");
          return;
        }
        reply = typeof finalEvent.reply === "string" ? finalEvent.reply : streamText;
        traceData = finalEvent.trace || {};
        wordCount = typeof finalEvent.word_count === "number"
          ? finalEvent.word_count
          : reply.split(/\s+/).filter(Boolean).length;
      }

      state.messages.push({ role: "assistant", content: reply });
      const proof = {
        before: text,
        trace: traceData,
        reply: reply,
        wordCount: wordCount,
        model: model,
        providerMode: mode
      };
      state.proofs.push(proof);
      const longAnswer = wordCount > 500;
      if (longAnswer) {
        if (streamNode) {
          streamNode.row.remove();
          streamNode = null;
        }
        const answerIndex = state.proofs.length;
        const previewWords = reply.split(/\s+/).filter(Boolean).slice(0, 70).join(" ");
        const note = el("div", "long-note");
        note.appendChild(el(
          "div",
          "long-preview",
          "Answer is " + wordCount + " words, so it is shown as a short preview. Preview: " + previewWords + "…"
        ));
        const tools = el("div", "doc-actions");
        ["docx", "md"].forEach(function (format) {
          const button = el("button", "btn btn-sm", "Save answer ." + format);
          button.type = "button";
          button.addEventListener("click", function () {
            downloadExport({
              title: "Tijori Lite answer",
              filename: "tijori-answer-" + answerIndex,
              content: reply,
              format: format
            });
          });
          tools.appendChild(button);
        });
        note.appendChild(tools);
        const longNode = addMessage("assistant", null, note);
        attachProof(longNode, proof);
      } else {
        const node = streamNode || addMessage("assistant", reply);
        node.bubble.textContent = reply;
        attachProof(node, proof);
        const log = $("chat-log");
        if (log) log.scrollTop = log.scrollHeight;
      }
      setBusy(false, "");
    } catch (error) {
      if (streamNode) streamNode.row.remove();
      state.messages.pop();
      if (error && error.code === "unreachable") {
        setConn(false);
      }
      addMessage("error", "Cannot reach the gateway. Check that it is running and try again.");
      setBusy(false, "");
    }
  }

  /* ---------- Event bindings ---------- */

  function bindEvents() {
    document.querySelectorAll(".tab-btn").forEach(function (btn) {
      btn.addEventListener("click", function () { setView(btn.getAttribute("data-view")); });
    });
    $("manage-docs-btn").addEventListener("click", function () { setView("docs"); });
    $("open-model-btn").addEventListener("click", function () { setView("model"); });
    $("offline-settings").addEventListener("click", function () { setView("model"); });

    $("lock-submit").addEventListener("click", unlock);
    $("lock-key").addEventListener("keydown", function (event) {
      if (event.key === "Enter") unlock();
    });

    /* Provider mode and fields */
    document.querySelectorAll(".seg-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        setProviderMode(btn.getAttribute("data-mode"));
        if (state.gatewayOk) {
          const mode = state.provider.mode;
          if (!providerCfg(mode).models.length) fetchModels(mode, true);
        }
      });
    });

    $("local-url").addEventListener("change", function () {
      state.provider.local.baseUrl = this.value.trim();
      persistProviderConfig();
      updateChrome();
    });
    $("local-model").addEventListener("change", function () {
      state.provider.local.model = this.value.trim();
      persistProviderConfig();
      updateChrome();
    });
    $("online-url").addEventListener("change", function () {
      state.provider.online.baseUrl = this.value.trim();
      state.provider.online.preset = "custom";
      $("online-preset").value = "custom";
      persistProviderConfig();
      updateChrome();
    });
    $("online-model").addEventListener("change", function () {
      state.provider.online.model = this.value.trim();
      persistProviderConfig();
      updateChrome();
    });
    $("online-key").addEventListener("input", function () {
      state.provider.online.apiKey = this.value;
      persistProviderConfig();
    });
    $("online-key-toggle").addEventListener("click", function () {
      const input = $("online-key");
      if (input.type === "password") {
        input.type = "text";
        this.textContent = "Hide";
      } else {
        input.type = "password";
        this.textContent = "Show";
      }
    });
    $("online-preset").addEventListener("change", function () {
      const preset = this.value;
      state.provider.online.preset = preset;
      if (PRESETS[preset]) {
        state.provider.online.baseUrl = PRESETS[preset].baseUrl;
        state.provider.online.model = PRESETS[preset].model;
        $("online-url").value = PRESETS[preset].baseUrl;
        $("online-model").value = PRESETS[preset].model;
        state.provider.online.models = [];
        renderModelOptions("online");
      }
      persistProviderConfig();
      updateChrome();
    });
    $("local-refresh").addEventListener("click", function () {
      state.provider.local.baseUrl = $("local-url").value.trim();
      state.provider.local.model = $("local-model").value.trim();
      persistProviderConfig();
      updateChrome();
      fetchModels("local", false);
    });
    $("online-refresh").addEventListener("click", function () {
      state.provider.online.baseUrl = $("online-url").value.trim();
      state.provider.online.model = $("online-model").value.trim();
      state.provider.online.apiKey = $("online-key").value;
      persistProviderConfig();
      updateChrome();
      fetchModels("online", false);
    });

    /* Gateway */
    $("gateway-save").addEventListener("click", saveGateway);
    $("gateway-url").addEventListener("keydown", function (event) {
      if (event.key === "Enter") saveGateway();
    });
    $("grant-host").addEventListener("click", requestHostAccess);

    /* Keys */
    $("generate-key-btn").addEventListener("click", generateKey);
    $("new-key-id").addEventListener("keydown", function (event) {
      if (event.key === "Enter") generateKey();
    });
    $("reveal-copy").addEventListener("click", copyReveal);
    $("reveal-hide").addEventListener("click", function () {
      $("reveal-card").classList.add("hidden");
      $("reveal-key-value").value = "";
    });
    $("reveal-key-value").addEventListener("focus", function () { this.select(); });

    /* Documents */
    const dropzone = $("dropzone");
    const filesInput = $("files");
    const browse = function () { filesInput.click(); };
    dropzone.addEventListener("click", browse);
    dropzone.addEventListener("keydown", function (event) {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        browse();
      }
    });
    filesInput.addEventListener("change", function () { handleFiles(filesInput.files); });
    ["dragenter", "dragover"].forEach(function (name) {
      dropzone.addEventListener(name, function (event) {
        event.preventDefault();
        dropzone.classList.add("dragover");
      });
    });
    ["dragleave", "drop"].forEach(function (name) {
      dropzone.addEventListener(name, function (event) {
        event.preventDefault();
        dropzone.classList.remove("dragover");
      });
    });
    dropzone.addEventListener("drop", function (event) {
      if (event.dataTransfer && event.dataTransfer.files) handleFiles(event.dataTransfer.files);
    });

    /* Chat */
    $("send").addEventListener("click", send);
    $("clear-chat").addEventListener("click", function () {
      state.messages = [];
      state.proofs = [];
      renderChatEmpty();
      setBusy(false, "");
    });
    $("chat-text").addEventListener("keydown", function (event) {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        send();
      }
    });
    $("chat-text").addEventListener("input", function () {
      this.style.height = "auto";
      this.style.height = Math.min(this.scrollHeight, 130) + "px";
    });
  }

  async function init() {
    await loadState();
    bindEvents();
    renderChatEmpty();
    renderProviderForm();
    renderDocs();
    renderKeys();
    updateChrome();
    $("gateway-url").value = state.gatewayUrl;
    updateHostAccessUi();
    const online = await connect();
    if (!online) setView("model");
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
