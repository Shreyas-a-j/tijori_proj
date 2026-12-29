# Tijori Lite browser extension

The extension is a Chromium Manifest V3 **side-panel client** for your local
Tijori Lite gateway, with an optional ChatGPT composer bridge. It uses the
same `/ui/*` endpoints as the web app: authentication, detection, policy,
masking, restoration, document processing and audit all stay on the gateway;
the extension renders the results and the ChatGPT content script only talks to
the extension's background worker.

It targets Chromium browsers with the Side Panel API (Chrome 116+, Edge,
Brave). Clicking the toolbar icon opens the panel.

## Build the publishable zip

From the repository root:

```bash
python scripts/build_extension.py
```

This validates `extension/manifest.json` and writes:

```text
dist/tijori-lite-extension-0.3.0.zip
```

The zip has `manifest.json` at its root, as required by the Chrome Web Store
and Microsoft Edge Add-ons. Re-run the script after editing anything under
`extension/`. To use another path:

```bash
python scripts/build_extension.py --out dist/my-build.zip
```

## Try it locally (unpacked)

1. Start the gateway with `./run.sh` or
   `python -m tijori_lite.launcher --no-browser` (default
   `http://127.0.0.1:8080`).
2. Open `chrome://extensions` (or `edge://extensions`), enable **Developer
   mode**, click **Load unpacked**, and select the `extension/` folder.
3. Click the Tijori Lite toolbar icon to open the side panel.
4. On the workspace gate, choose **Generate new workspace** to create a
   workspace key through `POST /ui/workspaces`, or paste an existing client key
   and choose **Enter workspace** to reopen that workspace's masked session tray
   and provider settings held in this browser. On localhost a workspace can be
   generated without an existing key; on a network bind, enter an existing key
   first. The new raw key is shown once in the Keys tab for copying.
5. Use **Model** to change the gateway URL or provider, **Keys** to create or
   revoke keys, **Documents** to upload and mask files, and **Chat** to send
   masked messages through `/ui/chat`. Replies stream in and each one carries a
   collapsible **Gateway proof** showing the masked payload, raw upstream reply
   and restored reply.
6. Open the left-edge **Session tray** handle to see masked-only exchanges from
   the current workspace. Tick entries (or use **Select all** / **Select
   none**), then press **Export selected (.docx)** to download a `.docx` through
   `/ui/export`. Nothing is exported automatically; raw prompts and restored
   replies are never kept in the tray. Entries can be removed individually.

### ChatGPT composer bridge

The extension includes a content script that runs only on
`https://chatgpt.com/*` and `https://chat.openai.com/*`. Keep a workspace signed
in from the side panel (the panel does not need to stay open for the browser
session).

- When you press Enter or use the composer's send control, the content script
  stops that send and asks the background worker to mask the current prompt
  through `POST /ui/mask` using the signed-in workspace key.
- If there is no workspace, the gateway is unreachable, the key is rejected or
  policy blocks the prompt, the panel reports the error and the prompt is not
  handed to ChatGPT. On a policy block, only entity types are shown.
- If masking succeeds, the content script places the masked prompt in the
  composer and hands it to the page. If it cannot place the masked prompt in the
  composer or the page does not accept it, it shows an error and does not leave
  the raw prompt submitted.
- When an assistant reply contains Tijori placeholders, it asks the background
  worker to restore them through `POST /ui/restore` for the same workspace and
  shows the restored reply in a local panel. Placeholders are restored only
  while the gateway's in-memory mask session is alive (10 minutes by default).
  If restoration is unavailable or the workspace changed, the panel shows the
  masked reply and says restoration failed. Raw restored text stays in that
  local panel and is not written to browser storage.

The bridge only handles the current composer prompt on those two origins. It
does not mask earlier conversation turns, other sites, other tabs or requests
made outside the composer, and a ChatGPT DOM redesign can break interception or
restoration. Read `LIMITATIONS.md` before relying on it.

The default gateway `http://127.0.0.1:8080` (and `http://localhost:*`) is in
`host_permissions`, so it works without an extra prompt. If you point the
extension at another host, use the **Allow access to this host** button in the
Model tab to request an optional host permission for that origin.

## Stored data and permissions

- `storage`: non-secret gateway URL plus per-workspace provider settings and
  the masked session tray go to `chrome.storage.local`, keyed by workspace id.
  The packed tray holds only timestamps, decisions, entity types/counts, masked
  prompts sent upstream and masked upstream replies. The client key, workspace
  id and per-workspace online provider API key go to `chrome.storage.session`
  (cleared when the browser session ends). Online API keys are never stored in
  the local workspace record.
- `sidePanel`: opens the client in the browser side panel.
- `clipboardWrite`: copies a newly generated client key from the reveal box.
- `host_permissions`: `http://localhost/*`, `http://127.0.0.1/*`, used by the
  side panel and background worker to reach the gateway.
- `optional_host_permissions`: `http://*/*`, `https://*/*`, requested only
  when you add a custom gateway URL.
- `content_scripts`: `chatgpt-bridge.js` is injected at `document_idle` into
  top-level pages on `https://chatgpt.com/*` and `https://chat.openai.com/*`.
  It has no access to other origins. The background worker accepts bridge
  messages only from the extension's own pages or those top-frame origins.

Apart from the ChatGPT bridge content script, there are no content scripts, no
analytics, no remote code and no background network requests. The extension
talks only to the gateway URL you configure, and the gateway sends masked
requests to the provider you choose. The extension itself does not collect or
transmit data to the author.

## Publishing

1. Run `python scripts/build_extension.py`.
2. Chrome Web Store: open the
   [Developer Dashboard](https://chrome.google.com/webstore/devconsole), pay
   the one-time developer registration fee if needed, create a new item and
   upload `dist/tijori-lite-extension-0.3.0.zip`.
3. Edge Add-ons: open
   [Partner Center](https://partner.microsoft.com/dashboard/microsoftedge/overview)
   and upload the same zip.
4. Store listing assets: use `tijori_lite/static/icons/icon-128.png` as the
   store icon and capture screenshots of the side panel in Chrome. Suggested
   summary: “Side panel for your local Tijori Lite gateway: workspaces, masked
   chat, documents, keys and a ChatGPT composer bridge.”
5. In the privacy practices form, state that the extension does not collect
   user data. It stores the gateway URL, per-workspace provider settings and
   masked session tray locally, keeps client/provider keys in session storage,
   and only contacts the gateway URL configured by the user
   (`localhost`/`127.0.0.1` by default). The ChatGPT content script exchanges
   only the prompt to mask and masked reply text with the extension's
   background worker, which contacts that gateway.
6. Justify the permissions: `storage` for local/session settings, `sidePanel`
   for the side-panel UI, `clipboardWrite` for copying a generated key, host
   permissions for talking to the user's local gateway, and the ChatGPT site
   access for the composer mask/restore bridge. Any additional host permission
   is optional and requested only for custom gateway origins.

Firefox does not support Chromium's `side_panel` manifest key. Publishing a
Firefox add-on would need a separate `sidebar_action` manifest variant.
