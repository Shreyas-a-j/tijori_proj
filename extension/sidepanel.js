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
    xai: { baseUrl: "https://api.x.ai", model: "" },
    custom: { baseUrl: "", model: "" }
  };

  const ONLINE_PROVIDERS = [
    { preset: "openrouter", label: "OpenRouter", prefixes: ["sk-or-"], baseUrl: PRESETS.openrouter.baseUrl, model: PRESETS.openrouter.model },
    { preset: "groq", label: "Groq", prefixes: ["gsk_"], baseUrl: PRESETS.groq.baseUrl, model: PRESETS.groq.model },
    { preset: "xai", label: "xAI", prefixes: ["xai-"], baseUrl: PRESETS.xai.baseUrl, model: PRESETS.xai.model },
    { preset: "openai", label: "OpenAI", prefixes: ["sk-proj-", "sk-svcacct-", "sk-admin-", "sk-"], baseUrl: PRESETS.openai.baseUrl, model: PRESETS.openai.model }
  ];
  const UNSUPPORTED_KEY_PREFIXES = ["sk-ant-"];

  function detectOnlineProvider(apiKey) {
    const key = String(apiKey || "").trim();
    if (!key) return { ok: false, reason: "empty", message: "Paste a provider API key." };
    const lower = key.toLowerCase();
    for (let i = 0; i < UNSUPPORTED_KEY_PREFIXES.length; i += 1) {
      if (lower.indexOf(UNSUPPORTED_KEY_PREFIXES[i]) === 0) {
        return {
          ok: false,
          reason: "unsupported",
          message: "Anthropic API keys are not supported. Use an OpenAI, OpenRouter, Groq or xAI key."
        };
      }
    }
    for (let i = 0; i < ONLINE_PROVIDERS.length; i += 1) {
      const provider = ONLINE_PROVIDERS[i];
      for (let j = 0; j < provider.prefixes.length; j += 1) {
        if (key.indexOf(provider.prefixes[j]) === 0) {
          return {
            ok: true,
            preset: provider.preset,
            label: provider.label,
            baseUrl: provider.baseUrl,
            model: provider.model
          };
        }
      }
    }
    return {
      ok: false,
      reason: "unsupported",
      message: "Unsupported API key format. Use an OpenAI, OpenRouter, Groq or xAI key."
    };
  }

  function applyDetectedOnlineProvider(key) {
    const cfg = state.provider.online;
    cfg.apiKey = String(key || "").trim();
    const detected = detectOnlineProvider(cfg.apiKey);
    cfg.models = [];
    if (!detected.ok) {
      cfg.preset = "custom";
      cfg.baseUrl = "";
      cfg.model = "";
      return detected;
    }
    cfg.preset = detected.preset;
    cfg.baseUrl = detected.baseUrl;
    cfg.model = detected.model;
    return detected;
  }

  function setOnlineStatus(message, kind) {
    const status = $("online-models-status");
    if (!status) return;
    status.textContent = message || "";
    status.className = "models-status" + (kind ? " " + kind : "");
  }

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

  const DEFAULT_GATE_MESSAGE =
    "A workspace is tied to one gateway client key. Generate a new workspace to start blank, or enter a key you already saved to reopen its masked session tray and provider settings.";
  const ONLINE_KEY_PREFIX = "onlineKey::";
  const MAX_TRAY_ENTRIES = 200;

  const state = {
    view: "chat",
    gatewayUrl: DEFAULT_GATEWAY,
    gatewayOk: false,
    authEnabled: false,
    contextChars: 12000,
    clientKey: "",
    workspaceId: "",
    workspaceRecords: {},
    currentKeyId: null,
    keys: [],
    keysFile: "",
    provider: defaultProvider(),
    messages: [],
    docs: [],
    proofs: [],
    tray: [],
    trayOpen: false,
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

  function restoreWarningMessage(warning) {
    if (!warning) return "";
    if (typeof warning === "string") return warning.slice(0, 300);
    if (typeof warning.message === "string") return warning.message.slice(0, 300);
    return "";
  }

  function showRestoreWarning(warning) {
    const message = restoreWarningMessage(warning);
    if (message) toast(message);
    return message;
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
      if (String(state.provider.online.apiKey || "").trim()) {
        scheduleOnlineModelFetch(50);
      } else {
        setOnlineStatus("Paste an API key. The provider and model are detected automatically.", "");
      }
    }
    if (view === "chat") renderContextChips();
  }

  function setConn(ok) {
    state.gatewayOk = !!ok;
    updateChrome();
  }

  /* ---------- Storage and workspaces ---------- */

  function onlineKeyStorageKey(workspaceId) {
    return ONLINE_KEY_PREFIX + (workspaceId || "none");
  }

  function serializeProviderState(p) {
    return {
      mode: p.mode,
      local: { baseUrl: p.local.baseUrl, model: p.local.model },
      online: { preset: p.online.preset, baseUrl: p.online.baseUrl, model: p.online.model }
    };
  }

  function defaultWorkspaceRecord() {
    return { provider: serializeProviderState(defaultProvider()), tray: [] };
  }

  function providerFromRecord(clean, apiKey) {
    const base = defaultProvider();
    if (clean && typeof clean === "object") {
      if (clean.mode === "local" || clean.mode === "online") base.mode = clean.mode;
      if (clean.local && typeof clean.local === "object") {
        if (typeof clean.local.baseUrl === "string") base.local.baseUrl = clean.local.baseUrl;
        if (typeof clean.local.model === "string") base.local.model = clean.local.model;
      }
      if (clean.online && typeof clean.online === "object") {
        if (typeof clean.online.preset === "string" && PRESETS[clean.online.preset]) {
          base.online.preset = clean.online.preset;
        }
        if (typeof clean.online.baseUrl === "string") base.online.baseUrl = clean.online.baseUrl;
        if (typeof clean.online.model === "string") base.online.model = clean.online.model;
      }
    }
    if (typeof apiKey === "string") base.online.apiKey = apiKey;
    base.online.apiKey = String(base.online.apiKey || "").trim();
    const detected = detectOnlineProvider(base.online.apiKey);
    if (detected.ok) {
      base.online.preset = detected.preset;
      base.online.baseUrl = detected.baseUrl;
      base.online.model = detected.model;
    }
    return base;
  }

  function normalizeTrayEntry(entry, index) {
    if (!entry || typeof entry !== "object") return null;
    const counts = entry.entityCounts && typeof entry.entityCounts === "object"
      ? entry.entityCounts
      : {};
    return {
      id: typeof entry.id === "string" && entry.id ? entry.id : "tray-restored-" + index,
      ts: typeof entry.ts === "string" && entry.ts ? entry.ts : new Date().toISOString(),
      decision: typeof entry.decision === "string" ? entry.decision : "allowed",
      entityCounts: counts,
      maskedPrompt: typeof entry.maskedPrompt === "string" ? entry.maskedPrompt : "",
      maskedReply: typeof entry.maskedReply === "string" ? entry.maskedReply : "",
      selected: !!entry.selected
    };
  }

  function normalizeWorkspaceRecord(raw) {
    const base = defaultWorkspaceRecord();
    if (!raw || typeof raw !== "object") return base;
    base.provider = serializeProviderState(providerFromRecord(raw.provider, ""));
    if (Array.isArray(raw.tray)) {
      base.tray = raw.tray
        .map(normalizeTrayEntry)
        .filter(Boolean)
        .slice(-MAX_TRAY_ENTRIES);
    }
    return base;
  }

  async function loadState() {
    const local = await storageGet("local", ["gatewayUrl", "workspaces"]);
    const session = await storageGet("session", ["clientKey", "workspaceId"]);
    if (typeof local.gatewayUrl === "string") {
      const gateway = normalizeGateway(local.gatewayUrl);
      if (gateway) state.gatewayUrl = gateway;
    }
    state.workspaceRecords =
      local.workspaces && typeof local.workspaces === "object" && !Array.isArray(local.workspaces)
        ? local.workspaces
        : {};
    if (typeof session.clientKey === "string") state.clientKey = session.clientKey;
    if (typeof session.workspaceId === "string") state.workspaceId = session.workspaceId;
    // Legacy versions stored provider and online keys globally; drop those.
    await storageRemove("local", ["provider"]);
    await storageRemove("session", ["onlineKey"]);
  }

  async function persistWorkspaceRecord() {
    if (!state.workspaceId) return;
    const record = normalizeWorkspaceRecord(state.workspaceRecords[state.workspaceId]);
    record.provider = serializeProviderState(state.provider);
    record.tray = state.tray
      .map(normalizeTrayEntry)
      .filter(Boolean)
      .slice(-MAX_TRAY_ENTRIES);
    state.workspaceRecords[state.workspaceId] = record;
    await storageSet("local", { workspaces: state.workspaceRecords });
  }

  function persistProviderConfig() {
    persistWorkspaceRecord().catch(function () {});
    if (state.workspaceId) {
      storageSet("session", {
        [onlineKeyStorageKey(state.workspaceId)]: state.provider.online.apiKey || ""
      });
    }
  }

  async function setSessionWorkspace(workspaceId, key) {
    state.workspaceId = workspaceId || "";
    state.clientKey = key || "";
    if (key) {
      await storageSet("session", {
        clientKey: key,
        workspaceId: state.workspaceId || ""
      });
    } else {
      await storageRemove("session", ["clientKey", "workspaceId"]);
    }
  }

  async function openWorkspace(workspaceId) {
    state.workspaceId = workspaceId;
    state.currentKeyId = workspaceId;
    await storageSet("session", { workspaceId: workspaceId });
    const record = normalizeWorkspaceRecord(state.workspaceRecords[workspaceId]);
    state.workspaceRecords[workspaceId] = record;
    const session = await storageGet("session", [onlineKeyStorageKey(workspaceId)]);
    const storedOnlineKey = session[onlineKeyStorageKey(workspaceId)];
    state.provider = providerFromRecord(
      record.provider,
      typeof storedOnlineKey === "string" ? storedOnlineKey : ""
    );
    state.tray = Array.isArray(record.tray)
      ? record.tray.map(normalizeTrayEntry).filter(Boolean)
      : [];
    state.messages = [];
    state.docs = [];
    state.proofs = [];
    state.nextId = 1;
    state.busy = false;
    state.trayOpen = false;
    renderChatEmpty();
    renderDocs();
    renderProviderForm();
    renderTray();
    updateChrome();
    updateWorkspaceUi();
    if (state.gatewayOk && String(state.provider.online.apiKey || "").trim()) {
      scheduleOnlineModelFetch(50);
    }
    await persistWorkspaceRecord();
  }

  function clearRuntimeWorkspace() {
    state.workspaceId = "";
    state.currentKeyId = null;
    state.clientKey = "";
    state.keys = [];
    state.messages = [];
    state.docs = [];
    state.proofs = [];
    state.tray = [];
    state.nextId = 1;
    state.busy = false;
    state.trayOpen = false;
    state.provider = defaultProvider();
    if ($("chat-text")) $("chat-text").value = "";
    if ($("reveal-card")) $("reveal-card").classList.add("hidden");
    if ($("reveal-key-value")) $("reveal-key-value").value = "";
    if ($("reveal-key-id")) $("reveal-key-id").textContent = "";
    renderChatEmpty();
    renderDocs();
    renderProviderForm();
    renderTray();
    renderKeys();
    updateChrome();
    updateWorkspaceUi();
    setBusy(false, "");
  }

  function updateWorkspaceUi() {
    const name = $("workspace-name");
    const sub = $("workspace-sub");
    const badge = $("workspace-badge");
    const label = $("gw-workspace-label");
    const hasWorkspace = !!state.workspaceId;
    if (name) name.textContent = hasWorkspace ? state.workspaceId : "No workspace";
    if (sub) {
      sub.textContent = hasWorkspace
        ? "Signed in with a client key held in this browser session"
        : "Enter a key or generate a workspace.";
    }
    if (badge) {
      badge.textContent = hasWorkspace ? "active" : "locked";
      badge.className = "badge " + (hasWorkspace ? "allowed" : "neutral");
    }
    if (label) {
      label.textContent = hasWorkspace ? state.workspaceId : "";
      label.title = hasWorkspace ? state.workspaceId : "";
      label.classList.toggle("hidden", !hasWorkspace);
    }
    updateTrayControls();
  }

  /* ---------- Gateway connection and workspace gate ---------- */

  function showGate(message) {
    $("gate-message").textContent = message || DEFAULT_GATE_MESSAGE;
    $("gate-error").textContent = "";
    $("workspace-gate").classList.remove("hidden");
    document.body.classList.add("gate-open");
    closeTray();
    window.setTimeout(function () { $("gate-key").focus(); }, 30);
  }

  function hideGate() {
    $("workspace-gate").classList.add("hidden");
    document.body.classList.remove("gate-open");
    updateTrayControls();
  }

  async function activateWorkspace(workspaceId, key) {
    await setSessionWorkspace(workspaceId, key);
    await openWorkspace(workspaceId);
    hideGate();
  }

  async function signOutWorkspace(message) {
    const oldId = state.workspaceId;
    if (oldId) {
      await storageRemove("session", [onlineKeyStorageKey(oldId)]);
    }
    await storageRemove("session", ["clientKey", "workspaceId"]);
    clearRuntimeWorkspace();
    showGate(message || "");
  }

  async function generateWorkspace() {
    const button = $("gate-generate");
    const error = $("gate-error");
    if (button) button.disabled = true;
    if (error) error.textContent = "";
    try {
      const response = await apiFetch("/ui/workspaces", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}"
      });
      const body = await readBody(response);
      if (response.status === 401) {
        if (error) error.textContent = "Enter an existing client key before creating another workspace.";
        return;
      }
      if (!response.ok || !body || !body.workspace_id || !body.key) {
        if (error) error.textContent = errorText(body, response.status);
        return;
      }
      const workspaceId = body.workspace_id;
      const key = body.key;
      await activateWorkspace(workspaceId, key);
      state.keys = Array.isArray(body.keys) ? body.keys : [];
      state.authEnabled = true;
      state.currentKeyId = workspaceId;
      renderKeys();
      renderReveal(workspaceId, key);
      $("gate-key").value = "";
      $("gate-error").textContent = "";
      setView("keys");
      toast("Workspace created. Copy your key now; it will not be shown again.");
    } catch (err) {
      if (error) error.textContent = err.message || "Could not reach the gateway.";
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function enterWorkspace() {
    const input = $("gate-key");
    const error = $("gate-error");
    const button = $("gate-enter");
    const key = input.value.trim();
    if (!key) {
      error.textContent = "Enter a client key.";
      input.focus();
      return;
    }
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
      const workspaceId = body && body.current_key_id;
      if (!workspaceId) {
        error.textContent = "That key is not an active workspace on this gateway.";
        return;
      }
      await activateWorkspace(workspaceId, key);
      input.value = "";
      error.textContent = "";
      applyKeys(body);
      await refreshKeys();
      toast("Workspace restored.");
    } catch (err) {
      error.textContent = "Could not reach the gateway.";
    } finally {
      button.disabled = false;
    }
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
      if (!state.authEnabled) {
        hideGate();
        if (state.workspaceId && state.clientKey) {
          await refreshKeys();
        } else if (state.workspaceId || state.clientKey) {
          await signOutWorkspace("Your saved workspace is no longer active on this gateway. Generate a workspace or enter a key.");
        } else {
          showGate("");
        }
      } else if (!state.workspaceId || !state.clientKey) {
        showGate("");
      } else {
        hideGate();
        await refreshKeys();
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
      state.currentKeyId = null;
      renderKeys();
      if (state.authEnabled) {
        await signOutWorkspace("Your saved client key was not accepted. Enter a valid key to continue.");
      }
      return;
    }
    const body = await readBody(response);
    if (response.ok && body) {
      applyKeys(body);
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
        showGate("Enter a valid existing client key before generating another key.");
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
      if (!state.workspaceId && body.key) {
        await activateWorkspace(body.id || id, body.key);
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
        await signOutWorkspace("Your client key was not accepted. Enter a valid key to continue.");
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
        await signOutWorkspace("This workspace key was revoked. Enter another key or generate a new workspace.");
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

  /* ---------- Provider settings ---------- */

  function providerCfg(mode) {
    return state.provider[mode || state.provider.mode];
  }

  function pickFetchedModel(models) {
    const list = Array.isArray(models) ? models.filter(function (name) {
      return typeof name === "string" && name.trim();
    }) : [];
    if (!list.length) return "";
    const nonChat = /embed|audio|tts|whisper|dall-e|image|moderation|realtime|transcrib|rerank|guard|safety|search|codex/i;
    const chaty = /gpt|claude|llama|mistral|gemini|qwen|deepseek|command|sonar|mixtral|gemma|phi|o[134]/i;
    const usable = list.filter(function (name) { return !nonChat.test(name); });
    const preferred = usable.filter(function (name) { return chaty.test(name); });
    const common = [
      "gpt-4o-mini",
      "gpt-4.1-mini",
      "gpt-4o",
      "gpt-4.1",
      "openai/gpt-4o-mini",
      "claude-3-5-haiku-latest",
      "claude-3-5-sonnet-latest",
      "llama-3.3-70b-versatile",
      "llama-3.1-8b-instant",
      "gemini-2.0-flash",
      "gemini-2.5-flash",
      "deepseek-chat",
      "mistral-small-latest"
    ];
    for (let i = 0; i < common.length; i += 1) {
      const match = preferred.filter(function (name) {
        const lower = name.toLowerCase();
        return lower === common[i] || lower.endsWith("/" + common[i]);
      })[0];
      if (match) return match;
    }
    return preferred[0] || usable[0] || list[0];
  }

  function renderModelOptions(mode) {
    if (mode !== "local") return;
    const list = $(mode + "-model-list");
    if (!list) return;
    const cfg = providerCfg(mode);
    const models = cfg.models || [];
    list.textContent = "";
    models.forEach(function (name) {
      const option = document.createElement("option");
      option.value = name;
      list.appendChild(option);
    });
  }

  function renderProviderForm() {
    const p = state.provider;
    $("local-url").value = p.local.baseUrl || "";
    $("local-model").value = p.local.model || "";
    $("online-key").value = p.online.apiKey || "";
    document.querySelectorAll(".seg-btn").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-mode") === p.mode);
    });
    $("provider-local").classList.toggle("hidden", p.mode !== "local");
    $("provider-online").classList.toggle("hidden", p.mode !== "online");
    renderModelOptions("local");
    const detected = detectOnlineProvider(p.online.apiKey);
    if (!String(p.online.apiKey || "").trim()) {
      setOnlineStatus("Paste an API key. The provider and model are detected automatically.", "");
    } else if (detected.ok) {
      setOnlineStatus("Connected · " + detected.label + " · " + (p.online.model || "detecting model…"), "ok");
    } else {
      setOnlineStatus(detected.message, "error");
    }
    updateChrome();
  }

  function setProviderMode(mode) {
    if (mode !== "local" && mode !== "online") return;
    state.provider.mode = mode;
    persistProviderConfig();
    renderProviderForm();
    if (mode === "online") {
      if (String(state.provider.online.apiKey || "").trim()) {
        scheduleOnlineModelFetch(50);
      } else {
        setOnlineStatus("Paste an API key. The provider and model are detected automatically.", "");
      }
    }
  }

  let onlineModelFetchTimer = null;
  const modelFetchSerial = { local: 0, online: 0 };

  function scheduleOnlineModelFetch(delay) {
    if (onlineModelFetchTimer) clearTimeout(onlineModelFetchTimer);
    onlineModelFetchTimer = null;
    const cfg = state.provider.online;
    const key = String(cfg.apiKey || "").trim();
    if (!key) {
      setOnlineStatus("Paste an API key. The provider and model are detected automatically.", "");
      return;
    }
    const detected = detectOnlineProvider(key);
    if (!detected.ok) {
      setOnlineStatus(detected.message, "error");
      return;
    }
    cfg.preset = detected.preset;
    cfg.baseUrl = detected.baseUrl;
    if (!String(cfg.model || "").trim()) cfg.model = detected.model;
    setOnlineStatus("Detecting " + detected.label + "…", "");
    onlineModelFetchTimer = setTimeout(function () {
      onlineModelFetchTimer = null;
      fetchModels("online", false);
    }, delay);
  }

  function currentProviderPayload() {
    const mode = state.provider.mode;
    if (mode === "online") {
      const cfg = state.provider.online;
      const detected = detectOnlineProvider(cfg.apiKey);
      if (!detected.ok) {
        return { mode: "online", base_url: "", api_key: "" };
      }
      return {
        mode: "online",
        base_url: detected.baseUrl,
        api_key: String(cfg.apiKey || "").trim()
      };
    }
    const cfg = providerCfg("local");
    return {
      mode: "local",
      base_url: String(cfg.baseUrl || "").trim(),
      api_key: ""
    };
  }

  async function fetchModels(mode, silent) {
    const cfg = providerCfg(mode);
    const status = $(mode + "-models-status");
    if (!state.gatewayOk) {
      if (mode === "online") setOnlineStatus("Could not reach provider.", "error");
      if (!silent) toast("Gateway is offline. Start it or fix the gateway URL.");
      return;
    }
    let baseUrl = String(cfg.baseUrl || "").trim();
    let apiKey = "";
    if (mode === "online") {
      apiKey = String(cfg.apiKey || "").trim();
      const detected = detectOnlineProvider(apiKey);
      if (!detected.ok) {
        setOnlineStatus(detected.message, "error");
        return;
      }
      baseUrl = detected.baseUrl;
      cfg.preset = detected.preset;
      cfg.baseUrl = baseUrl;
      if (!String(cfg.model || "").trim()) cfg.model = detected.model;
    }
    if (mode === "online" && onlineModelFetchTimer) {
      clearTimeout(onlineModelFetchTimer);
      onlineModelFetchTimer = null;
    }
    const serial = (modelFetchSerial[mode] = (modelFetchSerial[mode] || 0) + 1);
    if (mode === "online") {
      setOnlineStatus("Detecting " + detectOnlineProvider(apiKey).label + "…", "");
    } else if (status) {
      status.textContent = "Loading models…";
      status.className = "models-status";
    }
    try {
      const response = await apiFetch("/ui/models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: duplicateJson({
          mode: mode,
          base_url: baseUrl,
          api_key: mode === "online" ? apiKey : ""
        })
      });
      const body = await readBody(response);
      if (serial !== modelFetchSerial[mode]) return;
      if (!response.ok || !body) {
        if (mode === "online") {
          const code = body && body.error ? body.error.code : "";
          if (response.status === 401 || response.status === 403 || code === "provider_key_rejected") {
            setOnlineStatus("API key rejected.", "error");
          } else {
            setOnlineStatus("Could not reach provider.", "error");
          }
        } else if (status) {
          status.textContent = errorText(body, response.status);
          status.className = "models-status";
        }
        return;
      }
      cfg.models = Array.isArray(body.models) ? body.models : [];
      const previousModel = String(cfg.model || "").trim();
      const currentMissing = mode === "online"
        && previousModel
        && cfg.models.length
        && cfg.models.indexOf(previousModel) === -1;
      let switched = false;
      if (cfg.models.length && (!previousModel || currentMissing)) {
        const picked = pickFetchedModel(cfg.models);
        if (picked && picked !== previousModel) {
          cfg.model = picked;
          const input = $(mode + "-model");
          if (input) input.value = picked;
          switched = true;
        }
      }
      renderModelOptions(mode);
      if (mode === "online") {
        const detected = detectOnlineProvider(apiKey);
        const selected = String(cfg.model || "").trim();
        if (selected) {
          setOnlineStatus("Connected · " + detected.label + " · " + selected, "ok");
        } else {
          setOnlineStatus("Could not reach provider.", "error");
        }
        if (switched || selected) {
          persistProviderConfig();
          updateChrome();
        }
      } else if (status) {
        status.textContent = cfg.models.length
          ? cfg.models.length + " models found — pick one or type a model id."
            + (switched ? " Selected " + cfg.model + "." : "")
          : "No models returned by the provider.";
        status.className = "models-status ok";
        if (switched) {
          persistProviderConfig();
          updateChrome();
        }
      }
    } catch (error) {
      if (serial !== modelFetchSerial[mode]) return;
      if (mode === "online") {
        setOnlineStatus("Could not reach provider.", "error");
      } else if (status) {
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
      if (finding.entity_type) mark.title = String(finding.entity_type);
      container.appendChild(mark);
      cursor = end;
    });
    if (cursor < source.length) container.appendChild(document.createTextNode(source.slice(cursor)));
  }

  function fillPlaceholders(container, text) {
    const value = String(text || "");
    const pattern = /(<TJ_[A-Z0-9_]+_\d+_[0-9a-f]{6}>|\[[A-Z0-9_]+_\d+\]|\[REDACTED[^\]]*\])/g;
    let last = 0;
    let match;
    while ((match = pattern.exec(value)) !== null) {
      if (match.index > last) {
        container.appendChild(document.createTextNode(value.slice(last, match.index)));
      }
      const placeholder = match[0];
      const mark = el("mark", "ph", placeholder);
      const tagged = /^<TJ_([A-Z0-9_]+)_\d+_[0-9a-f]{6}>$/.exec(placeholder);
      mark.title = tagged ? "Masked " + tagged[1] : "Masked placeholder";
      container.appendChild(mark);
      last = match.index + placeholder.length;
    }
    if (last < value.length) {
      container.appendChild(document.createTextNode(value.slice(last)));
    }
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
        const button = el("button", "btn btn-sm", "Pre-send masked ." + format);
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
    if (!state.workspaceId || (state.authEnabled && !state.clientKey)) {
      showGate("Enter a workspace key before downloading documents.");
      return;
    }
    try {
      const response = await apiFetch("/ui/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: duplicateJson(payload)
      });
      if (response.status === 401) {
        showGate("Your client key was not accepted. Enter a valid key to continue.");
        return;
      }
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

  /* ---------- Masked-only session tray ---------- */

  function formatTimestamp(iso) {
    try {
      const date = new Date(iso);
      if (isNaN(date.getTime())) return String(iso || "");
      return date.toLocaleString();
    } catch (error) {
      return String(iso || "");
    }
  }

  function stringifyContent(content) {
    if (typeof content === "string") return content;
    if (content === null || content === undefined) return "";
    try { return JSON.stringify(content); } catch (error) { return String(content); }
  }

  function traceOutboundMessages(trace) {
    if (!trace || typeof trace !== "object") return [];
    const payload = trace.outbound || trace.masked_payload || null;
    if (payload && Array.isArray(payload.messages)) return payload.messages;
    if (Array.isArray(trace.outbound_messages)) return trace.outbound_messages;
    return [];
  }

  function maskedPromptFromTrace(trace) {
    if (!trace || typeof trace !== "object") return "";
    const outbound = traceOutboundMessages(trace);
    for (let i = outbound.length - 1; i >= 0; i--) {
      const message = outbound[i];
      if (message && message.role === "user") return stringifyContent(message.content);
    }
    if (outbound.length) return stringifyContent(outbound[outbound.length - 1].content);
    return stringifyContent(trace.masked_text || "");
  }

  function maskedReplyFromTrace(trace) {
    if (!trace || typeof trace !== "object") return "";
    const raw = trace.upstream_reply_raw || trace.raw_upstream_reply;
    return stringifyContent(raw);
  }

  function addTrayEntry(trace, fallbackDecision) {
    if (!state.workspaceId) return null;
    const decision = (trace && trace.decision) || fallbackDecision || "allowed";
    if (decision === "blocked" || decision === "rejected" || decision === "error" || decision === "upstream_error") {
      return null;
    }
    const counts = totalCounts(trace);
    const entry = {
      id: "tray-" + Date.now() + "-" + state.nextId++,
      ts: new Date().toISOString(),
      decision: decision,
      entityCounts: counts,
      maskedPrompt: maskedPromptFromTrace(trace),
      maskedReply: maskedReplyFromTrace(trace),
      selected: false
    };
    if (!entry.maskedPrompt && !entry.maskedReply) return null;
    state.tray.push(entry);
    if (state.tray.length > MAX_TRAY_ENTRIES) {
      state.tray = state.tray.slice(-MAX_TRAY_ENTRIES);
    }
    renderTray();
    persistWorkspaceRecord().catch(function () {});
    return entry;
  }

  function updateTrayControls() {
    const count = state.tray.length;
    const selectedCount = state.tray.filter(function (entry) { return entry.selected; }).length;
    if ($("tray-count")) $("tray-count").textContent = String(count);
    if ($("tray-handle-count")) $("tray-handle-count").textContent = String(count);
    const exportBtn = $("tray-export");
    if (exportBtn) {
      exportBtn.disabled = selectedCount === 0;
      exportBtn.textContent = selectedCount
        ? "Export selected (.docx) · " + selectedCount
        : "Export selected (.docx)";
    }
    const handle = $("tray-handle");
    if (handle) {
      handle.classList.toggle("hidden", !state.workspaceId);
      handle.setAttribute("aria-expanded", state.trayOpen ? "true" : "false");
    }
    const tray = $("tray");
    if (tray) {
      const open = !!state.trayOpen && !!state.workspaceId;
      tray.classList.toggle("open", open);
      tray.setAttribute("aria-hidden", open ? "false" : "true");
    }
    const scrim = $("tray-scrim");
    if (scrim) scrim.classList.toggle("hidden", !(state.trayOpen && state.workspaceId));
  }

  function renderTray() {
    const list = $("tray-list");
    if (!list) {
      updateTrayControls();
      return;
    }
    list.textContent = "";
    if (!state.tray.length) {
      list.appendChild(el(
        "p",
        "tray-empty",
        state.workspaceId
          ? "No masked exchanges yet. Send a chat message and its masked prompt and masked upstream reply will appear here."
          : "Open a workspace to keep its masked session tray."
      ));
    } else {
      state.tray.forEach(function (entry) {
        const item = el("div", "tray-item");
        const head = el("div", "tray-item-head");
        const checkLabel = el("label", "tray-check");
        const check = document.createElement("input");
        check.type = "checkbox";
        check.checked = !!entry.selected;
        check.setAttribute("aria-label", "Select masked exchange from " + formatTimestamp(entry.ts));
        check.addEventListener("change", function () {
          entry.selected = check.checked;
          updateTrayControls();
          persistWorkspaceRecord().catch(function () {});
        });
        checkLabel.appendChild(check);
        head.appendChild(checkLabel);
        const meta = el("div", "tray-meta");
        meta.appendChild(el("span", "tray-time", formatTimestamp(entry.ts)));
        meta.appendChild(el("span", "badge " + decisionClass(entry.decision), decisionLabel(entry.decision)));
        const remove = el("button", "mini-btn", "Remove");
        remove.type = "button";
        remove.addEventListener("click", function () {
          state.tray = state.tray.filter(function (itemEntry) { return itemEntry.id !== entry.id; });
          renderTray();
          persistWorkspaceRecord().catch(function () {});
        });
        meta.appendChild(remove);
        head.appendChild(meta);
        item.appendChild(head);

        const countsBox = renderCounts(entry.entityCounts);
        if (countsBox.childNodes.length) item.appendChild(countsBox);

        const details = document.createElement("details");
        details.className = "tray-details";
        details.appendChild(el("summary", "", "Masked prompt & reply"));
        details.appendChild(el("div", "tray-label", "Masked prompt sent upstream"));
        details.appendChild(el("pre", "tray-pre", entry.maskedPrompt || "(empty)"));
        details.appendChild(el("div", "tray-label", "Masked upstream reply"));
        details.appendChild(el("pre", "tray-pre", entry.maskedReply || "(empty)"));
        item.appendChild(details);
        list.appendChild(item);
      });
    }
    updateTrayControls();
  }

  function closeTray() {
    state.trayOpen = false;
    updateTrayControls();
  }

  function toggleTray() {
    if (!state.workspaceId) return;
    state.trayOpen = !state.trayOpen;
    updateTrayControls();
    if (state.trayOpen) {
      const list = $("tray-list");
      if (list) list.scrollTop = 0;
    }
  }

  function setAllTray(selected) {
    state.tray.forEach(function (entry) { entry.selected = !!selected; });
    renderTray();
    persistWorkspaceRecord().catch(function () {});
  }

  function exportSelectedTray() {
    if (!state.workspaceId) {
      showGate("Enter a workspace before exporting the session tray.");
      return;
    }
    const selected = state.tray
      .filter(function (entry) { return entry.selected; })
      .slice()
      .sort(function (a, b) { return String(a.ts || "").localeCompare(String(b.ts || "")); });
    if (!selected.length) {
      toast("Select at least one masked exchange to export.");
      return;
    }
    const lines = [
      "Tijori Lite — masked exchange export",
      "Workspace: " + state.workspaceId,
      "Exported: " + new Date().toISOString(),
      "Entries: " + selected.length,
      "Only masked prompts and masked upstream replies are included.",
      ""
    ];
    selected.forEach(function (entry, index) {
      const counts = entry.entityCounts && typeof entry.entityCounts === "object" ? entry.entityCounts : {};
      const typeKeys = Object.keys(counts);
      const countText = typeKeys.length
        ? typeKeys.map(function (type) { return type + " × " + counts[type]; }).join(", ")
        : "none";
      lines.push("Exchange " + (index + 1) + " of " + selected.length);
      lines.push("Timestamp: " + String(entry.ts || ""));
      lines.push("Decision: " + String(entry.decision || ""));
      lines.push("Entity types/counts: " + countText);
      lines.push("Masked prompt sent upstream:");
      lines.push(String(entry.maskedPrompt || ""));
      lines.push("Masked upstream reply:");
      lines.push(String(entry.maskedReply || ""));
      lines.push("");
    });
    return downloadExport({
      title: "Tijori Lite masked exchanges",
      content: lines.join("\n"),
      filename: "tijori-masked-exchanges-" + state.workspaceId + "-" + String(Date.now()),
      format: "docx"
    });
  }

  function handleFiles(fileList) {
    const files = Array.prototype.slice.call(fileList || []);
    if (!files.length) return;
    if (!state.workspaceId || (state.authEnabled && !state.clientKey)) {
      showGate("Enter a workspace key before uploading documents.");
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
        showGate("Enter a valid client key to process documents.");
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

    const restoreWarning = restoreWarningMessage(proof.restoreWarning)
      || (trace.restore_warning && trace.restore_warning.message)
      || "";
    if (restoreWarning) {
      wrap.appendChild(el("div", "proof-warning", restoreWarning));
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
        const maskedPre = el("pre", "proof-text");
        fillPlaceholders(maskedPre, message.content || "");
        sent.appendChild(maskedPre);
      });
    }
    wrap.appendChild(sent);

    const rawReply = trace.upstream_reply_raw || trace.raw_upstream_reply;
    if (rawReply) {
      const rawBlock = el("div", "proof-block");
      rawBlock.appendChild(el("h4", "", "Model reply — before restoring placeholders"));
      const rawPre = el("pre", "proof-text");
      fillPlaceholders(rawPre, typeof rawReply === "string" ? rawReply : duplicateJson(rawReply));
      rawBlock.appendChild(rawPre);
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
    if (!state.workspaceId || (state.authEnabled && !state.clientKey)) {
      showGate("Enter a workspace key before sending a message.");
      return;
    }
    const mode = state.provider.mode;
    const cfg = providerCfg(mode);
    if (mode === "online") {
      const key = String(cfg.apiKey || "").trim();
      const detected = detectOnlineProvider(key);
      if (!key) {
        addMessage("error", "Paste an online provider API key, or switch to Local.");
        return;
      }
      if (!detected.ok) {
        addMessage("error", detected.message);
        return;
      }
      cfg.apiKey = key;
      cfg.preset = detected.preset;
      cfg.baseUrl = detected.baseUrl;
      if (!String(cfg.model || "").trim()) {
        const picked = pickFetchedModel(cfg.models || []) || detected.model;
        if (picked) cfg.model = picked;
      }
    }
    const model = String(cfg.model || "").trim();
    if (!model) {
      addMessage("error", mode === "online"
        ? "Could not reach provider yet. Wait for the connection status and try again."
        : "Choose a local model in the Model tab first.");
      return;
    }
    if (!String(cfg.baseUrl || "").trim()) {
      addMessage("error", mode === "online"
        ? "Could not reach provider. Check the connection status."
        : "Set a local base URL in the Model tab.");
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
          showGate("Your client key was not accepted. Enter a valid key to continue.");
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
      let restoreWarning = null;
      const contentType = response.headers.get("content-type") || "";

      if (contentType.indexOf("text/event-stream") === -1 || !response.body) {
        const data = await readBody(response);
        if (data && data.choices && data.choices[0] && data.choices[0].message) {
          reply = data.choices[0].message.content || "";
        }
        if (typeof reply !== "string") reply = duplicateJson(reply);
        traceData = (data && data.tijori_trace) || {};
        restoreWarning = (data && data.restore_warning) || (traceData && traceData.restore_warning) || null;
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
        restoreWarning = finalEvent.restore_warning || (traceData && traceData.restore_warning) || null;
        wordCount = typeof finalEvent.word_count === "number"
          ? finalEvent.word_count
          : reply.split(/\s+/).filter(Boolean).length;
      }

      state.messages.push({ role: "assistant", content: reply });
      const proof = {
        before: text,
        trace: traceData,
        reply: reply,
        restoreWarning: restoreWarning,
        wordCount: wordCount,
        model: model,
        providerMode: mode
      };
      state.proofs.push(proof);
      addTrayEntry(traceData, traceData.decision);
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
      if (restoreWarning) showRestoreWarning(restoreWarning);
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

    /* Workspace gate */
    $("gate-enter-form").addEventListener("submit", function (event) {
      event.preventDefault();
      enterWorkspace();
    });
    $("gate-generate").addEventListener("click", generateWorkspace);
    $("gate-key-toggle").addEventListener("click", function () {
      const input = $("gate-key");
      if (input.type === "password") {
        input.type = "text";
        this.textContent = "Hide";
      } else {
        input.type = "password";
        this.textContent = "Show";
      }
    });
    $("gate-settings").addEventListener("click", function () {
      hideGate();
      setView("model");
    });
    $("workspace-new-btn").addEventListener("click", function () {
      if (!state.gatewayOk) {
        toast("Gateway is offline. Check the gateway URL first.");
        return;
      }
      showGate("");
      generateWorkspace();
    });
    $("workspace-signout-btn").addEventListener("click", function () {
      signOutWorkspace("");
    });

    /* Masked session tray */
    $("tray-handle").addEventListener("click", toggleTray);
    $("tray-close").addEventListener("click", closeTray);
    $("tray-scrim").addEventListener("click", closeTray);
    $("tray-select-all").addEventListener("click", function () { setAllTray(true); });
    $("tray-select-none").addEventListener("click", function () { setAllTray(false); });
    $("tray-export").addEventListener("click", exportSelectedTray);
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && state.trayOpen) closeTray();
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
    function handleOnlineKeyChange(value) {
      const detected = applyDetectedOnlineProvider(value);
      const key = state.provider.online.apiKey || "";
      if (!key) {
        setOnlineStatus("Paste an API key. The provider and model are detected automatically.", "");
        persistProviderConfig();
        updateChrome();
        return false;
      }
      if (!detected.ok) {
        setOnlineStatus(detected.message, "error");
        persistProviderConfig();
        updateChrome();
        return false;
      }
      state.provider.mode = "online";
      persistProviderConfig();
      updateChrome();
      return true;
    }
    $("online-key").addEventListener("input", function () {
      if (handleOnlineKeyChange(this.value)) scheduleOnlineModelFetch(350);
    });
    $("online-key").addEventListener("change", function () {
      this.value = this.value.trim();
      if (handleOnlineKeyChange(this.value)) scheduleOnlineModelFetch(50);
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
    $("local-refresh").addEventListener("click", function () {
      state.provider.local.baseUrl = $("local-url").value.trim();
      state.provider.local.model = $("local-model").value.trim();
      persistProviderConfig();
      updateChrome();
      fetchModels("local", false);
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
    if (state.workspaceId && state.clientKey) {
      await openWorkspace(state.workspaceId);
      hideGate();
    } else {
      clearRuntimeWorkspace();
    }
    renderKeys();
    updateChrome();
    $("gateway-url").value = state.gatewayUrl;
    updateHostAccessUi();
    const online = await connect();
    if (!online) {
      hideGate();
      setView("model");
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
