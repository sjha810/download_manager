import { getBrowserRuntime } from "../adapters/browserAdapter";
import {
  AuthState,
  BrowserTarget,
  CURRENT_SETTINGS_VERSION,
  DEFAULT_EXTENSION_SETTINGS,
  ExtensionSettings,
  PendingPromptDownload,
  TransferHistoryEntry,
} from "./types";

const SETTINGS_KEY = "fluxdm_settings";
const AUTH_KEY = "fluxdm_auth";
const HISTORY_KEY = "fluxdm_transfers";
const PENDING_PROMPT_KEY = "fluxdm_pending_prompts";
const MAX_HISTORY_ITEMS = 100;

export async function loadSettings(): Promise<ExtensionSettings> {
  const api = getBrowserRuntime();
  const data = await api.storageGet<Record<string, unknown>>([SETTINGS_KEY]);
  const stored = (data[SETTINGS_KEY] as Partial<ExtensionSettings> | undefined) ?? {};
  // Migrate legacy v1 installs where "ask" was the default so downloads start in FluxDM automatically.
  if (
    stored.settingsVersion === undefined &&
    stored.interceptionMode === "ask"
  ) {
    const migrated: ExtensionSettings = {
      ...DEFAULT_EXTENSION_SETTINGS,
      ...stored,
      interceptionMode: "automatic",
      settingsVersion: CURRENT_SETTINGS_VERSION,
    };
    await api.storageSet({ [SETTINGS_KEY]: migrated });
    return migrated;
  }
  return { ...DEFAULT_EXTENSION_SETTINGS, ...stored, settingsVersion: CURRENT_SETTINGS_VERSION };
}

export async function saveSettings(
  partial: Partial<ExtensionSettings>
): Promise<ExtensionSettings> {
  const current = await loadSettings();
  const next: ExtensionSettings = {
    ...current,
    ...partial,
    settingsVersion: CURRENT_SETTINGS_VERSION,
  };
  const api = getBrowserRuntime();
  await api.storageSet({ [SETTINGS_KEY]: next });
  return next;
}

export async function loadAuthState(defaultBrowser: BrowserTarget): Promise<AuthState> {
  const api = getBrowserRuntime();
  const data = await api.storageGet<Record<string, unknown>>([AUTH_KEY]);
  const stored = data[AUTH_KEY] as Partial<AuthState> | undefined;
  return {
    paired: Boolean(stored?.paired && stored?.authToken),
    authToken: stored?.authToken ?? null,
    browserName: stored?.browserName ?? defaultBrowser,
  };
}

export async function saveAuthState(state: AuthState): Promise<void> {
  const api = getBrowserRuntime();
  await api.storageSet({ [AUTH_KEY]: state });
}

export async function clearAuthState(defaultBrowser: BrowserTarget): Promise<void> {
  await saveAuthState({
    paired: false,
    authToken: null,
    browserName: defaultBrowser,
  });
}

export async function loadTransferHistory(): Promise<TransferHistoryEntry[]> {
  const api = getBrowserRuntime();
  const data = await api.storageGet<Record<string, unknown>>([HISTORY_KEY]);
  const list = data[HISTORY_KEY];
  return Array.isArray(list) ? (list as TransferHistoryEntry[]) : [];
}

export async function recordTransferEntry(entry: TransferHistoryEntry): Promise<void> {
  const existing = await loadTransferHistory();
  const filtered = existing.filter((e) => e.localId !== entry.localId);
  const next = [entry, ...filtered].slice(0, MAX_HISTORY_ITEMS);
  const api = getBrowserRuntime();
  await api.storageSet({ [HISTORY_KEY]: next });
}

export async function loadPendingPrompts(): Promise<PendingPromptDownload[]> {
  const api = getBrowserRuntime();
  const data = await api.storageGet<Record<string, unknown>>([PENDING_PROMPT_KEY]);
  const list = data[PENDING_PROMPT_KEY];
  return Array.isArray(list) ? (list as PendingPromptDownload[]) : [];
}

export async function savePendingPrompts(items: PendingPromptDownload[]): Promise<void> {
  const api = getBrowserRuntime();
  await api.storageSet({ [PENDING_PROMPT_KEY]: items.slice(0, 20) });
}
