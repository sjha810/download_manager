import { beforeEach, describe, expect, it } from "vitest";
import {
  BrowserAdapter,
  createWebExtensionAdapterForTesting,
  setBrowserRuntimeForTesting,
} from "../src/adapters/browserAdapter";
import {
  handleBrowserDownloadCreated,
  handoffToDesktop,
  resolvePendingPrompt,
} from "../src/background/interception";
import { classifyMediaUrl } from "../src/background/mediaDetector";
import { NativeClient } from "../src/communication/nativeClient";
import {
  extractUrlsFromText,
  isDownloadEligible,
  isSupportedHttpUrl,
  isVirusOrMalwareUrl,
} from "../src/security/validators";
import {
  loadPendingPrompts,
  loadSettings,
  loadTransferHistory,
  saveSettings,
} from "../src/shared/storage";
import { DEFAULT_EXTENSION_SETTINGS, ProtocolRequest } from "../src/shared/types";

class MockBrowserAdapter implements BrowserAdapter {
  target: "chrome" = "chrome";
  isFirefox = false;
  storage: Record<string, unknown> = {};
  cancelledIds: number[] = [];
  startedDownloads: Array<{ url: string; filename?: string }> = [];
  notifications: Array<{ title: string; message: string }> = [];
  badge = "";
  popupOpenedCount = 0;
  nativeResponder: (req: ProtocolRequest) => Record<string, unknown> = () => ({
    version: "1.0",
    request_id: "1",
    type: "ping",
    ok: true,
    data: { app_running: true, paired: true },
  });

  getExtensionId(): string {
    return "test-extension-id";
  }

  async storageGet<T extends Record<string, unknown>>(keys: string[]): Promise<T> {
    const out: Record<string, unknown> = {};
    for (const k of keys) out[k] = this.storage[k];
    return out as T;
  }

  async storageSet(items: Record<string, unknown>): Promise<void> {
    Object.assign(this.storage, items);
  }

  async sendNativeMessage<TResp = Record<string, unknown>>(
    _hostName: string,
    message: object
  ): Promise<TResp> {
    return this.nativeResponder(message as ProtocolRequest) as TResp;
  }

  async createNotification(_id: string, title: string, message: string): Promise<void> {
    this.notifications.push({ title, message });
  }

  async cancelBrowserDownload(downloadId: number): Promise<void> {
    this.cancelledIds.push(downloadId);
  }

  async startBrowserDownload(url: string, filename?: string): Promise<number> {
    this.startedDownloads.push({ url, filename });
    return this.startedDownloads.length;
  }

  async createContextMenu(): Promise<void> {}
  async removeAllContextMenus(): Promise<void> {}
  async openOptionsPage(): Promise<void> {}
  async setBadgeText(text: string): Promise<void> {
    this.badge = text;
  }
  async openPromptPopup(): Promise<void> {
    this.popupOpenedCount += 1;
  }
  async grabActiveTabLinks(): Promise<string[]> {
    return ["https://example.com/grabbed-1.zip", "https://example.com/grabbed-2.mp4"];
  }
}

describe("FluxDM Browser Extension Core", () => {
  let adapter: MockBrowserAdapter;
  let client: NativeClient;

  beforeEach(() => {
    adapter = new MockBrowserAdapter();
    setBrowserRuntimeForTesting(adapter);
    client = new NativeClient();
  });

  it("validates eligible URLs, extension filters, domain exclusions, and size bounds", () => {
    const settings = {
      ...DEFAULT_EXTENSION_SETTINGS,
      excludedDomains: ["internal.corp"],
      minFileSizeBytes: 1024,
      maxFileSizeBytes: 10_000_000,
    };
    expect(
      isDownloadEligible({ url: "https://cdn.example.com/app.zip", fileSize: 5000 }, settings)
    ).toBe(true);
    expect(
      isDownloadEligible({ url: "https://internal.corp/app.zip", fileSize: 5000 }, settings)
    ).toBe(false);
    expect(
      isDownloadEligible({ url: "https://cdn.example.com/app.zip", fileSize: 200 }, settings)
    ).toBe(false);
    expect(
      isDownloadEligible({ url: "javascript:alert(1)" }, settings)
    ).toBe(false);
  });

  it("pairs and distinguishes connected vs not_paired vs app_not_running states", async () => {
    // Initially not paired
    adapter.nativeResponder = (req) => {
      if (req.type === "ping") {
        return {
          version: "1.0",
          request_id: req.request_id,
          type: "ping",
          ok: true,
          data: { app_running: true, paired: req.auth_token === "tok-123" },
        };
      }
      if (req.type === "pair_request") {
        return { version: "1.0", request_id: req.request_id, type: "pair_request", ok: true, data: { auth_token: "tok-123" } };
      }
      if (req.type === "get_status") {
        return {
          version: "1.0",
          request_id: req.request_id,
          type: "get_status",
          ok: true,
          data: { statistics: { active: 1 }, recent: [] },
        };
      }
      return { version: "1.0", request_id: req.request_id, type: req.type, ok: false, data: {} };
    };

    expect((await client.checkConnection()).state).toBe("not_paired");
    const pairResp = await client.pair("ABCD-1234");
    expect(pairResp.ok).toBe(true);
    expect((await client.checkConnection()).state).toBe("connected");

    adapter.nativeResponder = (req) => ({
      version: "1.0",
      request_id: req.request_id,
      type: req.type,
      ok: true,
      data: { app_running: false, paired: false },
    });
    expect((await client.checkConnection()).state).toBe("app_not_running");
  });

  it("transfers automatic downloads and preserves browser download when desktop fails", async () => {
    await saveSettings({ interceptionMode: "automatic", autoInterceptEnabled: true });

    // Case 1: Desktop accepts -> browser download cancelled
    adapter.nativeResponder = (req) => ({
      version: "1.0",
      request_id: req.request_id,
      type: req.type,
      ok: true,
      data: { transfer_id: 1, download_id: 10, filename: "archive.zip", status: "queued" },
    });
    const res1 = await handleBrowserDownloadCreated(
      { id: 77, url: "https://example.com/archive.zip", filename: "archive.zip" },
      client
    );
    expect(res1).toBe("transferred");
    expect(adapter.cancelledIds).toContain(77);

    // Case 2: Desktop rejects -> browser download MUST NOT be cancelled (preserved!)
    adapter.nativeResponder = (req) => ({
      version: "1.0",
      request_id: req.request_id,
      type: req.type,
      ok: false,
      data: {},
      error: { code: "app_not_running", message: "Desktop offline" },
    });
    const res2 = await handleBrowserDownloadCreated(
      { id: 88, url: "https://example.com/setup.exe", filename: "setup.exe" },
      client
    );
    expect(res2).toBe("fallback");
    expect(adapter.cancelledIds).not.toContain(88);
    const history = await loadTransferHistory();
    expect(history[0]?.transferStatus).toBe("fallback_browser");
  });

  it("handles Ask Every Time mode with safe fallback when handoff fails", async () => {
    await saveSettings({ interceptionMode: "ask", autoInterceptEnabled: true });
    const outcome = await handleBrowserDownloadCreated(
      { id: 99, url: "https://example.com/movie.mp4", filename: "movie.mp4" },
      client
    );
    expect(outcome).toBe("prompted");
    expect(adapter.cancelledIds).toContain(99);
    expect(adapter.popupOpenedCount).toBe(1);
    const prompts = await loadPendingPrompts();
    expect(prompts.length).toBe(1);

    // Fail handoff -> restores browser download cleanly
    adapter.nativeResponder = (req) => ({
      version: "1.0",
      request_id: req.request_id,
      type: req.type,
      ok: false,
      data: {},
      error: { code: "app_not_running", message: "Offline" },
    });
    const ok = await resolvePendingPrompt(prompts[0]!.promptId, "desktop", client);
    expect(ok).toBe(false);
    expect(adapter.startedDownloads.length).toBe(1);
    expect(adapter.startedDownloads[0]?.url).toBe("https://example.com/movie.mp4");
  });

  it("ignores downloads in Manual mode and classifies supported media URLs", async () => {
    await saveSettings({ interceptionMode: "manual" });
    const outcome = await handleBrowserDownloadCreated(
      { id: 55, url: "https://example.com/report.pdf" },
      client
    );
    expect(outcome).toBe("ignored");
    expect(classifyMediaUrl("https://cdn.example.com/video.mp4")).toBe("video");
    expect(classifyMediaUrl("https://cdn.example.com/stream.m3u8?token=x")).toBe("hls");
    expect(classifyMediaUrl("https://cdn.example.com/track.mp3")).toBe("audio");
    expect(classifyMediaUrl("https://cdn.example.com/index.html")).toBeNull();
  });

  it("records transfer history on manual handoff", async () => {
    adapter.nativeResponder = (req) => ({
      version: "1.0",
      request_id: req.request_id,
      type: req.type,
      ok: true,
      data: { transfer_id: 5, download_id: 22, filename: "manual.zip", status: "queued" },
    });
    const res = await handoffToDesktop({ url: "https://example.com/manual.zip" }, client);
    expect(res.accepted).toBe(true);
    expect(res.entry.downloadId).toBe(22);
  });

  it("resolves extension notification icon via runtime.getURL and consumes runtime.lastError", async () => {
    let lastErrorReads = 0;
    let capturedIconUrl = "";
    const g = globalThis as unknown as { chrome?: unknown };
    const prevChrome = g.chrome;
    g.chrome = {
      runtime: {
        id: "test-ext-id",
        getURL: (path: string) => `chrome-extension://test-ext-id/${path}`,
        get lastError() {
          lastErrorReads += 1;
          return { message: "Simulated error" };
        },
      },
      notifications: {
        create: (
          _id: string,
          opts: { iconUrl: string },
          cb: (notificationId: string) => void
        ) => {
          capturedIconUrl = opts.iconUrl;
          cb("notif-1");
        },
      },
    };
    try {
      const webAdapter = createWebExtensionAdapterForTesting("chrome");
      await webAdapter.createNotification("notif-1", "FluxDM", "Queued");
      expect(capturedIconUrl).toBe("chrome-extension://test-ext-id/assets/icon-128.png");
      expect(lastErrorReads).toBe(1);
    } finally {
      g.chrome = prevChrome;
    }
  });

  it("extracts unique URLs and forwards probe_url and set_speed_limit", async () => {
    const urls = extractUrlsFromText(
      "Files:\nhttps://example.com/a.zip, https://example.com/b.iso)\nhttps://example.com/a.zip"
    );
    expect(urls).toEqual(["https://example.com/a.zip", "https://example.com/b.iso"]);

    const seenTypes: string[] = [];
    adapter.nativeResponder = (req) => {
      seenTypes.push(req.type);
      if (req.type === "probe_url") {
        return {
          version: "1.0",
          request_id: req.request_id,
          type: "probe_url",
          ok: true,
          data: {
            final_url: "https://example.com/a.zip",
            filename: "a.zip",
            file_size: 4096,
            content_type: "application/zip",
            accept_ranges: true,
            category: "Archives",
          },
        };
      }
      return {
        version: "1.0",
        request_id: req.request_id,
        type: req.type,
        ok: true,
        data: { global_bandwidth_limit_kbps: 1024 },
      };
    };

    const probe = await client.probeUrl("https://example.com/a.zip");
    expect(probe.ok).toBe(true);
    expect(probe.data.filename).toBe("a.zip");

    const spd = await client.setSpeedLimit(1024);
    expect(spd.ok).toBe(true);
    expect(spd.data.global_bandwidth_limit_kbps).toBe(1024);
    expect(seenTypes).toEqual(["probe_url", "set_speed_limit"]);
  });

  it("accepts universal FTP/FTPS/HTTP/HTTPS links while rejecting virus links", () => {
    expect(isSupportedHttpUrl("https://cdn.example.com/archive.zip")).toBe(true);
    expect(isSupportedHttpUrl("ftp://mirror.example.com/ubuntu.iso")).toBe(true);
    expect(isSupportedHttpUrl("ftps://secure.example.com/backup.tar.gz")).toBe(true);

    expect(isVirusOrMalwareUrl("https://secure.eicar.org/eicar.com.txt")).toBe(true);
    expect(isVirusOrMalwareUrl("https://cdn.example.com/invoice.pdf.exe")).toBe(true);
    expect(isVirusOrMalwareUrl("https://cdn.example.com/payload.scr")).toBe(true);
    expect(isSupportedHttpUrl("https://cdn.example.com/invoice.pdf.exe")).toBe(false);
    expect(isSupportedHttpUrl("javascript:alert(1)")).toBe(false);
  });

  it("intercepts dynamic web-button downloads resolved via finalUrl, filename, or MIME type", async () => {
    await saveSettings({ interceptionMode: "automatic", autoInterceptEnabled: true });

    let capturedUrl = "";
    adapter.nativeResponder = (req) => {
      if (req.type === "add_download") {
        capturedUrl = String((req.payload as { url?: string }).url ?? "");
      }
      return {
        version: "1.0",
        request_id: req.request_id,
        type: req.type,
        ok: true,
        data: { transfer_id: 9, download_id: 42, filename: "release.exe", status: "queued" },
      };
    };

    // Dynamic URL with no extension in URL, resolved by finalUrl + filename / mime
    const res = await handleBrowserDownloadCreated(
      {
        id: 101,
        url: "https://site.example.com/download?id=999",
        finalUrl: "https://cdn.example.com/files/download?token=xyz",
        filename: "release.exe",
        mime: "application/x-msdownload",
      },
      client
    );
    expect(res).toBe("transferred");
    expect(capturedUrl).toBe("https://cdn.example.com/files/download?token=xyz");
    expect(adapter.cancelledIds).toContain(101);

    // Generic application/octet-stream without extension in URL or filename
    expect(
      isDownloadEligible(
        {
          url: "https://api.example.com/export?item=7",
          mimeType: "application/octet-stream",
          fromBrowserDownload: true,
        },
        DEFAULT_EXTENSION_SETTINGS
      )
    ).toBe(true);
  });

  it("defaults to automatic interception and migrates legacy ask default once", async () => {
    expect(DEFAULT_EXTENSION_SETTINGS.interceptionMode).toBe("automatic");
    adapter.storage["fluxdm_settings"] = { interceptionMode: "ask", autoInterceptEnabled: true };
    const migrated = await loadSettings();
    expect(migrated.interceptionMode).toBe("automatic");

    await saveSettings({ interceptionMode: "ask" });
    const explicit = await loadSettings();
    expect(explicit.interceptionMode).toBe("ask");
  });

  it("auto-pairs with desktop automatically before checkConnection and add_download", async () => {
    const reqLog: string[] = [];
    adapter.nativeResponder = (req) => {
      reqLog.push(req.type);
      if (req.type === "ping") {
        return {
          version: "1.0",
          request_id: req.request_id,
          type: "ping",
          ok: true,
          data: { app_running: true, paired: false, auto_pair: true },
        };
      }
      if (req.type === "pair_request" && (req.payload as { auto_pair?: boolean }).auto_pair) {
        return {
          version: "1.0",
          request_id: req.request_id,
          type: "pair_request",
          ok: true,
          data: { auth_token: "auto-tok-999", auto_paired: true },
        };
      }
      if (req.type === "add_download" && req.auth_token === "auto-tok-999") {
        return {
          version: "1.0",
          request_id: req.request_id,
          type: "add_download",
          ok: true,
          data: { transfer_id: 12, download_id: 77, filename: "auto.zip", status: "queued" },
        };
      }
      if (req.type === "get_status" && req.auth_token === "auto-tok-999") {
        return {
          version: "1.0",
          request_id: req.request_id,
          type: "get_status",
          ok: true,
          data: { statistics: { active: 1 }, recent: [] },
        };
      }
      return {
        version: "1.0",
        request_id: req.request_id,
        type: req.type,
        ok: false,
        data: {},
        error: { code: "not_paired", message: "Not paired" },
      };
    };

    // First-ever download click succeeds without manually pairing first
    const dlRes = await handoffToDesktop({ url: "https://example.com/auto.zip" }, client);
    expect(dlRes.accepted).toBe(true);
    expect(reqLog).toEqual(["add_download", "ping", "pair_request", "add_download"]);

    // Subsequent checkConnection uses fast 1-call get_status path
    reqLog.length = 0;
    const status = await client.checkConnection();
    expect(status.state).toBe("connected");
    expect(reqLog).toEqual(["get_status"]);
  });
});
