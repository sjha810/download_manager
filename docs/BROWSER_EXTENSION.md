# FluxDM Browser Extension

The FluxDM extension (`browser-extension/`) is written in strict TypeScript using shared WebExtensions modules and browser-specific manifests.

## Interception Modes

1. **Manual Mode**: Never intercepts browser downloads automatically. Use the popup or right-click context menus (`Download with Desktop Manager`, `Download link with Desktop Manager`, `Download selected media`, `Download all supported links on page`, `Send current URL to Desktop Manager`).
2. **Ask Every Time**: Intercepts eligible downloads (matching extension filters, domain exclusions, and size bounds), queues a pending prompt badge in the popup, and lets the user choose **Send to FluxDM** or **Download in Browser**.
3. **Automatic Mode**: Automatically transfers eligible downloads to FluxDM Desktop. If desktop handoff fails (e.g., app not running or unpaired), the browser's native download is preserved (`fallback_browser`) and never silently discarded.

## Minimal Permissions

- `downloads`, `contextMenus`, `nativeMessaging`, `storage`, `notifications`, `activeTab`
- Optional permission `scripting` (Chromium) / `<all_urls>` (Firefox) used on-demand only when the user invokes **Download all supported links on page**.

## Popup & Options

- Popup displays live connection status (`Connected`, `Application not running`, `Not paired`, `Connection error`), inline pairing prompt, active/pending counts, quick URL + category + destination form, batch URL input, pause/resume controls, and retry buttons for failed transfers.
- Options page configures interception mode, extension filters, excluded domains, min/max file size, theme (`dark`/`light`), context menu visibility, and optional `127.0.0.1` fallback.
