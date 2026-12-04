# FluxDM — Universal Desktop Download Manager & Browser Extension

FluxDM is a production-grade, modular Windows desktop download manager paired with a cross-browser WebExtensions companion (Chrome, Edge, Brave, Firefox) connected over a versioned Native Messaging protocol.

## Key Capabilities

- **Multi-Connection Segmented Engine**: Concurrent HTTP/HTTPS range downloads with dynamic fallback to single-stream transfers, strict `Content-Range` verification, ETag/Last-Modified validation, and atomic segment merging.
- **Reliable Lifecycle & Recovery**: Persistent SQLite state via SQLAlchemy and Alembic migrations, pause/resume across restarts, exponential-backoff retries, and corrupted-segment protection.
- **Queues, Scheduler & Categories**: Priority queues, time-window and recurring schedules, battery-aware throttling/pausing, and automatic MIME/extension categorization.
- **Modern Desktop Interface**: Built with Tkinter and `ttkbootstrap` featuring dark/light themes, real-time speed graph, customizable download table, video download module, diagnostics export, and system tray integration.
- **Universal Browser Integration**: TypeScript WebExtension (MV3 for Chromium browsers, Firefox-compatible manifest) communicating with a Python Native Messaging host with explicit pairing, credential revocation, and safe fallback to native browser downloads.

## Monorepo Layout

```text
download-manager/
├── desktop/            # Python desktop app, engine, native host, migrations, tests
├── browser-extension/  # TypeScript WebExtension (Chrome, Edge, Brave, Firefox)
├── shared/             # Versioned protocol specification & JSON schemas
├── installer/          # PyInstaller specs, Inno Setup script, browser registration
├── docs/               # Full architecture, security, user, and release docs
└── scripts/            # Build, test, and validation automation scripts
```

## Quick Start

1. **Desktop Tests & App** (Python 3.12+):
   - Activate `desktop/.venv`
   - Run `pytest` inside `desktop/`
   - Launch `python main.py` inside `desktop/`
2. **Browser Extension**:
   - Run `npm install` and `npm run build` inside `browser-extension/`
   - Run `npm test` inside `browser-extension/`

See [INSTALLATION.md](docs/INSTALLATION.md), [ARCHITECTURE.md](docs/ARCHITECTURE.md), and [USER_GUIDE.md](docs/USER_GUIDE.md) for detailed instructions.
