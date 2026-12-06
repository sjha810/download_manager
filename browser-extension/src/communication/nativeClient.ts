import { getBrowserRuntime } from "../adapters/browserAdapter";
import { clearAuthState, loadAuthState, loadSettings, saveAuthState } from "../shared/storage";
import {
  ConnectionState,
  DesktopDownloadSummary,
  ProbeUrlResult,
  ProtocolMessageType,
  ProtocolRequest,
  ProtocolResponse,
} from "../shared/types";

export const NATIVE_HOST_NAME = "com.fluxdm.native_host";

function newRequestId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

export class NativeClient {
  private autoPairInFlight: Promise<ProtocolResponse<{ auth_token?: string }>> | null = null;

  private async dispatchRaw<TResp = Record<string, unknown>>(
    type: ProtocolMessageType,
    payload: Record<string, unknown> = {}
  ): Promise<ProtocolResponse<TResp>> {
    const api = getBrowserRuntime();
    const auth = await loadAuthState(api.target);
    const settings = await loadSettings();

    const request: ProtocolRequest = {
      version: "1.0",
      type,
      request_id: newRequestId(),
      browser_name: auth.browserName,
      auth_token: auth.authToken ?? undefined,
      payload,
    };

    try {
      const resp = await api.sendNativeMessage<ProtocolResponse<TResp>>(NATIVE_HOST_NAME, request);
      if (!resp || typeof resp !== "object") {
        throw new Error("Empty native messaging response");
      }
      if (!resp.ok && resp.error?.code === "not_paired") {
        await clearAuthState(api.target);
      }
      return resp;
    } catch (nativeErr) {
      if (settings.useLocalApiFallback) {
        return this.sendViaLocalApi<TResp>(request, settings.localApiPort);
      }
      const msg = nativeErr instanceof Error ? nativeErr.message : String(nativeErr);
      return {
        version: "1.0",
        request_id: request.request_id,
        type,
        ok: false,
        data: {} as TResp,
        error: {
          code: msg.toLowerCase().includes("not found") ? "host_not_registered" : "connection_error",
          message: msg,
        },
      };
    }
  }

  async send<TResp = Record<string, unknown>>(
    type: ProtocolMessageType,
    payload: Record<string, unknown> = {}
  ): Promise<ProtocolResponse<TResp>> {
    const resp = await this.dispatchRaw<TResp>(type, payload);
    if (!resp.ok && resp.error?.code === "not_paired" && type !== "ping" && type !== "pair_request") {
      const ping = await this.dispatchRaw<{ app_running?: boolean; auto_pair?: boolean }>("ping");
      if (ping.ok && ping.data.app_running && ping.data.auto_pair) {
        const paired = await this.autoPair();
        if (paired.ok) {
          return this.dispatchRaw<TResp>(type, payload);
        }
      }
    }
    return resp;
  }

  private async sendViaLocalApi<TResp>(
    request: ProtocolRequest,
    port: number
  ): Promise<ProtocolResponse<TResp>> {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/v1/message`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(request),
      });
      return (await res.json()) as ProtocolResponse<TResp>;
    } catch (err) {
      return {
        version: "1.0",
        request_id: request.request_id,
        type: request.type,
        ok: false,
        data: {} as TResp,
        error: {
          code: "app_not_running",
          message: err instanceof Error ? err.message : "Localhost bridge unreachable",
        },
      };
    }
  }

  async autoPair(): Promise<ProtocolResponse<{ auth_token?: string }>> {
    if (this.autoPairInFlight) {
      return this.autoPairInFlight;
    }
    this.autoPairInFlight = (async () => {
      const api = getBrowserRuntime();
      const resp = await this.dispatchRaw<{ auth_token?: string }>("pair_request", {
        auto_pair: true,
        extension_id: api.getExtensionId(),
        extension_version: "1.0.0",
      });
      if (resp.ok && resp.data.auth_token) {
        await saveAuthState({
          paired: true,
          authToken: resp.data.auth_token,
          browserName: api.target,
        });
      }
      return resp;
    })();
    try {
      return await this.autoPairInFlight;
    } finally {
      this.autoPairInFlight = null;
    }
  }

  async checkConnection(): Promise<{
    state: ConnectionState;
    errorMessage?: string;
    recent?: DesktopDownloadSummary[];
    statistics?: Record<string, number>;
    globalBandwidthLimitKbps?: number;
  }> {
    const api = getBrowserRuntime();
    const auth = await loadAuthState(api.target);

    // Fast path: when already paired, query get_status directly (1 host spawn instead of 2)
    if (auth.paired && auth.authToken) {
      const status = await this.dispatchRaw<{
        app_running?: boolean;
        statistics?: Record<string, number>;
        recent?: DesktopDownloadSummary[];
        global_bandwidth_limit_kbps?: number;
      }>("get_status");

      if (status.ok) {
        if (status.data.app_running === false) {
          return { state: "app_not_running" };
        }
        return {
          state: "connected",
          statistics: status.data.statistics,
          recent: status.data.recent,
          globalBandwidthLimitKbps: status.data.global_bandwidth_limit_kbps,
        };
      }
      if (status.error?.code !== "not_paired") {
        return {
          state: status.error?.code === "app_not_running" ? "app_not_running" : "connection_error",
          errorMessage: status.error?.message,
        };
      }
    }

    const ping = await this.dispatchRaw<{
      app_running?: boolean;
      paired?: boolean;
      auto_pair?: boolean;
    }>("ping");

    if (!ping.ok) {
      return {
        state: ping.error?.code === "app_not_running" ? "app_not_running" : "connection_error",
        errorMessage: ping.error?.message,
      };
    }

    if (!ping.data.app_running) {
      return { state: "app_not_running" };
    }

    const updatedAuth = await loadAuthState(api.target);
    if (!updatedAuth.paired || !ping.data.paired) {
      if (ping.data.auto_pair) {
        const auto = await this.autoPair();
        if (!auto.ok) {
          return { state: "not_paired" };
        }
      } else {
        return { state: "not_paired" };
      }
    }

    const status = await this.dispatchRaw<{
      statistics?: Record<string, number>;
      recent?: DesktopDownloadSummary[];
      global_bandwidth_limit_kbps?: number;
    }>("get_status");

    if (!status.ok) {
      if (status.error?.code === "not_paired") {
        return { state: "not_paired" };
      }
      return { state: "connection_error", errorMessage: status.error?.message };
    }

    return {
      state: "connected",
      statistics: status.data.statistics,
      recent: status.data.recent,
      globalBandwidthLimitKbps: status.data.global_bandwidth_limit_kbps,
    };
  }

  async probeUrl(url: string): Promise<ProtocolResponse<ProbeUrlResult>> {
    return this.send<ProbeUrlResult>("probe_url", { url });
  }

  async setSpeedLimit(kbps: number): Promise<ProtocolResponse<{ global_bandwidth_limit_kbps?: number }>> {
    return this.send<{ global_bandwidth_limit_kbps?: number }>("set_speed_limit", {
      kbps: Math.max(0, Math.floor(kbps)),
    });
  }

  async pair(pairingCode: string): Promise<ProtocolResponse<{ auth_token?: string }>> {
    const api = getBrowserRuntime();
    const resp = await this.dispatchRaw<{ auth_token?: string }>("pair_request", {
      pairing_code: pairingCode.trim().toUpperCase(),
      extension_id: api.getExtensionId(),
      extension_version: "1.0.0",
    });

    if (resp.ok && resp.data.auth_token) {
      await saveAuthState({
        paired: true,
        authToken: resp.data.auth_token,
        browserName: api.target,
      });
    }
    return resp;
  }
}

export const nativeClient = new NativeClient();
