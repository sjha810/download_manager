# Communication Protocol Specification (v1.0)

Schema definition: [protocol_v1.json](../shared/protocol/protocol_v1.json).

## Request Envelope

```json
{
  "version": "1.0",
  "type": "add_download",
  "request_id": "req-123",
  "browser_name": "chrome",
  "auth_token": "<paired-token>",
  "payload": {}
}
```

## Response Envelope

```json
{
  "version": "1.0",
  "request_id": "req-123",
  "type": "add_download",
  "ok": true,
  "data": {},
  "error": {
    "code": "optional_error_code",
    "message": "Human readable explanation"
  }
}
```

## Supported Message Types

| Type | Auth Required | Purpose |
| :--- | :--- | :--- |
| `ping` | No | Checks whether Desktop App is running and whether token is paired |
| `pair_request` | No | Exchanges one-time Desktop pairing code for a random auth token |
| `get_status` | Yes | Returns statistics and recent downloads |
| `add_download` | Yes | Validates metadata/URL and starts or queues a download |
| `add_batch` | Yes | Enqueues up to 100 validated URLs |
| `pause_download` | Yes | Pauses a running/queued desktop download |
| `resume_download` | Yes | Resumes a paused/failed desktop download |
| `retry_transfer` | Yes | Retries a previous browser transfer |
| `list_recent` | Yes | Lists recent downloads and browser transfers |
| `open_desktop` | Yes | Brings the Desktop main window to the foreground |
