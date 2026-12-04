import { getBrowserRuntime } from "../adapters/browserAdapter";
import { nativeClient } from "../communication/nativeClient";
import { isSupportedHttpUrl } from "../security/validators";
import { loadSettings } from "../shared/storage";
import { handoffToDesktop } from "./interception";

export const MENU_IDS = {
  DOWNLOAD_LINK: "fluxdm_download_link",
  DOWNLOAD_MEDIA: "fluxdm_download_media",
  DOWNLOAD_PAGE: "fluxdm_send_page_url",
  DOWNLOAD_ALL_LINKS: "fluxdm_download_all_links",
  DOWNLOAD_SELECTION_OR_GENERIC: "fluxdm_download_generic",
} as const;

const SUPPORTED_BULK_EXTENSIONS = new Set([
  ".zip", ".rar", ".7z", ".tar", ".gz", ".iso",
  ".pdf", ".doc", ".docx", ".xls", ".xlsx",
  ".mp4", ".webm", ".mkv", ".mp3", ".m4a", ".flac", ".exe", ".msi",
]);

export async function rebuildContextMenus(): Promise<void> {
  const api = getBrowserRuntime();
  await api.removeAllContextMenus();

  const settings = await loadSettings();
  if (!settings.showContextMenus) {
    return;
  }

  await api.createContextMenu({
    id: MENU_IDS.DOWNLOAD_SELECTION_OR_GENERIC,
    title: "Download with Desktop Manager (FluxDM)",
    contexts: ["page", "selection"],
  });
  await api.createContextMenu({
    id: MENU_IDS.DOWNLOAD_LINK,
    title: "Download link with Desktop Manager",
    contexts: ["link"],
  });
  await api.createContextMenu({
    id: MENU_IDS.DOWNLOAD_MEDIA,
    title: "Download selected media",
    contexts: ["video", "audio", "image"],
  });
  await api.createContextMenu({
    id: MENU_IDS.DOWNLOAD_ALL_LINKS,
    title: "Download all supported links on page",
    contexts: ["page"],
  });
  await api.createContextMenu({
    id: MENU_IDS.DOWNLOAD_PAGE,
    title: "Send current URL to Desktop Manager",
    contexts: ["page"],
  });
}

export async function handleContextMenuClick(
  info: chrome.contextMenus.OnClickData,
  tab?: chrome.tabs.Tab
): Promise<void> {
  const sourcePage = tab?.url;

  if (info.menuItemId === MENU_IDS.DOWNLOAD_LINK && info.linkUrl) {
    if (isSupportedHttpUrl(info.linkUrl)) {
      await handoffToDesktop({ url: info.linkUrl, sourcePage, referer: sourcePage });
    }
    return;
  }

  if (info.menuItemId === MENU_IDS.DOWNLOAD_MEDIA && info.srcUrl) {
    if (isSupportedHttpUrl(info.srcUrl)) {
      const category = info.mediaType === "image" ? "Images" : info.mediaType === "audio" ? "Music" : "Videos";
      await handoffToDesktop({
        url: info.srcUrl,
        sourcePage,
        referer: sourcePage,
        category,
      });
    }
    return;
  }

  if (
    (info.menuItemId === MENU_IDS.DOWNLOAD_PAGE ||
      info.menuItemId === MENU_IDS.DOWNLOAD_SELECTION_OR_GENERIC) &&
    sourcePage
  ) {
    if (isSupportedHttpUrl(sourcePage)) {
      await handoffToDesktop({ url: sourcePage, sourcePage });
    }
    return;
  }

  if (info.menuItemId === MENU_IDS.DOWNLOAD_ALL_LINKS && tab?.id !== undefined) {
    await collectAndSendPageLinks(tab.id, sourcePage);
  }
}

export async function collectAndSendPageLinks(
  tabId: number,
  sourcePage?: string
): Promise<number> {
  if (typeof chrome === "undefined" || !chrome.scripting?.executeScript) {
    return 0;
  }
  try {
    const results = await chrome.scripting.executeScript({
      target: { tabId },
      func: () => {
        const anchors = Array.from(document.querySelectorAll("a[href], video[src], audio[src], source[src]"));
        return anchors
          .map((el) => (el as HTMLAnchorElement).href || (el as HTMLMediaElement).src)
          .filter((u) => typeof u === "string" && /^https?:\/\//i.test(u));
      },
    });
    const rawUrls = (results[0]?.result as string[] | undefined) ?? [];
    const unique = Array.from(new Set(rawUrls)).filter((u) => {
      try {
        const p = new URL(u).pathname.toLowerCase();
        return Array.from(SUPPORTED_BULK_EXTENSIONS).some((ext) => p.endsWith(ext));
      } catch {
        return false;
      }
    });
    if (unique.length === 0) return 0;

    const batch = unique.slice(0, 100).map((url) => ({
      url,
      source_page: sourcePage,
      referer: sourcePage,
    }));
    const resp = await nativeClient.send<{ accepted?: number }>("add_batch", { items: batch });
    return resp.ok ? (resp.data.accepted ?? batch.length) : 0;
  } catch {
    return 0;
  }
}
