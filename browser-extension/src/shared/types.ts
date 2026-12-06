/**
 * Shared protocol, settings, and state models for FluxDM Browser Extension.
 */

export type BrowserTarget = "chrome" | "edge" | "firefox" | "brave" | "chromium";

export type InterceptionMode = "manual" | "ask" | "automatic";

export type ConnectionState =
  | "connected"
  | "app_not_running"
  | "not_paired"
  | "connection_error";

export type ProtocolMessageType =
  | "ping"
  | "pair_request"
  | "get_status"
  | "add_download"
  | "add_batch"
  | "pause_download"
  | "resume_download"
  | "retry_transfer"
  | "list_recent"
  | "open_desktop"
  | "probe_url"
  | "set_speed_limit";

export interface ProbeUrlResult {
  final_url: string;
  filename: string;
  file_size: number | null;
  content_type: string;
  accept_ranges: boolean;
  category: string;
  magic_type?: string;
  risk_level?: "SAFE" | "CAUTION" | "HIGH_RISK" | string;
  is_remote_zip?: boolean;
  warnings?: string[];
}

export interface ProtocolRequest<T = Record<string, unknown>> {
  version: "1.0";
  type: ProtocolMessageType;
  request_id: string;
  browser_name: BrowserTarget;
  auth_token?: string;
  payload: T;
}

export interface ProtocolResponse<T = Record<string, unknown>> {
  version: string;
  request_id: string;
  type: string;
  ok: boolean;
  data: T;
  error?: {
    code: string;
    message: string;
  };
}

export const CURRENT_SETTINGS_VERSION = 2;

export interface ExtensionSettings {
  settingsVersion?: number;
  interceptionMode: InterceptionMode;
  autoInterceptEnabled: boolean;
  extensionFilters: string[];
  excludedDomains: string[];
  minFileSizeBytes: number;
  maxFileSizeBytes: number;
  defaultCategory: string;
  defaultDestination: string;
  showContextMenus: boolean;
  notificationsEnabled: boolean;
  theme: "dark" | "light";
  useLocalApiFallback: boolean;
  localApiPort: number;
  sendReferer: boolean;
}

export const DEFAULT_EXTENSION_SETTINGS: ExtensionSettings = {
  settingsVersion: CURRENT_SETTINGS_VERSION,
  interceptionMode: "automatic",
  autoInterceptEnabled: true,
  extensionFilters: [
    ".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".xz", ".bz2", ".iso",
    ".exe", ".msi", ".dmg", ".deb", ".apk", ".appimage", ".pkg",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv", ".epub",
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".mp3", ".flac", ".m4a", ".wav", ".aac", ".ogg",
  ],
  excludedDomains: [],
  minFileSizeBytes: 0,
  maxFileSizeBytes: 0, // 0 = no upper limit
  defaultCategory: "Auto",
  defaultDestination: "",
  showContextMenus: true,
  notificationsEnabled: true,
  theme: "dark",
  useLocalApiFallback: false,
  localApiPort: 47832,
  sendReferer: true,
};

export interface AuthState {
  paired: boolean;
  authToken: string | null;
  browserName: BrowserTarget;
}

export interface TransferHistoryEntry {
  localId: string;
  transferId?: number;
  downloadId?: number;
  url: string;
  filename: string;
  sourcePage?: string;
  transferStatus: "pending" | "accepted" | "failed" | "fallback_browser";
  downloadStatus?: string;
  progress?: number;
  errorMessage?: string;
  createdAt: string;
}

export interface PendingPromptDownload {
  promptId: string;
  url: string;
  filename: string;
  mimeType?: string;
  fileSize?: number;
  referer?: string;
  sourcePage?: string;
  createdAt: number;
}

export interface DesktopDownloadSummary {
  id: number;
  filename: string;
  status: string;
  progress: number;
  file_size: number;
  downloaded_size: number;
  speed: number;
  category: string;
}
