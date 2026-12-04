# FluxDM User Guide

## Main Dashboard

- **Sidebar Navigation**: Filter downloads by `All Downloads`, `Downloading`, `Queued`, `Completed`, `Paused`, `Failed`, `Scheduled`, `Video Downloads`, or `Trash`.
- **Top Toolbar & Shortcuts**:
  - `Ctrl+N`: Add a new download URL (or click **+ Add URL** / **Video / HLS**).
  - **Site Grabber**: Scan any webpage URL, filter discovered links by keyword/category, and queue selections.
  - **X-Ray ZIP**: Peek inside remote `.zip` archives via HTTP Range without full download, inspect Zip-Slip/zip-bomb risks, and selectively extract single files with CRC-32 verification.
  - `Ctrl+F`: Focus global search bar.
  - `Ctrl+A`: Select all visible downloads.
  - `Delete`: Move selected or permanently delete downloads (with confirmation).
  - **Pause All / Resume All**, **Retry Failed**, **Import / Export** (`.txt` or `.json`), **Clip Watch**, **Inspector**, **Theme** (Dark / Light), and **Settings**.
- **Add Download & Smart Verification**:
  - **Inspect URL**: Runs pre-flight header inspection plus 64-byte magic-byte binary forensics to flag double extensions or executable spoofing (`SAFE`, `CAUTION`, `HIGH_RISK`).
  - **Mirror Race**: Benchmark multiple CDN mirrors concurrently for TTFB & burst speed while rejecting poisoned or mismatched files.
  - **Find .sha256**: Auto-discover and bind expected digests from origin sidecar files (`.sha256`, `SHA256SUMS`, `.md5`).
- **Right-Click Context Menu & Inspector**: Open File, Open Containing Folder, Resume, Pause, Re-download, Inspect Details & Checksum, Extract ZIP Archive, Hot-Swap Source URL (Resume)..., Set Item Speed Limit..., Flight Recorder & Diagnosis..., Rename, Copy URL, Copy File Path, Move to Trash / Restore, Delete Permanently.

## Auto-Pilot Rules & Telemetry

- Open **Auto-Pilot Rules** from the sidebar to define IF/THEN automation rules matching domain, extension, or filename to assign queues, boost priority, cap speed, auto-extract `.zip` files safely, or quarantine-pause untrusted transfers.
- Open **Flight Log** in the Inspector (or **Flight Recorder & Diagnosis...** on any row) to review per-download events, peak speed, automated bottleneck diagnosis, and export a JSON report.

## Queues & Scheduler

- Open **Queues & Scheduler** from the sidebar to create custom queues, adjust concurrency, reorder items (`Move Up` / `Move Down`), or review scheduled downloads (`Once`, `Daily`, `Weekly`, or `Daily Window`).
- Enable battery-aware pausing in **Settings > Network** to automatically pause active downloads when unplugged below 20% battery.

## Browser Integration

- Open **Browser Integration** from the sidebar to detect installed browsers, register Native Messaging, generate pairing codes, revoke access, or inspect browser transfer history.
