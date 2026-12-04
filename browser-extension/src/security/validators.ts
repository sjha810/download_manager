import { ExtensionSettings } from "../shared/types";

const ALLOWED_PROTOCOLS = new Set(["http:", "https:"]);

export function isSupportedHttpUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    if (!ALLOWED_PROTOCOLS.has(parsed.protocol)) {
      return false;
    }
    if (!parsed.hostname || parsed.username || parsed.password) {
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
  const matches = text.match(/https?:\/\/[^\s<>"']+/gi) ?? [];
  for (const raw of matches) {
    const cleaned = raw.replace(/[.,;)\]}]+$/, "");
    if (!seen.has(cleaned) && isSupportedHttpUrl(cleaned)) {
      seen.add(cleaned);
      urls.push(cleaned);
    }
  }
  return urls;
}

export function extractExtensionFromUrlOrName(url: string, filename?: string): string {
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
  return check(target) || check(url);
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
    const ext = extractExtensionFromUrlOrName(params.url, params.filename);
    if (!ext) {
      return false;
    }
    const allowed = new Set(
      settings.extensionFilters.map((e) => {
        const clean = e.trim().toLowerCase();
        return clean.startsWith(".") ? clean : `.${clean}`;
      })
    );
    return allowed.has(ext);
  }

  return true;
}

export function sanitizeSuggestedFilename(name?: string): string | undefined {
  if (!name) return undefined;
  const leaf = name.replace(/\\/g, "/").split("/").pop() ?? "";
  const cleaned = leaf.replace(/[<>:"/\\|?*\x00-\x1f]/g, "_").trim();
  return cleaned || undefined;
}
