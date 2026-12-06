import { BrowserTarget } from "../shared/types";

export interface BrowserAdapter {
  readonly target: BrowserTarget;
  readonly isFirefox: boolean;
  getExtensionId(): string;
  storageGet<T extends Record<string, unknown>>(keys: string[]): Promise<T>;
  storageSet(items: Record<string, unknown>): Promise<void>;
  sendNativeMessage<TResp = Record<string, unknown>>(
    hostName: string,
    message: object
  ): Promise<TResp>;
  createNotification(id: string, title: string, message: string): Promise<void>;
  cancelBrowserDownload(downloadId: number): Promise<void>;
  startBrowserDownload(url: string, filename?: string): Promise<number>;
  createContextMenu(props: chrome.contextMenus.CreateProperties): Promise<void>;
  removeAllContextMenus(): Promise<void>;
  openOptionsPage(): Promise<void>;
  setBadgeText(text: string): Promise<void>;
  openPromptPopup?(): Promise<void>;
  grabActiveTabLinks(): Promise<string[]>;
}

declare const browser: typeof chrome | undefined;

export function detectBrowserTarget(): BrowserTarget {
  const ua = typeof navigator !== "undefined" ? navigator.userAgent : "";
  if (/Firefox\//i.test(ua)) return "firefox";
  if (/Edg\//i.test(ua)) return "edge";
  if (
    typeof navigator !== "undefined" &&
    "brave" in (navigator as unknown as Record<string, unknown>)
  ) {
    return "brave";
  }
  return "chrome";
}

class WebExtensionAdapter implements BrowserAdapter {
  readonly target: BrowserTarget;
  readonly isFirefox: boolean;

  constructor(target?: BrowserTarget) {
    this.target = target ?? detectBrowserTarget();
    this.isFirefox = this.target === "firefox";
  }

  private get api(): typeof chrome {
    if (typeof browser !== "undefined") {
      return browser;
    }
    return chrome;
  }

  getExtensionId(): string {
    return this.api.runtime.id;
  }

  async storageGet<T extends Record<string, unknown>>(keys: string[]): Promise<T> {
    return new Promise<T>((resolve, reject) => {
      this.api.storage.local.get(keys, (res) => {
        const err = this.api.runtime.lastError;
        if (err) reject(new Error(err.message));
        else resolve(res as T);
      });
    });
  }

  async storageSet(items: Record<string, unknown>): Promise<void> {
    return new Promise<void>((resolve, reject) => {
      this.api.storage.local.set(items, () => {
        const err = this.api.runtime.lastError;
        if (err) reject(new Error(err.message));
        else resolve();
      });
    });
  }

  async sendNativeMessage<TResp = Record<string, unknown>>(
    hostName: string,
    message: Record<string, unknown> | object
  ): Promise<TResp> {
    return new Promise<TResp>((resolve, reject) => {
      this.api.runtime.sendNativeMessage(hostName, message, (resp) => {
        const err = this.api.runtime.lastError;
        if (err) {
          reject(new Error(err.message));
        } else {
          resolve(resp as TResp);
        }
      });
    });
  }

  async createNotification(id: string, title: string, message: string): Promise<void> {
    if (!this.api.notifications) return;
    const iconUrl = this.api.runtime?.getURL?.("assets/icon-128.png") ?? "assets/icon-128.png";
    return new Promise<void>((resolve) => {
      this.api.notifications.create(
        id,
        {
          type: "basic",
          iconUrl,
          title,
          message,
        },
        () => {
          void this.api.runtime.lastError;
          resolve();
        }
      );
    });
  }

  async cancelBrowserDownload(downloadId: number): Promise<void> {
    return new Promise<void>((resolve, reject) => {
      this.api.downloads.cancel(downloadId, () => {
        const err = this.api.runtime.lastError;
        if (err) reject(new Error(err.message));
        else resolve();
      });
    });
  }

  async startBrowserDownload(url: string, filename?: string): Promise<number> {
    return new Promise<number>((resolve, reject) => {
      this.api.downloads.download(
        filename ? { url, filename } : { url },
        (id) => {
          const err = this.api.runtime.lastError;
          if (err || typeof id !== "number") {
            reject(new Error(err?.message ?? "Failed to start browser download"));
          } else {
            resolve(id);
          }
        }
      );
    });
  }

  async createContextMenu(props: chrome.contextMenus.CreateProperties): Promise<void> {
    return new Promise<void>((resolve) => {
      this.api.contextMenus.create(props, () => {
        void this.api.runtime.lastError;
        resolve();
      });
    });
  }

  async removeAllContextMenus(): Promise<void> {
    return new Promise<void>((resolve) => {
      this.api.contextMenus.removeAll(() => {
        void this.api.runtime.lastError;
        resolve();
      });
    });
  }

  async openOptionsPage(): Promise<void> {
    return new Promise<void>((resolve) => {
      this.api.runtime.openOptionsPage(() => {
        void this.api.runtime.lastError;
        resolve();
      });
    });
  }

  async setBadgeText(text: string): Promise<void> {
    const actionApi = this.api.action ?? (this.api as unknown as { browserAction?: typeof chrome.action }).browserAction;
    if (!actionApi) return;
    await actionApi.setBadgeText({ text });
  }

  async openPromptPopup(): Promise<void> {
    const actionApi = this.api.action as
      | (typeof chrome.action & { openPopup?: () => Promise<void> })
      | undefined;
    if (actionApi?.openPopup) {
      try {
        await actionApi.openPopup();
        return;
      } catch {
        // Fallback to compact popup window if action.openPopup requires a focused gesture
      }
    }
    const windowsApi = (
      this.api as unknown as {
        windows?: {
          create: (
            createData: {
              url: string;
              type: "popup";
              width: number;
              height: number;
              focused: boolean;
            },
            cb?: () => void
          ) => void;
        };
      }
    ).windows;
    if (windowsApi?.create) {
      const popupUrl = this.api.runtime.getURL("popup/popup.html");
      await new Promise<void>((resolve) => {
        windowsApi.create(
          { url: popupUrl, type: "popup", width: 430, height: 580, focused: true },
          () => {
            void this.api.runtime.lastError;
            resolve();
          }
        );
      });
    }
  }

  async grabActiveTabLinks(): Promise<string[]> {
    const tabsApi = this.api.tabs;
    if (!tabsApi?.query) {
      throw new Error("Active tab access is unavailable in this browser context.");
    }
    const tabs = await new Promise<chrome.tabs.Tab[]>((resolve) => {
      tabsApi.query({ active: true, currentWindow: true }, (res) => {
        void this.api.runtime.lastError;
        resolve(res ?? []);
      });
    });
    const activeTab = tabs[0];
    if (!activeTab?.id) {
      throw new Error("No active browser tab found.");
    }
    const permApi = this.api.permissions;
    if (permApi?.contains && permApi?.request) {
      const hasScripting = await new Promise<boolean>((resolve) => {
        permApi.contains({ permissions: ["scripting"] }, (granted) => {
          void this.api.runtime.lastError;
          resolve(Boolean(granted));
        });
      });
      if (!hasScripting) {
        const granted = await new Promise<boolean>((resolve) => {
          permApi.request({ permissions: ["scripting"] }, (ok) => {
            void this.api.runtime.lastError;
            resolve(Boolean(ok));
          });
        });
        if (!granted) {
          throw new Error("Scripting permission is required to scan links on the active tab.");
        }
      }
    }
    const scriptingApi = this.api.scripting;
    if (!scriptingApi?.executeScript) {
      throw new Error("Page script execution is unavailable on this browser.");
    }
    const results = await scriptingApi.executeScript({
      target: { tabId: activeTab.id },
      func: () => {
        const found: string[] = [];
        const els = document.querySelectorAll("a[href], video[src], audio[src], source[src]");
        els.forEach((node) => {
          const href = (node as HTMLAnchorElement).href || (node as HTMLMediaElement).src || "";
          if (/^https?:\/\//i.test(href)) found.push(href);
        });
        return Array.from(new Set(found)).slice(0, 200);
      },
    });
    const first = results?.[0]?.result;
    return Array.isArray(first) ? first.filter((u): u is string => typeof u === "string") : [];
  }
}

let customRuntime: BrowserAdapter | null = null;

export function setBrowserRuntimeForTesting(adapter: BrowserAdapter | null): void {
  customRuntime = adapter;
}

export function createWebExtensionAdapterForTesting(target?: BrowserTarget): BrowserAdapter {
  return new WebExtensionAdapter(target);
}

export function getBrowserRuntime(): BrowserAdapter {
  if (customRuntime) return customRuntime;
  return new WebExtensionAdapter();
}
