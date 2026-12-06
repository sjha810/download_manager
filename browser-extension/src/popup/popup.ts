import { getBrowserRuntime } from "../adapters/browserAdapter";
import { handoffToDesktop, resolvePendingPrompt } from "../background/interception";
import { nativeClient } from "../communication/nativeClient";
import { extractUrlsFromText, isSupportedHttpUrl } from "../security/validators";
import {
  loadPendingPrompts,
  loadSettings,
  loadTransferHistory,
  saveSettings,
} from "../shared/storage";
import {
  ConnectionState,
  DesktopDownloadSummary,
  InterceptionMode,
  TransferHistoryEntry,
} from "../shared/types";

const MODE_CYCLE: InterceptionMode[] = ["automatic", "ask", "manual"];
let refreshTimer: number | null = null;
let currentTheme: "dark" | "light" = "dark";
let currentMode: InterceptionMode = "automatic";

function el<T extends HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return idx === 0 ? `${val.toFixed(0)} ${units[idx]}` : `${val.toFixed(1)} ${units[idx]}`;
}

function formatSpeed(bps: number): string {
  if (!Number.isFinite(bps) || bps <= 0) return "--";
  return `${formatBytes(bps)}/s`;
}

async function initPopup(): Promise<void> {
  const api = getBrowserRuntime();
  const settings = await loadSettings();
  currentTheme = settings.theme;
  currentMode = settings.interceptionMode;
  applyThemeClass(currentTheme);

  el("stat-mode").textContent = currentMode;
  el<HTMLSelectElement>("quick-category").value = settings.defaultCategory;
  el<HTMLSelectElement>("batch-category").value = settings.defaultCategory;
  el<HTMLInputElement>("quick-dest").value = settings.defaultDestination;

  el("btn-settings").addEventListener("click", () => void api.openOptionsPage());
  el("btn-theme").addEventListener("click", () => void togglePopupTheme());
  el("btn-cycle-mode").addEventListener("click", () => void cycleInterceptionMode());
  el("btn-open-desktop").addEventListener("click", () => {
    void nativeClient.send("open_desktop");
  });
  el("btn-retry-conn").addEventListener("click", () => void refreshAll());
  el("btn-refresh").addEventListener("click", () => void refreshAll());
  el("btn-pair").addEventListener("click", () => void handlePair());

  el("tab-btn-single").addEventListener("click", () => switchTab("single"));
  el("tab-btn-batch").addEventListener("click", () => switchTab("batch"));

  el("btn-probe").addEventListener("click", () => void handleProbeUrl());
  el("btn-send-url").addEventListener("click", () => void handleQuickSend());
  el("btn-grab-tab").addEventListener("click", () => void handleGrabTabLinks());
  el("btn-extract-urls").addEventListener("click", handleExtractBatchUrls);
  el("btn-send-batch-list").addEventListener("click", () => void handleBatchSend());
  el<HTMLSelectElement>("speed-limit").addEventListener(
    "change",
    () => void handleSpeedLimitChange()
  );

  await refreshAll();
  startLivePolling();
}

function applyThemeClass(theme: "dark" | "light"): void {
  document.body.className = theme === "light" ? "theme-light" : "theme-dark";
}

async function togglePopupTheme(): Promise<void> {
  currentTheme = currentTheme === "dark" ? "light" : "dark";
  applyThemeClass(currentTheme);
  await saveSettings({ theme: currentTheme });
}

async function cycleInterceptionMode(): Promise<void> {
  const idx = MODE_CYCLE.indexOf(currentMode);
  currentMode = MODE_CYCLE[(idx + 1) % MODE_CYCLE.length] ?? "ask";
  el("stat-mode").textContent = currentMode;
  await saveSettings({ interceptionMode: currentMode });
  el("quick-feedback").textContent = `Interception mode: ${currentMode}`;
}

function switchTab(tab: "single" | "batch"): void {
  const isSingle = tab === "single";
  el("tab-btn-single").classList.toggle("active", isSingle);
  el("tab-btn-batch").classList.toggle("active", !isSingle);
  el("tab-btn-single").setAttribute("aria-selected", String(isSingle));
  el("tab-btn-batch").setAttribute("aria-selected", String(!isSingle));
  el("panel-single").classList.toggle("hidden", !isSingle);
  el("panel-batch").classList.toggle("hidden", isSingle);
}

function startLivePolling(): void {
  if (refreshTimer !== null) window.clearInterval(refreshTimer);
  refreshTimer = window.setInterval(() => {
    void refreshAll();
  }, 1500);
}

async function handlePair(): Promise<void> {
  const code = el<HTMLInputElement>("pairing-code").value.trim();
  const msgEl = el("pairing-msg");
  if (!code) {
    msgEl.textContent = "Enter the pairing code from FluxDM Desktop.";
    return;
  }
  const resp = await nativeClient.pair(code);
  if (!resp.ok) {
    msgEl.textContent = resp.error?.message ?? "Pairing failed.";
    return;
  }
  msgEl.textContent = "";
  await refreshAll();
}

async function handleProbeUrl(): Promise<void> {
  const url = el<HTMLInputElement>("quick-url").value.trim();
  const probePill = el("probe-info");
  if (!isSupportedHttpUrl(url)) {
    probePill.textContent = "Enter a valid http:// or https:// URL first.";
    probePill.classList.remove("hidden");
    return;
  }
  probePill.textContent = "Inspecting remote headers...";
  probePill.classList.remove("hidden");

  const resp = await nativeClient.probeUrl(url);
  if (!resp.ok) {
    probePill.textContent = resp.error?.message ?? "Could not inspect remote URL.";
    return;
  }
  const info = resp.data;
  const sizeTxt =
    typeof info.file_size === "number" && info.file_size > 0
      ? formatBytes(info.file_size)
      : "Unknown size";
  const resumeTxt = info.accept_ranges ? "Resume OK" : "Single stream";
  const magicTxt = info.magic_type ? ` • ${info.magic_type}` : "";
  const riskTxt = info.risk_level && info.risk_level !== "SAFE" ? ` • [${info.risk_level}]` : "";
  const warnTxt =
    info.warnings && info.warnings.length > 0 ? ` — ${info.warnings[0]}` : "";
  probePill.textContent = `${info.filename} • ${sizeTxt} • ${resumeTxt} • ${info.category}${magicTxt}${riskTxt}${warnTxt}`;

  const fnInput = el<HTMLInputElement>("quick-filename");
  if (!fnInput.value.trim() && info.filename) {
    fnInput.value = info.filename;
  }
  const catSel = el<HTMLSelectElement>("quick-category");
  if (catSel.value === "Auto" && info.category) {
    catSel.value = info.category;
  }
}

async function handleQuickSend(): Promise<void> {
  const url = el<HTMLInputElement>("quick-url").value.trim();
  const filename = el<HTMLInputElement>("quick-filename").value.trim() || undefined;
  const category = el<HTMLSelectElement>("quick-category").value;
  const destination = el<HTMLInputElement>("quick-dest").value.trim() || undefined;
  const feedback = el("quick-feedback");

  if (!isSupportedHttpUrl(url)) {
    feedback.textContent = "Please enter a valid HTTP/HTTPS URL.";
    return;
  }

  feedback.textContent = "Sending to FluxDM...";
  const res = await handoffToDesktop({ url, filename, category, destination });
  if (res.accepted) {
    feedback.textContent = `Queued: ${res.entry.filename}`;
    el<HTMLInputElement>("quick-url").value = "";
    el<HTMLInputElement>("quick-filename").value = "";
    el("probe-info").classList.add("hidden");
  } else {
    feedback.textContent = res.entry.errorMessage ?? "Failed to queue download.";
  }
  await refreshAll();
}

function handleExtractBatchUrls(): void {
  const area = el<HTMLTextAreaElement>("batch-urls");
  const urls = extractUrlsFromText(area.value);
  const feedback = el("quick-feedback");
  if (urls.length === 0) {
    feedback.textContent = "No valid HTTP/HTTPS URLs detected in text.";
    return;
  }
  area.value = urls.join("\n");
  feedback.textContent = `Extracted ${urls.length} unique URL(s).`;
}

async function handleGrabTabLinks(): Promise<void> {
  const api = getBrowserRuntime();
  const feedback = el("quick-feedback");
  const area = el<HTMLTextAreaElement>("batch-urls");
  feedback.textContent = "Scanning active tab for links...";
  try {
    const links = await api.grabActiveTabLinks();
    if (links.length === 0) {
      feedback.textContent = "No HTTP/HTTPS links found on active tab.";
      return;
    }
    area.value = links.join("\n");
    feedback.textContent = `Grabbed ${links.length} link(s) from active tab.`;
  } catch (err) {
    feedback.textContent = err instanceof Error ? err.message : String(err);
  }
}

async function handleBatchSend(): Promise<void> {
  const area = el<HTMLTextAreaElement>("batch-urls");
  const btn = el<HTMLButtonElement>("btn-send-batch-list");
  const urls = extractUrlsFromText(area.value);
  const category = el<HTMLSelectElement>("batch-category").value;
  const feedback = el("quick-feedback");
  if (urls.length === 0) {
    feedback.textContent = "Paste one or more valid HTTP/HTTPS URLs.";
    return;
  }
  btn.disabled = true;
  feedback.textContent = `Sending ${urls.length} URL(s) to FluxDM...`;
  try {
    const resp = await nativeClient.send<{ accepted?: number; rejected?: number }>("add_batch", {
      items: urls.slice(0, 100).map((url) => ({
        url,
        category: category === "Auto" ? undefined : category,
      })),
    });
    if (resp.ok) {
      const accepted = resp.data.accepted ?? urls.length;
      const rejected = resp.data.rejected ?? 0;
      if (accepted > 0) {
        feedback.textContent =
          rejected > 0
            ? `Queued ${accepted} download(s) (${rejected} rejected).`
            : `Queued ${accepted} download(s).`;
        area.value = "";
      } else {
        feedback.textContent = `No URLs queued (${rejected} rejected).`;
      }
    } else {
      feedback.textContent = resp.error?.message ?? "Batch transfer failed.";
    }
    await refreshAll();
  } catch (err) {
    feedback.textContent = err instanceof Error ? err.message : "Batch transfer failed.";
  } finally {
    btn.disabled = false;
  }
}

async function handleSpeedLimitChange(): Promise<void> {
  const sel = el<HTMLSelectElement>("speed-limit");
  const kbps = Number.parseInt(sel.value, 10) || 0;
  const resp = await nativeClient.setSpeedLimit(kbps);
  el("quick-feedback").textContent = resp.ok
    ? `Desktop speed limit updated (${sel.options[sel.selectedIndex]?.text ?? "Updated"}).`
    : (resp.error?.message ?? "Could not update speed limit.");
}

async function refreshAll(): Promise<void> {
  const status = await nativeClient.checkConnection();
  renderConnectionState(status.state, status.errorMessage);
  el("stat-active").textContent = String(status.statistics?.active ?? 0);

  if (typeof status.globalBandwidthLimitKbps === "number") {
    const sel = el<HTMLSelectElement>("speed-limit");
    const target = String(status.globalBandwidthLimitKbps);
    if (Array.from(sel.options).some((opt) => opt.value === target)) {
      sel.value = target;
    }
  }

  await renderPendingPrompts();
  await renderRecentList(status.recent ?? []);
}

function renderConnectionState(state: ConnectionState, errMsg?: string): void {
  const badge = el("conn-badge");
  const pairCard = el("pairing-card");
  const troubleCard = el("troubleshoot-card");
  const troubleText = el("troubleshoot-text");

  pairCard.classList.add("hidden");
  troubleCard.classList.add("hidden");

  if (state === "connected") {
    badge.className = "badge badge-ok";
    badge.textContent = "Connected";
  } else if (state === "not_paired") {
    badge.className = "badge badge-warn";
    badge.textContent = "Not paired";
    pairCard.classList.remove("hidden");
  } else if (state === "app_not_running") {
    badge.className = "badge badge-warn";
    badge.textContent = "Application not running";
    troubleText.textContent = "Start FluxDM on your desktop to transfer downloads.";
    troubleCard.classList.remove("hidden");
  } else {
    badge.className = "badge badge-err";
    badge.textContent = "Connection error";
    troubleText.textContent = errMsg ?? "Unable to reach FluxDM Native Messaging Host.";
    troubleCard.classList.remove("hidden");
  }
}

async function renderPendingPrompts(): Promise<void> {
  const prompts = await loadPendingPrompts();
  const box = el("pending-prompts");
  const list = el("prompt-list");
  list.innerHTML = "";

  if (prompts.length === 0) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");

  for (const p of prompts) {
    const row = document.createElement("div");
    row.className = "item";
    row.innerHTML = `
      <div class="item-top"><span class="item-name">${escapeHtml(p.filename)}</span></div>
      <div class="item-actions">
        <button class="btn-primary act-dm">Send to FluxDM</button>
        <button class="btn-secondary act-br">Download in Browser</button>
      </div>
    `;
    row.querySelector(".act-dm")?.addEventListener("click", () => {
      void resolvePendingPrompt(p.promptId, "desktop").then(() => refreshAll());
    });
    row.querySelector(".act-br")?.addEventListener("click", () => {
      void resolvePendingPrompt(p.promptId, "browser").then(() => refreshAll());
    });
    list.appendChild(row);
  }
}

async function renderRecentList(desktopDownloads: DesktopDownloadSummary[]): Promise<void> {
  const history = await loadTransferHistory();
  const pendingCount = history.filter((h) => h.transferStatus === "pending").length;
  el("stat-pending").textContent = String(pendingCount);

  const list = el("recent-list");
  list.innerHTML = "";

  if (desktopDownloads.length === 0 && history.length === 0) {
    list.innerHTML = '<p class="muted">No recent downloads or transfers yet.</p>';
    return;
  }

  for (const dl of desktopDownloads.slice(0, 8)) {
    const pct = Math.max(0, Math.min(100, dl.progress));
    const sizeInfo =
      dl.file_size > 0
        ? `${formatBytes(dl.downloaded_size)} / ${formatBytes(dl.file_size)}`
        : formatBytes(dl.downloaded_size);
    const speedInfo = dl.speed > 0 ? ` • ${formatSpeed(dl.speed)}` : "";
    const item = document.createElement("div");
    item.className = "item";
    item.innerHTML = `
      <div class="item-top">
        <span class="item-name">${escapeHtml(dl.filename)}</span>
        <span class="mono">${pct.toFixed(0)}%</span>
      </div>
      <div class="progress-track" aria-hidden="true">
        <div class="progress-fill" style="width: ${pct.toFixed(1)}%"></div>
      </div>
      <div class="item-meta">
        <span>${escapeHtml(dl.status)} • ${escapeHtml(sizeInfo)}${escapeHtml(speedInfo)}</span>
        <span>${escapeHtml(dl.category || "Other")}</span>
      </div>
      <div class="item-actions"></div>
    `;
    const actions = item.querySelector(".item-actions") as HTMLElement;
    if (dl.status === "downloading" || dl.status === "queued") {
      const pauseBtn = document.createElement("button");
      pauseBtn.className = "btn-secondary";
      pauseBtn.textContent = "Pause";
      pauseBtn.addEventListener("click", () => {
        void nativeClient.send("pause_download", { download_id: dl.id }).then(() => refreshAll());
      });
      actions.appendChild(pauseBtn);
    } else if (dl.status === "paused" || dl.status === "failed") {
      const resBtn = document.createElement("button");
      resBtn.className = "btn-primary";
      resBtn.textContent = "Resume";
      resBtn.addEventListener("click", () => {
        void nativeClient.send("resume_download", { download_id: dl.id }).then(() => refreshAll());
      });
      actions.appendChild(resBtn);
    }
    list.appendChild(item);
  }

  const failedTransfers: TransferHistoryEntry[] = history
    .filter((h) => h.transferStatus === "failed" || h.transferStatus === "fallback_browser")
    .slice(0, 4);

  for (const tr of failedTransfers) {
    const item = document.createElement("div");
    item.className = "item";
    item.innerHTML = `
      <div class="item-top">
        <span class="item-name">${escapeHtml(tr.filename)}</span>
        <span>${escapeHtml(tr.transferStatus)}</span>
      </div>
      <div class="item-meta"><span>${escapeHtml(tr.errorMessage ?? "")}</span></div>
      <div class="item-actions">
        <button class="btn-secondary act-retry">Retry Transfer</button>
      </div>
    `;
    item.querySelector(".act-retry")?.addEventListener("click", () => {
      void handoffToDesktop({ url: tr.url, filename: tr.filename, sourcePage: tr.sourcePage }).then(
        () => refreshAll()
      );
    });
    list.appendChild(item);
  }
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

document.addEventListener("DOMContentLoaded", () => {
  void initPopup();
});
