import { rebuildContextMenus, handleContextMenuClick } from "./contextMenus";
import { handleBrowserDownloadCreated, resolvePendingPrompt } from "./interception";
import { nativeClient } from "../communication/nativeClient";
import { extractExtensionFromUrlOrName } from "../security/validators";
import { loadSettings, saveSettings } from "../shared/storage";

const apiRoot: typeof chrome =
  typeof (globalThis as unknown as { browser?: typeof chrome }).browser !== "undefined"
    ? ((globalThis as unknown as { browser: typeof chrome }).browser)
    : chrome;

const handledDownloadIds = new Set<number>();
const inFlightDownloadIds = new Set<number>();

function shouldSkipBrowserDownload(item: {
  id: number;
  url?: string;
  finalUrl?: string;
  byExtensionId?: string;
}): boolean {
  if (handledDownloadIds.has(item.id) || inFlightDownloadIds.has(item.id)) {
    return true;
  }
  if (item.byExtensionId && item.byExtensionId === apiRoot.runtime?.id) {
    return true;
  }
  const url = item.finalUrl || item.url || "";
  if (!url || /^(blob|chrome-extension|moz-extension|about):/i.test(url)) {
    return true;
  }
  return false;
}

async function processDownloadItem(item: chrome.downloads.DownloadItem): Promise<void> {
  if (shouldSkipBrowserDownload(item)) return;
  const effectiveUrl = item.finalUrl || item.url;
  if (!effectiveUrl) return;

  inFlightDownloadIds.add(item.id);
  try {
    const outcome = await handleBrowserDownloadCreated({
      id: item.id,
      url: item.url,
      finalUrl: item.finalUrl,
      filename: item.filename,
      mime: item.mime,
      fileSize: item.fileSize,
      referrer: item.referrer,
    });
    if (outcome !== "ignored") {
      handledDownloadIds.add(item.id);
    }
  } finally {
    inFlightDownloadIds.delete(item.id);
  }
}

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
  if (shouldSkipBrowserDownload(item)) return;
  const effectiveUrl = item.finalUrl || item.url;
  if (!effectiveUrl) return;

  // On Chromium/Edge/Brave, dynamic download buttons often lack filename/extension/mime
  // when onCreated fires before response headers arrive. Defer those to onDeterminingFilename.
  const hasDeterminingHook = typeof apiRoot.downloads.onDeterminingFilename !== "undefined";
  const hasKnownExt = Boolean(
    extractExtensionFromUrlOrName(effectiveUrl, item.filename, item.mime)
  );
  if (hasDeterminingHook && !item.filename && !hasKnownExt) {
    return;
  }

  void processDownloadItem(item);
});

apiRoot.downloads.onDeterminingFilename?.addListener((item, suggest) => {
  if (shouldSkipBrowserDownload(item)) {
    suggest();
    return false;
  }

  inFlightDownloadIds.add(item.id);
  void (async () => {
    try {
      const outcome = await handleBrowserDownloadCreated({
        id: item.id,
        url: item.url,
        finalUrl: item.finalUrl,
        filename: item.filename,
        mime: item.mime,
        fileSize: item.fileSize,
        referrer: item.referrer,
      });
      if (outcome !== "ignored") {
        handledDownloadIds.add(item.id);
      }
    } finally {
      inFlightDownloadIds.delete(item.id);
      try {
        suggest();
      } catch {
        // Download may already have been cancelled by FluxDM interception
      }
    }
  })();

  // Keep filename suggestion asynchronous while we evaluate/intercept the download
  return true;
});

apiRoot.downloads.onChanged?.addListener((delta) => {
  if (!delta.filename?.current && !delta.mime?.current) return;
  if (handledDownloadIds.has(delta.id) || inFlightDownloadIds.has(delta.id)) return;
  apiRoot.downloads.search({ id: delta.id }, (items) => {
    void apiRoot.runtime.lastError;
    const item = items?.[0];
    if (item) {
      void processDownloadItem(item);
    }
  });
});

apiRoot.downloads.onErased?.addListener((id) => {
  handledDownloadIds.delete(id);
  inFlightDownloadIds.delete(id);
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
