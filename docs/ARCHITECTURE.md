# FluxDM System Architecture

## 1. Architectural Overview

FluxDM follows a strict **layered modular architecture** so the HTTP download engine, persistence layer, scheduler, native messaging host, and Tkinter GUI evolve independently and remain fully testable without UI coupling.

```mermaid
flowchart TB
    subgraph Browser["Browser Ecosystem"]
        EXT["WebExtension (Chrome / Edge / Brave / Firefox)"]
    end

    subgraph IPC["Desktop-Browser IPC"]
        NM["Native Messaging Host (stdin/stdout 4-byte LE JSON)"]
        LAPI["Optional Localhost Pairing/Bridge (127.0.0.1 token-auth)"]
    end

    subgraph Desktop["FluxDM Desktop Application"]
        PRES["Presentation Layer (Tkinter + ttkbootstrap, Views, Widgets, Tray)"]
        APP["Application / Service Layer (DownloadService, QueueService, SchedulerService, BrowserService, SettingsService)"]
        MOD["Feature Modules (Categories, VideoDownload, BandwidthControl, BrowserIntegration)"]
        CORE["Background Engine (DownloadManager, DownloadEngine, SegmentManager, RetryManager)"]
        DOM["Domain Layer (Entities, State Machine, Value Objects, Configs)"]
        INFRA["Infrastructure Layer (SQLAlchemy Repos, HTTPX Client, Filesystem, Security, Logging, Notifications)"]
        DB[("SQLite + Alembic")]
    end

    EXT <-->|Native Messaging| NM
    EXT -.->|Optional Local API Fallback| LAPI
    NM --> APP
    LAPI --> APP
    PRES <-->|Thread-safe Queue + after()| APP
    APP --> MOD
    APP --> CORE
    CORE --> DOM
    APP --> DOM
    CORE --> INFRA
    APP --> INFRA
    INFRA --> DB
```

## 2. Layer Responsibilities & Dependency Rules

1. **Domain Layer (`desktop/domain/`)**: Pure Python dataclasses, enums (`DownloadStatus`, `SegmentStatus`, `TransferStatus`), state transition rules, and validation errors. Zero external I/O or UI dependencies.
2. **Infrastructure Layer (`desktop/infrastructure/`)**:
   - **Database**: SQLAlchemy 2.0 ORM models, session factory with WAL mode & foreign keys enabled, repository classes, backup/recovery, Alembic migrations.
   - **Network & Security**: URL/SSRF validator, filename sanitizer, path-traversal guard, HTTPX client factory with TLS certificate verification, proxy support, and token/header redaction.
   - **System**: Rotating logging (`logs/fluxdm.log`), disk-space checker, Windows startup/tray helpers, desktop notifications.
3. **Core Engine (`desktop/core/`)**:
   - Independent of Tkinter.
   - Manages concurrent downloads via `ThreadPoolExecutor`, segmented range transfers via `SegmentManager`, speed smoothing and token-bucket rate limiting via `BandwidthController`, retry classification via `RetryManager`, and atomic file assembly.
4. **Feature Modules (`desktop/modules/`)**:
   - `categories`: MIME + extension mapping, custom rules, automatic directory creation.
   - `video_download`: Metadata probing and HLS/MP4/WebM media extraction (strictly non-DRM, authorized streams only).
   - `bandwidth_control`: Global & per-download token-bucket throttlers.
   - `browser_integration`: Pairing token hashing (PBKDF2/HMAC-SHA256), native messaging manifest generator/installer, transfer tracking.
5. **Application / Service Layer (`desktop/services/`)**:
   - Coordinates domain rules, repositories, engine workers, queues, and scheduler.
   - Emits thread-safe UI snapshots/events consumed by the Presentation Layer.
6. **Presentation Layer (`desktop/ui/`)**:
   - Tkinter + `ttkbootstrap` views, custom speed graph canvas, sortable/filterable download table, dialogs, themes, and system tray integration.
   - **Strict Rule**: No blocking network or disk I/O ever runs on the Tkinter main thread; background events are marshaled via `queue.Queue` polled by `widget.after()`.

## 3. Download State Machine

```mermaid
stateDiagram-v2
    [*] --> QUEUED
    [*] --> SCHEDULED
    SCHEDULED --> QUEUED: Trigger time reached
    QUEUED --> PROBING: Worker acquired
    PROBING --> DOWNLOADING: Metadata & range check OK
    PROBING --> FAILED: Permanent error / Security block
    DOWNLOADING --> PAUSED: User pause / Battery / Schedule window end
    DOWNLOADING --> MERGING: All segments complete
    DOWNLOADING --> RETRYING: Transient error
    RETRYING --> DOWNLOADING: Backoff elapsed
    RETRYING --> FAILED: Max retries exhausted
    PAUSED --> QUEUED: User resume
    FAILED --> QUEUED: User retry / re-download
    MERGING --> COMPLETED: Integrity & file move verified
    MERGING --> FAILED: Segment verification error
    COMPLETED --> TRASHED: Move to trash
    PAUSED --> TRASHED: Move to trash
    FAILED --> TRASHED: Move to trash
    QUEUED --> TRASHED: Move to trash
    TRASHED --> QUEUED: Restore
```

## 4. Threading & Concurrency Model

- **Tkinter Main Thread**: Renders UI, processes user clicks/shortcuts, drains a bounded UI event queue every 100 ms via `after()`.
- **Engine Coordinator Thread / Pool**: Manages up to `max_concurrent_downloads` active `DownloadWorker` tasks.
- **Segment Worker Pool**: Each segmented download uses up to `max_segments` threads sharing a per-download bandwidth limiter and global bandwidth limiter.
- **Scheduler Thread**: Evaluates `DownloadSchedule` entries and daily windows every 5 seconds, respecting battery status via `psutil`.
- **SQLite Concurrency**: Configured with `WAL` journal mode, `busy_timeout=10000`, `PRAGMA foreign_keys=ON`, and throttled progress flushes (every >=500 ms or state transition) to avoid write contention.
