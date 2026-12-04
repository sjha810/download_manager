# FluxDM Installation Guide

## System Requirements

- **Operating System**: Windows 10 or Windows 11 (x64)
- **Desktop Runtime (from source)**: Python 3.12+ (tested on Python 3.14.7)
- **Extension Build (from source)**: Node.js 18+ and npm
- **Supported Browsers**: Google Chrome, Microsoft Edge, Mozilla Firefox, Brave Browser, and Chromium-based browsers

## Option 1: Installing via Windows Package / Installer

1. Build or obtain the Windows distribution (`installer/dist/FluxDM/` or `FluxDM-Setup-1.0.0.exe` compiled via Inno Setup 6).
2. Run the installer (`FluxDM-Setup-1.0.0.exe`) or launch `FluxDM.exe` directly from `installer/dist/FluxDM/`.
3. During Inno Setup installation, optionally choose:
   - Create Desktop Shortcut
   - Register Native Messaging for detected browsers (`Chrome`, `Edge`, `Brave`, `Firefox`)
4. On upgrade, existing user data in `%USERPROFILE%\.fluxdm\fluxdm.db` is preserved automatically.
5. On uninstall, you are prompted whether to keep or remove `%USERPROFILE%\.fluxdm`.

## Option 2: Running Desktop App from Source

```powershell
cd desktop
uv venv .venv --python 3.14
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

## Option 3: Installing the Browser Extension

### Pre-built Extension Packages

Run `npm run package` in `browser-extension/` (or use pre-built archives in `browser-extension/packages/`):

- **Chrome**: `browser-extension/dist/chrome` (unpacked) or `packages/fluxdm-chrome.zip`
- **Edge**: `browser-extension/dist/edge` or `packages/fluxdm-edge.zip`
- **Brave**: `browser-extension/dist/brave` or `packages/fluxdm-brave.zip`
- **Firefox**: `browser-extension/dist/firefox` or `packages/fluxdm-firefox.xpi`

### Loading Unpacked (Developer Mode)

1. **Chrome / Edge / Brave**:
   - Open `chrome://extensions` (or `edge://extensions`, `brave://extensions`).
   - Enable **Developer mode**.
   - Click **Load unpacked** and select `browser-extension/dist/<browser>`.
   - Copy the generated **Extension ID**.
2. **Firefox**:
   - Open `about:debugging#/runtime/this-firefox`.
   - Click **Load Temporary Add-on...** and select `browser-extension/dist/firefox/manifest.json`.
3. **Register & Pair**:
   - Open **FluxDM Desktop > Browser Integration**.
   - Paste your Chromium Extension ID (if using Chrome/Edge/Brave) and click **Install Integration**.
   - Copy the **Pairing Code**, open the extension popup, enter the code, and click **Pair**.
