import { isSupportedHttpUrl } from "../security/validators";

export interface DetectedMediaItem {
  url: string;
  mediaKind: "video" | "audio" | "hls";
  detectedAt: number;
}

const MEDIA_EXT_RE = /\.(mp4|webm|m3u8|mp3|m4a|aac|ogg|opus|wav)(\?|#|$)/i;

export function classifyMediaUrl(rawUrl: string): "video" | "audio" | "hls" | null {
  if (!isSupportedHttpUrl(rawUrl)) return null;
  const match = MEDIA_EXT_RE.exec(rawUrl);
  if (!match) return null;
  const ext = (match[1] ?? "").toLowerCase();
  if (ext === "m3u8") return "hls";
  if (["mp3", "m4a", "aac", "ogg", "opus", "wav"].includes(ext)) return "audio";
  return "video";
}
