import { getBrowserRuntime } from "../adapters/browserAdapter";
import { rebuildContextMenus } from "../background/contextMenus";
import { clearAuthState, loadSettings, saveSettings } from "../shared/storage";
import { InterceptionMode } from "../shared/types";

function byId<T extends HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

async function initOptions(): Promise<void> {
  const s = await loadSettings();
  document.body.className = s.theme === "light" ? "theme-light" : "theme-dark";

  byId<HTMLSelectElement>("interceptionMode").value = s.interceptionMode;
  byId<HTMLInputElement>("autoInterceptEnabled").checked = s.autoInterceptEnabled;
  byId<HTMLInputElement>("extensionFilters").value = s.extensionFilters.join(", ");
  byId<HTMLInputElement>("excludedDomains").value = s.excludedDomains.join(", ");
  byId<HTMLInputElement>("minFileSizeKb").value = String(Math.round(s.minFileSizeBytes / 1024));
  byId<HTMLInputElement>("maxFileSizeMb").value = String(
    Math.round(s.maxFileSizeBytes / (1024 * 1024))
  );
  byId<HTMLSelectElement>("defaultCategory").value = s.defaultCategory;
  byId<HTMLSelectElement>("theme").value = s.theme;
  byId<HTMLInputElement>("defaultDestination").value = s.defaultDestination;
  byId<HTMLInputElement>("showContextMenus").checked = s.showContextMenus;
  byId<HTMLInputElement>("notificationsEnabled").checked = s.notificationsEnabled;
  byId<HTMLInputElement>("sendReferer").checked = s.sendReferer;
  byId<HTMLInputElement>("useLocalApiFallback").checked = s.useLocalApiFallback;
  byId<HTMLInputElement>("localApiPort").value = String(s.localApiPort);

  byId("btn-save").addEventListener("click", () => void saveOptions());
  byId("btn-disconnect").addEventListener("click", () => {
    const api = getBrowserRuntime();
    void clearAuthState(api.target).then(() => {
      byId("save-status").textContent = "Local pairing token cleared.";
    });
  });
}

async function saveOptions(): Promise<void> {
  const parseCsv = (raw: string): string[] =>
    raw
      .split(",")
      .map((x) => x.trim())
      .filter(Boolean);

  const minKb = Math.max(0, Number(byId<HTMLInputElement>("minFileSizeKb").value) || 0);
  const maxMb = Math.max(0, Number(byId<HTMLInputElement>("maxFileSizeMb").value) || 0);
  const theme = byId<HTMLSelectElement>("theme").value === "light" ? "light" : "dark";

  await saveSettings({
    interceptionMode: byId<HTMLSelectElement>("interceptionMode").value as InterceptionMode,
    autoInterceptEnabled: byId<HTMLInputElement>("autoInterceptEnabled").checked,
    extensionFilters: parseCsv(byId<HTMLInputElement>("extensionFilters").value),
    excludedDomains: parseCsv(byId<HTMLInputElement>("excludedDomains").value),
    minFileSizeBytes: minKb * 1024,
    maxFileSizeBytes: maxMb * 1024 * 1024,
    defaultCategory: byId<HTMLSelectElement>("defaultCategory").value,
    theme,
    defaultDestination: byId<HTMLInputElement>("defaultDestination").value.trim(),
    showContextMenus: byId<HTMLInputElement>("showContextMenus").checked,
    notificationsEnabled: byId<HTMLInputElement>("notificationsEnabled").checked,
    sendReferer: byId<HTMLInputElement>("sendReferer").checked,
    useLocalApiFallback: byId<HTMLInputElement>("useLocalApiFallback").checked,
    localApiPort: Number(byId<HTMLInputElement>("localApiPort").value) || 47832,
  });

  document.body.className = theme === "light" ? "theme-light" : "theme-dark";
  await rebuildContextMenus();
  byId("save-status").textContent = "Settings saved.";
}

document.addEventListener("DOMContentLoaded", () => {
  void initOptions();
});
