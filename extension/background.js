/* Background bridge for the Tijori Lite side panel and ChatGPT content script. */
const DEFAULT_GATEWAY = "http://127.0.0.1:8080";
const BRIDGE_ORIGINS = ["https://chatgpt.com", "https://chat.openai.com"];
const MASK_ROLES = new Set(["system", "user", "assistant"]);
const MAX_BRIDGE_MESSAGES = 50;
const MAX_BRIDGE_TEXT = 100000;

async function configureSidePanel() {
  try {
    if (chrome.sidePanel && chrome.sidePanel.setPanelBehavior) {
      await chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
    }
  } catch (error) {
    // Older Chromium builds may not expose setPanelBehavior; the side panel
    // can still be opened from the side panel menu.
  }
}

configureSidePanel();
chrome.runtime.onInstalled.addListener(configureSidePanel);
chrome.runtime.onStartup.addListener(configureSidePanel);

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

function senderAllowed(sender) {
  if (!sender || sender.id !== chrome.runtime.id) return false;
  const url = typeof sender.url === "string" ? sender.url : "";
  if (!url) return false;
  try {
    const extensionOrigin = chrome.runtime.getURL("");
    if (url.startsWith(extensionOrigin)) return true;
    if (!BRIDGE_ORIGINS.includes(new URL(url).origin)) return false;
    return sender.frameId === 0;
  } catch (error) {
    return false;
  }
}

async function readBridgeContext() {
  let local = {};
  let session = {};
  try {
    local = await chrome.storage.local.get(["gatewayUrl"]);
  } catch (error) {
    local = {};
  }
  try {
    session = await chrome.storage.session.get(["clientKey", "workspaceId"]);
  } catch (error) {
    session = {};
  }
  const gatewayUrl = normalizeGateway(local.gatewayUrl) || DEFAULT_GATEWAY;
  const clientKey = typeof session.clientKey === "string" ? session.clientKey : "";
  const workspaceId = typeof session.workspaceId === "string" ? session.workspaceId : "";
  return { gatewayUrl, clientKey, workspaceId };
}

function normalizeMessages(value) {
  if (!Array.isArray(value) || value.length === 0 || value.length > MAX_BRIDGE_MESSAGES) return null;
  const messages = [];
  for (const item of value) {
    if (!item || typeof item !== "object") return null;
    const role = item.role;
    const content = item.content;
    if (typeof role !== "string" || !MASK_ROLES.has(role)) return null;
    if (typeof content !== "string" || !content.trim() || content.length > MAX_BRIDGE_TEXT) {
      return null;
    }
    messages.push({ role, content });
  }
  return messages;
}

async function gatewayPost(ctx, path, payload) {
  const controller = new AbortController();
  const timer = setTimeout(function () { controller.abort(); }, 15000);
  try {
    const headers = { "Content-Type": "application/json" };
    if (ctx.clientKey) headers.Authorization = "Bearer " + ctx.clientKey;
    const response = await fetch(ctx.gatewayUrl + path, {
      method: "POST",
      headers: headers,
      body: JSON.stringify(payload),
      signal: controller.signal
    });
    let body = null;
    try {
      body = await response.json();
    } catch (error) {
      body = null;
    }
    return { status: response.status, body: body };
  } catch (error) {
    return { status: 0, body: null };
  } finally {
    clearTimeout(timer);
  }
}

function safeEntityTypes(body) {
  if (!body || !Array.isArray(body.entity_types)) return [];
  return body.entity_types
    .filter(function (item) {
      return typeof item === "string" && item.length <= 64;
    })
    .slice(0, 20);
}

function safeEntityCounts(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const counts = {};
  Object.keys(value).forEach(function (key) {
    if (typeof key === "string" && key.length <= 64 && typeof value[key] === "number") {
      counts[key] = value[key];
    }
  });
  return counts;
}

function safeRestoreWarning(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const counts = safeEntityCounts(value.entity_types);
  const total = typeof value.unrestored_count === "number" && value.unrestored_count > 0
    ? Math.floor(value.unrestored_count)
    : 0;
  const message = typeof value.message === "string" ? value.message.slice(0, 300) : "";
  if (!total && !message) return null;
  return {
    unrestored_count: total,
    entity_types: counts,
    message: message || "Some masked placeholders could not be restored."
  };
}

async function handleMask(message, sender) {
  if (!senderAllowed(sender)) return { ok: false, code: "forbidden" };
  const messages = normalizeMessages(message.messages);
  if (!messages) return { ok: false, code: "invalid_request" };
  const ctx = await readBridgeContext();
  if (!ctx.clientKey || !ctx.workspaceId) {
    return {
      ok: false,
      code: "no_workspace",
      message: "Open the Tijori Lite side panel and create or enter a workspace first."
    };
  }
  const result = await gatewayPost(ctx, "/ui/mask", { messages: messages });
  if (result.status === 422) {
    return { ok: false, code: "blocked", entity_types: safeEntityTypes(result.body) };
  }
  if (result.status === 413) {
    return {
      ok: false,
      code: "too_large",
      message: "The prompt is too large to mask. The prompt was not sent."
    };
  }
  if (result.status === 400) {
    return {
      ok: false,
      code: "invalid_request",
      message: "The prompt could not be validated. The prompt was not sent."
    };
  }
  if (result.status === 401 || result.status === 403) {
    return {
      ok: false,
      code: "auth",
      message: "The workspace client key was not accepted. Re-enter a key in the side panel."
    };
  }
  const body = result.body;
  if (
    result.status !== 200 ||
    !body ||
    typeof body !== "object" ||
    typeof body.session_id !== "string" ||
    !body.session_id ||
    !Array.isArray(body.messages) ||
    body.messages.length !== messages.length
  ) {
    return {
      ok: false,
      code: "gateway_error",
      message: "Masking failed. The prompt was not sent."
    };
  }
  const masked = [];
  for (const item of body.messages) {
    if (
      !item ||
      typeof item !== "object" ||
      typeof item.role !== "string" ||
      !MASK_ROLES.has(item.role) ||
      typeof item.content !== "string"
    ) {
      return {
        ok: false,
        code: "gateway_error",
        message: "Masking failed. The prompt was not sent."
      };
    }
    masked.push({ role: item.role, content: item.content });
  }
  return {
    ok: true,
    session_id: body.session_id,
    messages: masked,
    decision: typeof body.decision === "string" ? body.decision : "allowed",
    entity_counts: safeEntityCounts(body.entity_counts),
    expires_in_seconds: typeof body.expires_in_seconds === "number"
      ? body.expires_in_seconds
      : 600
  };
}

async function handleRestore(message, sender) {
  if (!senderAllowed(sender)) return { ok: false, code: "forbidden" };
  const sessionId = message.session_id;
  const text = message.text;
  if (
    typeof sessionId !== "string" ||
    !sessionId ||
    sessionId.length > 256 ||
    typeof text !== "string" ||
    text.length > MAX_BRIDGE_TEXT
  ) {
    return { ok: false, code: "invalid_request" };
  }
  const ctx = await readBridgeContext();
  if (!ctx.clientKey || !ctx.workspaceId) {
    return {
      ok: false,
      code: "no_workspace",
      message: "Open the Tijori Lite side panel and enter the workspace that masked this reply."
    };
  }
  const result = await gatewayPost(ctx, "/ui/restore", {
    session_id: sessionId,
    text: text
  });
  if (result.status === 404 || result.status === 410) {
    return {
      ok: false,
      code: "session_unavailable",
      message: "Placeholder restoration is unavailable for this mask session."
    };
  }
  if (result.status === 413) {
    return {
      ok: false,
      code: "too_large",
      message: "The reply is too large to restore."
    };
  }
  if (result.status === 401 || result.status === 403) {
    return {
      ok: false,
      code: "auth",
      message: "The workspace client key was not accepted. Re-enter a key in the side panel."
    };
  }
  const body = result.body;
  if (
    result.status !== 200 ||
    !body ||
    typeof body !== "object" ||
    typeof body.text !== "string"
  ) {
    return {
      ok: false,
      code: "gateway_error",
      message: "Placeholder restoration failed."
    };
  }
  return {
    ok: true,
    session_id: sessionId,
    text: body.text,
    restore_warning: safeRestoreWarning(body.restore_warning)
  };
}

async function handleStatus(_message, sender) {
  if (!senderAllowed(sender)) return { ok: false, code: "forbidden" };
  const ctx = await readBridgeContext();
  return {
    ok: true,
    has_workspace: !!(ctx.clientKey && ctx.workspaceId),
    gateway_url: ctx.gatewayUrl
  };
}

const BRIDGE_HANDLERS = {
  "tijori.mask": handleMask,
  "tijori.restore": handleRestore,
  "tijori.status": handleStatus
};

chrome.runtime.onMessage.addListener(function (message, sender, sendResponse) {
  const type = message && typeof message === "object" ? message.type : null;
  const handler = BRIDGE_HANDLERS[type];
  if (!handler) return false;
  Promise.resolve(handler(message, sender)).then(
    function (result) {
      sendResponse(result);
    },
    function () {
      sendResponse({ ok: false, code: "bridge_error" });
    }
  );
  return true;
});
