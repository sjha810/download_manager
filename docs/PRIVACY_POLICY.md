# FluxDM Privacy Policy

**Effective Date**: December 3, 2026

FluxDM Desktop and the FluxDM Browser Extension operate **100% locally** on your device.

## Data Collected Locally

- **Download Metadata**: URLs you choose to download, filenames, destination paths, file sizes, and transfer status stored locally in SQLite (`%USERPROFILE%\.fluxdm\fluxdm.db`).
- **Browser Pairing Credentials**: Cryptographically random pairing tokens stored as salted PBKDF2-HMAC-SHA256 hashes in SQLite and in browser `storage.local`.
- **Logs**: Rotating operational logs stored locally in `%USERPROFILE%\.fluxdm\logs\` with automatic redaction of sensitive headers and URL query parameters (`token`, `auth`, `password`, `secret`, `key`).

## What FluxDM Never Does

- FluxDM does **not** transmit telemetry, analytics, browsing history, or download lists to any external server.
- FluxDM does **not** read or store browser passwords.
- FluxDM does **not** inject persistent tracking scripts into web pages.
- FluxDM only connects to the remote URLs you explicitly request to download.
