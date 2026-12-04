# FluxDM Build & Release Guide

## Build Steps

Run the automated Windows build script from the repository root:

```powershell
.\installer\scripts\build_windows.ps1
```

This script performs:

1. **Browser Extension Packaging**:
   - Runs `tsc --noEmit` and `vitest run`
   - Bundles Chrome, Edge, Brave (MV3 ESM) and Firefox (IIFE) builds into `browser-extension/dist/`
   - Creates distributable packages in `browser-extension/packages/`:
     - `fluxdm-chrome.zip`
     - `fluxdm-edge.zip`
     - `fluxdm-brave.zip`
     - `fluxdm-firefox.xpi`
2. **PyInstaller Windows Binaries**:
   - Uses `installer/windows/fluxdm.spec` to generate `installer/dist/FluxDM/`:
     - `FluxDM.exe` (windowed desktop application with icon, migrations, and assets)
     - `fluxdm-native-host.exe` (console stdio Native Messaging host)
3. **Inno Setup Windows Installer**:
   - If Inno Setup 6 (`ISCC.exe`) is installed, compiles `installer/inno_setup/fluxdm_setup.iss` into `installer/output/FluxDM-Setup-1.0.0.exe`.
   - Note: Store submissions (Chrome Web Store, Edge Add-ons, Firefox Add-ons) require uploading the respective packages and completing store review; do not claim store approval prior to review.
