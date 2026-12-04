# FluxDM Database Schema

FluxDM uses SQLite (WAL mode, foreign keys enabled) managed through SQLAlchemy 2.0 ORM and Alembic migrations.

## Entity Relationship Diagram

```mermaid
erDiagram
    DownloadCategory ||--o{ Download : categorizes
    DownloadQueue ||--o{ Download : contains
    Download ||--o{ DownloadSegment : splits_into
    Download ||--o{ DownloadSchedule : scheduled_by
    BrowserIntegration ||--o{ BrowserTransfer : initiates
    Download ||--o{ BrowserTransfer : receives

    Download {
        int id PK
        string url
        string filename
        string save_path
        bigint file_size
        bigint downloaded_size
        float progress
        string status
        float speed
        int category_id FK
        int queue_id FK
        int queue_position
        int priority
        datetime created_at
        datetime updated_at
        datetime completed_at
        string etag
        string last_modified
        bool supports_resume
        bool supports_ranges
        string error_message
        string mime_type
        string referer
        int bandwidth_limit_kbps
        int retry_count
        bool is_video
    }

    DownloadSegment {
        int id PK
        int download_id FK
        int segment_index
        bigint start_byte
        bigint end_byte
        bigint downloaded_bytes
        string temporary_file
        string status
    }

    DownloadCategory {
        int id PK
        string name UK
        string destination_path
        text extensions
    }

    DownloadQueue {
        int id PK
        string name UK
        int priority
        bool is_active
        int max_concurrent
    }

    DownloadSchedule {
        int id PK
        int download_id FK
        datetime scheduled_time
        string recurrence
        string window_start
        string window_end
        bool enabled
        datetime last_run_at
    }

    BrowserIntegration {
        int id PK
        string browser_name UK
        string extension_id
        string token_hash
        string token_salt
        string connection_status
        datetime paired_at
        datetime last_connected_at
        bool enabled
    }

    BrowserTransfer {
        int id PK
        int browser_integration_id FK
        int download_id FK
        string requested_url
        string source_page
        string transfer_status
        string error_message
        datetime created_at
    }

    AppSettings {
        int id PK
        string setting_key UK
        text setting_value
    }
```

## Security & Reliability Design

- `BrowserIntegration` stores PBKDF2-HMAC-SHA256 salted hashes (`token_hash`, `token_salt`), never plaintext pairing tokens or browser passwords.
- `DownloadSegment` tracks byte ranges (`start_byte`, `end_byte`, `downloaded_bytes`) and temporary part paths so restarts resume deterministically.
- Indexes are created on `Download.status`, `Download.category_id`, `Download.queue_id`, `Download.created_at`, `DownloadSegment.download_id`, `DownloadSchedule.enabled`, and `BrowserTransfer.created_at`.
