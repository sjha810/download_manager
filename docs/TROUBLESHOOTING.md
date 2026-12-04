# FluxDM Troubleshooting Guide

## Browser Extension Shows "Application not running"
- Ensure `FluxDM.exe` (or `python main.py`) is running on the desktop.
- Open **FluxDM > Browser Integration > Run Diagnostics** and confirm the Local IPC Bridge is active on `127.0.0.1:<port>` and `%USERPROFILE%\.fluxdm\ipc_bridge.json` exists.

## Browser Extension Shows "Connection error" or "Native host not found"
- Open **FluxDM > Browser Integration**, select your browser, enter your Chromium Extension ID (if unpacked), and click **Install Integration**.
- Verify the Windows registry key `HKCU\Software\...\NativeMessagingHosts\com.fluxdm.native_host` points to an existing `.json` manifest whose `path` points to `fluxdm-native-host.exe` or `fluxdm-native-host.bat`.

## Browser Extension Shows "Not paired"
- Open **FluxDM > Browser Integration**, copy the active pairing code (`XXXX-XXXX`), open the extension popup, and click **Pair**.

## Resume Fails with "ETag changed" or "Last-Modified changed"
- The remote file on the server was modified since you paused the download. To prevent file corruption, FluxDM refuses to append incompatible bytes. Right-click the download and choose **Re-download** to fetch the updated file cleanly.

## Database Integrity Error
- Open **Settings > Advanced > Restore Database** to restore from a hot backup stored in `%USERPROFILE%\.fluxdm\backups`.
- Export diagnostics (`Settings > Advanced > Export Diagnostics ZIP`) to inspect sanitized rotating logs.
