# FluxDM Download Engine

The FluxDM download engine (`desktop/core/`) is completely independent of Tkinter and executes transfers through `ThreadPoolExecutor` workers using `httpx`.

## Download Lifecycle

```mermaid
sequenceDiagram
    participant Service as DownloadService
    participant Mgr as DownloadManager
    participant Eng as DownloadEngine
    participant Server as Remote HTTP/HTTPS Server
    participant Disk as Temp Segments & Target File

    Service->>Mgr: start_download(id)
    Mgr->>Eng: execute_download(id)
    Eng->>Server: HEAD (fallback GET Range: bytes=0-0)
    Server-->>Eng: Content-Length, Accept-Ranges, ETag, Last-Modified
    alt Supports Ranges & Size >= MinSegmentSize
        Eng->>Eng: compute_segments()
        par Segment Workers (up to max_segments)
            Eng->>Server: GET Range: bytes=start-end
            Server-->>Eng: 206 Partial Content + Content-Range
            Eng->>Eng: validate_range_response()
            Eng->>Disk: Write .part segment (throttled)
        end
        Eng->>Disk: merge_segments() -> atomic os.replace()
    else Single-Stream Fallback
        Eng->>Server: GET (with Range if resuming)
        Eng->>Disk: Stream chunks -> atomic os.replace()
    end
```

## Multi-Connection Segmentation & Safety

1. **No Range Assumptions**: Segmentation activates only when the server explicitly advertises `Accept-Ranges: bytes` (or returns valid `206` with `Content-Range`) and `file_size >= min_segment_size_bytes` (default 5 MB).
2. **Dynamic Fallback**: If a server returns HTTP `200` on a `Range` request, `UnsupportedRangeError` triggers an automatic single-stream fallback without corrupting partial files.
3. **Resume Validation**: Before resuming any paused or recovered download, `ETag`, `Last-Modified`, and `Content-Length` are checked against stored metadata. If the remote resource changed, `ResourceChangedError` halts resume to avoid file corruption.
4. **Atomic Merge**: Each segment writes to `dl_<id>_seg_<idx>.part`. Upon completion, `merge_segments()` verifies exact byte counts of all parts, streams them into `<target>.fluxmerge`, calls `fsync()`, and atomically replaces the target file via `os.replace()`.
5. **Bandwidth & Retry Control**:
   - Global and per-download `BandwidthLimiter` instances enforce KB/s limits using cooperative token buckets.
   - `RetryManager` classifies transient network/5xx/429 errors vs permanent 4xx/SSL/SSRF errors and applies exponential backoff with jitter.
