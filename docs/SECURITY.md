# FluxDM Security Architecture & Review

## Key Security Controls

1. **URL & SSRF Protection (`infrastructure/security.py`)**:
   - Strictly permits `http://` and `https://` schemes; rejects `file://`, `javascript:`, `ftp://`, and embedded `user:pass@` URLs.
   - Blocks loopback (`127.0.0.0/8`, `::1`), private RFC1918 (`10/8`, `172.16/12`, `192.168/16`), link-local (`169.254/16`), multicast, and `.local` targets—including DNS resolution checks and per-hop redirect validation (`open_redirected_stream`, `resolve_redirects_and_request`).
2. **TLS Verification**:
   - `verify_ssl=True` by default in `AppConfig` and `HttpClientConfig`.
3. **Filesystem & Filename Safety**:
   - `sanitize_filename()` strips traversal sequences, Windows reserved characters, and reserved device names (`CON`, `NUL`, `COM1`..`LPT9`) while preserving Unicode characters.
   - `validate_destination_path()` verifies resolved paths remain inside the target directory.
   - Downloaded files are never executed automatically.
4. **Browser Pairing & Credential Storage**:
   - Pairing issues a 32-byte cryptographically random token (`secrets.token_urlsafe(32)`).
   - SQLite `browser_integrations` stores only a **PBKDF2-HMAC-SHA256** (150,000 iterations) salted hash, verified with `hmac.compare_digest`.
   - Browser passwords and cookies are never stored or transferred.
5. **Local IPC Bridge Protection (`modules/browser_integration/local_api.py`)**:
   - Binds strictly to `127.0.0.1` (never `0.0.0.0`).
   - Enforces 1 MB payload cap (`413`), rate limiting (60 requests / 10s -> `429`), strict extension origin checks (no wildcard `*` CORS), and per-run bridge secret (`X-FluxDM-Bridge`) for Native Host forwarding.
6. **Log & Diagnostics Redaction**:
   - `SensitiveDataFilter` scrubs `Authorization`, `Cookie`, `Set-Cookie`, `X-Auth-Token`, and sensitive URL query parameters (`token`, `access_token`, `auth`, `key`, `sig`, `password`, `secret`) before writing rotating logs or exporting diagnostics ZIPs.
7. **DRM & Authorized Access Policy**:
   - `VideoDownloadModule` inspects `#EXT-X-KEY` and refuses encrypted/DRM-protected HLS streams.
