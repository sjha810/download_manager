# FluxDM Testing & QA Guide

## Automated Test Suites

Run the full verification script from the repository root:

```powershell
.\scripts\run_all_tests.ps1
```

### 1. Desktop Suite (`desktop/tests/`)

- `test_domain_and_database.py`: State machine transitions, Alembic schema migrations, repository CRUD, SQLite backup/restore, and database corruption detection.
- `test_security_and_engine_units.py`: URL/SSRF validation, filename sanitization, Unicode & Content-Disposition parsing, path traversal prevention, duplicate policies, segment boundaries, `Content-Range` checks, retry backoff, and bandwidth limiter.
- `test_download_engine_integration.py`: Multi-segment download integrity against local HTTP server, fallback when server lacks range support, unknown file size streaming, redirects, transient retry + 404 failure, pause/resume, ETag change protection, and startup crash recovery.
- `test_queues_scheduler_categories_video.py`: Category auto-detection & custom rules, queue priority/ordering/concurrency, one-time/daily/window/battery-aware scheduler, non-DRM HLS download & DRM rejection, import/export, rename, trash/restore, and diagnostics export.
- `test_native_messaging_and_pairing.py`: 4-byte LE framing, envelope validation, PBKDF2 pairing/revocation, stdio Native Host -> LocalBridgeServer -> DownloadService E2E download, SSRF block from browser, and manifest generation.
- `test_e2e_and_security.py`: Real `native_host/host.py` subprocess E2E flow, LocalBridgeServer validation/403/404/400, bandwidth throttling, daily window scheduling, and 12 MB multi-segment SHA-256 integrity.
- `test_coverage_and_edge_cases.py`: HTTP status/exception mapping, HLS master playlist variant selection, offline Native Host handling, bridge 413/429 limits, and queue stop/pause/resume.
- `test_ui_smoke.py`: Headless-safe Tkinter `MainWindow` initialization, theme toggle, and clean shutdown.

```powershell
cd desktop
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\mypy.exe config domain infrastructure core modules services native_host app ui main.py
.\.venv\Scripts\python.exe -m pytest --cov --cov-report=term-missing
```

### 2. Browser Extension Suite (`browser-extension/tests/`)

```powershell
cd browser-extension
npm run typecheck
npm test
npm run package
```
