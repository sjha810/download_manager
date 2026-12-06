import { getBrowserRuntime } from "../adapters/browserAdapter";
import { NativeClient, nativeClient } from "../communication/nativeClient";
import { isDownloadEligible, sanitizeSuggestedFilename } from "../security/validators";
import {
  loadPendingPrompts,
  loadSettings,
  recordTransferEntry,
  savePendingPrompts,
} from "../shared/storage";
import { PendingPromptDownload, TransferHistoryEntry } from "../shared/types";

const fallbackBypassUrls = new Set<string>();

export function markBypassUrl(url: string): void {
  fallbackBypassUrls.add(url);
  setTimeout(() => fallbackBypassUrls.delete(url), 15_000);
}

export function consumeBypassUrl(url: string): boolean {
  if (!fallbackBypassUrls.has(url)) return false;
  fallbackBypassUrls.delete(url);
  return true;
}

export interface HandoffParams {
  url: string;
  filename?: string;
  mimeType?: string;
  fileSize?: number;
  referer?: string;
  sourcePage?: string;
  category?: string;
  destination?: string;
}

export async function handoffToDesktop(
  params: HandoffParams,
  client: NativeClient = nativeClient
): Promise<{ accepted: boolean; entry: TransferHistoryEntry }> {
  const api = getBrowserRuntime();
  const settings = await loadSettings();
  const cleanName = sanitizeSuggestedFilename(params.filename) ?? deriveName(params.url);
  const localId = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;

  const payload: Record<string, unknown> = {
    url: params.url,
    filename: cleanName,
    mime_type: params.mimeType,
    file_size: params.fileSize,
    category:
      params.category && params.category !== "Auto"
        ? params.category
        : settings.defaultCategory !== "Auto"
          ? settings.defaultCategory
          : undefined,
    destination: params.destination || settings.defaultDestination || undefined,
    source_page: params.sourcePage,
    browser_name: api.target,
  };
  if (settings.sendReferer && params.referer) {
    payload.referer = params.referer;
  }

  const resp = await client.send<{
    transfer_id?: number;
    download_id?: number;
    filename?: string;
    status?: string;
  }>("add_download", payload);

  if (resp.ok) {
    const entry: TransferHistoryEntry = {
      localId,
      transferId: resp.data.transfer_id,
      downloadId: resp.data.download_id,
      url: params.url,
      filename: resp.data.filename ?? cleanName,
      sourcePage: params.sourcePage,
      transferStatus: "accepted",
      downloadStatus: resp.data.status ?? "queued",
      createdAt: new Date().toISOString(),
    };
    await recordTransferEntry(entry);
    if (settings.notificationsEnabled) {
      await api.createNotification(
        `fluxdm-ok-${localId}`,
        "Sent to FluxDM",
        `${entry.filename} queued in FluxDM.`
      );
    }
    return { accepted: true, entry };
  }

  const errEntry: TransferHistoryEntry = {
    localId,
    url: params.url,
    filename: cleanName,
    sourcePage: params.sourcePage,
    transferStatus: "failed",
    errorMessage: resp.error?.message ?? "Desktop handoff failed",
    createdAt: new Date().toISOString(),
  };
  await recordTransferEntry(errEntry);
  return { accepted: false, entry: errEntry };
}

export async function handleBrowserDownloadCreated(
  downloadItem: {
    id: number;
    url: string;
    finalUrl?: string;
    filename?: string;
    mime?: string;
    fileSize?: number;
    referrer?: string;
  },
  client: NativeClient = nativeClient
): Promise<"transferred" | "prompted" | "ignored" | "fallback"> {
  const api = getBrowserRuntime();
  const effectiveUrl = downloadItem.finalUrl || downloadItem.url;
  if (consumeBypassUrl(effectiveUrl) || consumeBypassUrl(downloadItem.url)) {
    return "ignored";
  }

  const settings = await loadSettings();
  if (settings.interceptionMode === "manual" || !settings.autoInterceptEnabled) {
    return "ignored";
  }

  if (
    !isDownloadEligible(
      {
        url: effectiveUrl,
        filename: downloadItem.filename,
        fileSize: downloadItem.fileSize,
        mimeType: downloadItem.mime,
        fromBrowserDownload: true,
      },
      settings
    )
  ) {
    return "ignored";
  }

  if (settings.interceptionMode === "ask") {
    try {
      await api.cancelBrowserDownload(downloadItem.id);
    } catch {
      return "ignored";
    }
    const prompts = await loadPendingPrompts();
    const prompt: PendingPromptDownload = {
      promptId: `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      url: effectiveUrl,
      filename: sanitizeSuggestedFilename(downloadItem.filename) ?? deriveName(effectiveUrl),
      mimeType: downloadItem.mime,
      fileSize: downloadItem.fileSize,
      referer: downloadItem.referrer,
      createdAt: Date.now(),
    };
    await savePendingPrompts([prompt, ...prompts]);
    await api.setBadgeText(String(prompts.length + 1));
    if (settings.notificationsEnabled) {
      await api.createNotification(
        `fluxdm-ask-${prompt.promptId}`,
        "Download Intercepted",
        `Open FluxDM popup to send "${prompt.filename}" or keep in browser.`
      );
    }
    await api.openPromptPopup?.();
    return "prompted";
  }

  // Automatic mode: try cancelling browser download ONLY if desktop accepts,
  // OR cancel first and restore browser download cleanly if desktop handoff fails.
  const result = await handoffToDesktop(
    {
      url: effectiveUrl,
      filename: downloadItem.filename,
      mimeType: downloadItem.mime,
      fileSize: downloadItem.fileSize,
      referer: downloadItem.referrer,
    },
    client
  );

  if (result.accepted) {
    try {
      await api.cancelBrowserDownload(downloadItem.id);
    } catch {
      // Browser download may already have completed quickly
    }
    return "transferred";
  }

  // Never silently discard: keep browser download intact!
  await recordTransferEntry({
    ...result.entry,
    transferStatus: "fallback_browser",
    errorMessage: `Kept in browser (${result.entry.errorMessage ?? "Desktop unavailable"})`,
  });
  return "fallback";
}

export async function resolvePendingPrompt(
  promptId: string,
  choice: "desktop" | "browser" | "dismiss",
  client: NativeClient = nativeClient
): Promise<boolean> {
  const api = getBrowserRuntime();
  const prompts = await loadPendingPrompts();
  const target = prompts.find((p) => p.promptId === promptId);
  const remaining = prompts.filter((p) => p.promptId !== promptId);
  await savePendingPrompts(remaining);
  await api.setBadgeText(remaining.length > 0 ? String(remaining.length) : "");

  if (!target || choice === "dismiss") {
    return true;
  }

  if (choice === "browser") {
    markBypassUrl(target.url);
    await api.startBrowserDownload(target.url, target.filename);
    return true;
  }

  const res = await handoffToDesktop(
    {
      url: target.url,
      filename: target.filename,
      mimeType: target.mimeType,
      fileSize: target.fileSize,
      referer: target.referer,
      sourcePage: target.sourcePage,
    },
    client
  );
  if (!res.accepted) {
    // Fallback to browser so user never loses the download
    markBypassUrl(target.url);
    await api.startBrowserDownload(target.url, target.filename);
    return false;
  }
  return true;
}

function deriveName(rawUrl: string): string {
  try {
    const pathname = new URL(rawUrl).pathname;
    const leaf = pathname.split("/").pop() ?? "";
    return sanitizeSuggestedFilename(decodeURIComponent(leaf)) ?? "download.bin";
  } catch {
    return "download.bin";
  }
}
