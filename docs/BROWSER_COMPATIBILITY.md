# Browser Compatibility Matrix

| Browser | Manifest / Build | Interception Mechanism | Native Messaging Registration | Status |
| :--- | :--- | :--- | :--- | :--- |
| **Google Chrome** | MV3 Service Worker (`dist/chrome`, `fluxdm-chrome.zip`) | `downloads.onCreated` + context menus + popup | `HKCU\Software\Google\Chrome\NativeMessagingHosts\com.fluxdm.native_host` | Built & unit-tested with WebExtension mock adapter; load unpacked or store package |
| **Microsoft Edge** | MV3 Service Worker (`dist/edge`, `fluxdm-edge.zip`) | `downloads.onCreated` + context menus + popup | `HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.fluxdm.native_host` | Built & unit-tested with WebExtension mock adapter; Edge Add-ons package prepared |
| **Brave Browser** | MV3 Service Worker (`dist/brave`, `fluxdm-brave.zip`) | `downloads.onCreated` + context menus + popup | `HKCU\Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\com.fluxdm.native_host` | Built & unit-tested; manual unpacked installation supported |
| **Mozilla Firefox** | MV2-compatible Background Script (`dist/firefox`, `fluxdm-firefox.xpi`) | `downloads.onCreated` + context menus + popup | `HKCU\Software\Mozilla\NativeMessagingHosts\com.fluxdm.native_host` | Built with `gecko.id: fluxdm@fluxdm.local` |
| **Safari** | Separate future implementation | N/A | N/A | Planned (not yet implemented) |

> **Note**: Automated tests verify TypeScript compilation, interception/fallback logic, and Native Messaging protocol framing against the Python host subprocess. Live browser store approval has not been requested or claimed.
