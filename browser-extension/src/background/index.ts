import { rebuildContextMenus, handleContextMenuClick } from "./contextMenus";
import { handleBrowserDownloadCreated, resolvePendingPrompt } from "./interception";
import { nativeClient } from "../communication/nativeClient";
import { loadSettings, saveSettings } from "../shared/storage";

const apiRoot: typeof chrome =
  typeof (globalThis as unknown as { browser?: typeof chrome }).browser !== "undefined"
    ? ((globalThis as unknown as { browser: typeof chrome }).browser)
    : chrome;

apiRoot.runtime.onInstalled.addListener(() => {
  void rebuildContextMenus();
});

apiRoot.runtime.onStartup?.addListener(() => {
  void rebuildContextMenus();
});

apiRoot.contextMenus.onClicked.addListener((info, tab) => {
  void handleContextMenuClick(info, tab);
});

apiRoot.downloads.onCreated.addListener((item) => {
  if (!item.url) return;
  void handleBrowserDownloadCreated({
    id: item.id,
    url: item.url,
    filename: item.filename,
    mime: item.mime,
    fileSize: item.fileSize,
    referrer: item.referrer,
  });
});

apiRoot.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || typeof message !== "object") return false;
  const msg = message as { type?: string; promptId?: string; choice?: "desktop" | "browser" | "dismiss" };

  if (msg.type === "rebuild_menus") {
    void rebuildContextMenus().then(() => sendResponse({ ok: true }));
    return true;
  }
  if (msg.type === "resolve_prompt" && msg.promptId && msg.choice) {
    void resolvePendingPrompt(msg.promptId, msg.choice).then((ok) => sendResponse({ ok }));
    return true;
  }
  if (msg.type === "get_connection_status") {
    void nativeClient.checkConnection().then((status) => sendResponse(status));
    return true;
  }
  if (msg.type === "save_settings_and_refresh") {
    const partial = (message as { settings?: Record<string, unknown> }).settings ?? {};
    void saveSettings(partial)
      .then(() => rebuildContextMenus())
      .then(() => loadSettings())
      .then((s) => sendResponse({ ok: true, settings: s }));
    return true;
  }
  return false;
});
