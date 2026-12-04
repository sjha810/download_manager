# Native Messaging Architecture

FluxDM uses browser Native Messaging as its primary desktop-extension transport.

## Architecture

```mermaid
flowchart LR
    EXT["Browser Extension"] -->|"chrome.runtime.sendNativeMessage"| HOST["fluxdm-native-host.exe / host.py"]
    HOST -->|"4-byte LE + JSON (stdin/stdout)"| EXT
    HOST -->|"127.0.0.1 + X-FluxDM-Bridge secret"| BRIDGE["LocalBridgeServer (Desktop App)"]
    BRIDGE --> MGR["BrowserIntegrationManager"]
    MGR --> SVC["DownloadService"]
```

## Protocol Framing & Rules

- Every message on `stdin` and `stdout` is prefixed with a 4-byte native-endian unsigned integer length header (`struct.pack("=I", length)`), followed by UTF-8 JSON.
- Maximum message size is strictly capped at **1 MB** (`1,048,576` bytes).
- `host.py` never writes diagnostic logs to `stdout` (all logs go to `~/.fluxdm/logs/fluxdm.log` via rotating file handler).
- `host.py` never executes arbitrary shell commands; only allowlisted `protocol_v1.json` message types are accepted.

## Windows Registry Locations

- **Chrome**: `HKCU\Software\Google\Chrome\NativeMessagingHosts\com.fluxdm.native_host`
- **Edge**: `HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.fluxdm.native_host`
- **Brave**: `HKCU\Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\com.fluxdm.native_host`
- **Firefox**: `HKCU\Software\Mozilla\NativeMessagingHosts\com.fluxdm.native_host`
