import { ExtensionSettings } from "../shared/types";

const ALLOWED_PROTOCOLS = new Set(["http:", "https:", "ftp:", "ftps:", "data:"]);
const HIGH_RISK_EXTS = new Set([".scr", ".pif", ".hta", ".vbs", ".vbe", ".jse", ".wsf", ".wsh", ".cpl", ".lnk"]);
const NON_EXEC_EXTS = new Set([".pdf", ".txt", ".md", ".doc", ".docx", ".jpg", ".jpeg", ".png", ".gif", ".zip", ".mp4"]);
const BINARY_EXTS = new Set([".exe", ".msi", ".dll", ".bat", ".cmd", ".ps1"]);

export function isVirusOrMalwareUrl(rawUrl: string): boolean {
  const lower = rawUrl.trim().toLowerCase();
  if (!lower) return false;
  if (lower.startsWith("javascript:") || lower.startsWith("vbscript:") || lower.startsWith("data:text/html")) {
    return true;
  }
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol === "data:") {
      return lower.includes("x-msdownload") || lower.includes("x-dosexec");
    }
    const host = parsed.hostname.toLowerCase();
    if (host.includes("eicar.org") || host.includes("malware.") || host.includes("ransomware.") || host.includes("trojan.")) {
      return true;
    }
    const leaf = decodeURIComponent(parsed.pathname).split("/").pop()?.toLowerCase() ?? "";
    if (leaf.includes("eicar")) return true;
    const ext = extractExtensionFromUrlOrName(rawUrl);
    if (HIGH_RISK_EXTS.has(ext)) return true;
    const parts = leaf.split(".");
    if (parts.length >= 3) {
      const prevExt = `.${parts[parts.length - 2]}`;
      if (NON_EXEC_EXTS.has(prevExt) && BINARY_EXTS.has(ext)) {
        return true;
      }
    }
  } catch {
    return true;
  }
  return false;
}

export function isSupportedHttpUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    if (!ALLOWED_PROTOCOLS.has(parsed.protocol)) {
      return false;
    }
    if (isVirusOrMalwareUrl(rawUrl)) {
      return false;
    }
    if (parsed.protocol === "data:") {
      return rawUrl.includes(",");
    }
    if (!parsed.hostname) {
      return false;
    }
    if ((parsed.protocol === "http:" || parsed.protocol === "https:") && (parsed.username || parsed.password)) {
      return false;
    }
    return true;
  } catch {
    return false;
  }
}

export function extractUrlsFromText(text: string): string[] {
  const seen = new Set<string>();
  const urls: string[] = [];
  const matches = text.match(/(?:https?|ftps?):\/\/[^\s<>"']+/gi) ?? [];
  for (const raw of matches) {
    const cleaned = raw.replace(/[.,;)\]}]+$/, "");
    if (!seen.has(cleaned) && isSupportedHttpUrl(cleaned)) {
      seen.add(cleaned);
      urls.push(cleaned);
    }
  }
  return urls;
}

const MIME_EXTENSION_MAP: Record<string, string> = {
  "application/zip": ".zip",
  "application/x-zip-compressed": ".zip",
  "application/x-rar-compressed": ".rar",
  "application/vnd.rar": ".rar",
  "application/x-7z-compressed": ".7z",
  "application/x-tar": ".tar",
  "application/gzip": ".gz",
  "application/x-gzip": ".gz",
  "application/x-iso9660-image": ".iso",
  "application/x-msdownload": ".exe",
  "application/vnd.microsoft.portable-executable": ".exe",
  "application/x-msi": ".msi",
  "application/x-apple-diskimage": ".dmg",
  "application/vnd.debian.binary-package": ".deb",
  "application/vnd.android.package-archive": ".apk",
  "application/pdf": ".pdf",
  "application/msword": ".doc",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
  "application/vnd.ms-excel": ".xls",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
  "video/mp4": ".mp4",
  "video/x-matroska": ".mkv",
  "video/webm": ".webm",
  "audio/mpeg": ".mp3",
  "audio/mp3": ".mp3",
  "audio/flac": ".flac",
  "audio/mp4": ".m4a",
  "application/octet-stream": ".bin",
  "binary/octet-stream": ".bin",
};

export function extractExtensionFromUrlOrName(
  url: string,
  filename?: string,
  mimeType?: string
): string {
  const target = (filename && filename.trim()) || "";
  const check = (candidate: string): string => {
    const clean = candidate.split("?")[0]?.split("#")[0] ?? "";
    const leaf = clean.split("/").pop() ?? "";
    const dotIdx = leaf.lastIndexOf(".");
    if (dotIdx > 0 && dotIdx < leaf.length - 1) {
      return leaf.slice(dotIdx).toLowerCase();
    }
    return "";
  };
  const fromNameOrUrl = check(target) || check(url);
  if (fromNameOrUrl) {
    return fromNameOrUrl;
  }
  const cleanMime = (mimeType ?? "").split(";")[0]?.trim().toLowerCase() ?? "";
  return MIME_EXTENSION_MAP[cleanMime] ?? "";
}

export function isDomainExcluded(rawUrl: string, excludedDomains: string[]): boolean {
  if (excludedDomains.length === 0) {
    return false;
  }
  try {
    const host = new URL(rawUrl).hostname.toLowerCase();
    return excludedDomains.some((rawPattern) => {
      const domain = rawPattern.trim().toLowerCase().replace(/^\*\./, "");
      if (!domain) return false;
      return host === domain || host.endsWith(`.${domain}`);
    });
  } catch {
    return true;
  }
}

export function isDownloadEligible(
  params: {
    url: string;
    filename?: string;
    fileSize?: number;
    mimeType?: string;
    fromBrowserDownload?: boolean;
  },
  settings: ExtensionSettings
): boolean {
  if (!isSupportedHttpUrl(params.url)) {
    return false;
  }
  if (isDomainExcluded(params.url, settings.excludedDomains)) {
    return false;
  }

  if (
    typeof params.fileSize === "number" &&
    params.fileSize > 0 &&
    settings.minFileSizeBytes > 0 &&
    params.fileSize < settings.minFileSizeBytes
  ) {
    return false;
  }

  if (
    typeof params.fileSize === "number" &&
    params.fileSize > 0 &&
    settings.maxFileSizeBytes > 0 &&
    params.fileSize > settings.maxFileSizeBytes
  ) {
    return false;
  }

  if (settings.extensionFilters.length > 0) {
    const allowed = new Set(
      settings.extensionFilters.map((e) => {
        const clean = e.trim().toLowerCase();
        return clean.startsWith(".") ? clean : `.${clean}`;
      })
    );
    if (allowed.has("*") || allowed.has(".*")) {
      return true;
    }
    const ext = extractExtensionFromUrlOrName(params.url, params.filename, params.mimeType);
    if (!ext) {
      return false;
    }
    if (allowed.has(ext)) {
      return true;
    }
    // Generic binary attachment from browser download pipeline (e.g. application/octet-stream)
    if (params.fromBrowserDownload && ext === ".bin") {
      return true;
    }
    return false;
  }

  return true;
}

export function sanitizeSuggestedFilename(name?: string): string | undefined {
  if (!name) return undefined;
  const leaf = name.replace(/\\/g, "/").split("/").pop() ?? "";
  const cleaned = leaf.replace(/[<>:"/\\|?*\x00-\x1f]/g, "_").trim();
  return cleaned || undefined;
}
