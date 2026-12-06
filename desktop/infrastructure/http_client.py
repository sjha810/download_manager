"""HTTP/HTTPS client wrapper with safe redirects, probing, and error classification."""

from __future__ import annotations

import logging
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

from config.constants import APP_NAME, APP_VERSION
from domain.entities import ProbeResult
from domain.exceptions import (
    PermanentDownloadError,
    TransientDownloadError,
    UnsafeUrlError,
)
from infrastructure.security import (
    derive_filename_from_url,
    parse_content_disposition_filename,
    redact_url,
    validate_download_url,
)

logger = logging.getLogger(__name__)

_PERMANENT_HTTP_CODES = frozenset({400, 401, 403, 404, 405, 410, 414, 451})
_TRANSIENT_HTTP_CODES = frozenset({408, 425, 429, 500, 502, 503, 504})
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})


@dataclass(slots=True)
class HttpClientConfig:
    """Network configuration for HTTP requests."""

    connect_timeout: float = 15.0
    read_timeout: float = 30.0
    verify_ssl: bool = True
    proxy_url: str | None = None
    allow_private_network: bool = False
    max_redirects: int = 10


def classify_http_status(status_code: int) -> Exception | None:
    """Map HTTP status codes to permanent or transient domain errors."""
    if 200 <= status_code < 300:
        return None
    if status_code == 403:
        return PermanentDownloadError(
            "Access forbidden (HTTP 403).",
            suggestion="Check permissions, referer, or whether the link has expired.",
            status_code=403,
        )
    if status_code == 404:
        return PermanentDownloadError(
            "Resource not found (HTTP 404).",
            suggestion="Verify the download URL is still valid.",
            status_code=404,
        )
    if status_code == 429:
        return TransientDownloadError(
            "Rate limited by server (HTTP 429).",
            suggestion="FluxDM will automatically retry after backoff.",
            status_code=429,
        )
    if status_code in _TRANSIENT_HTTP_CODES or status_code >= 500:
        return TransientDownloadError(
            f"Temporary server error (HTTP {status_code}).",
            suggestion="Server is temporarily unavailable; retrying automatically.",
            status_code=status_code,
        )
    if status_code in _PERMANENT_HTTP_CODES or 400 <= status_code < 500:
        return PermanentDownloadError(
            f"Client request rejected (HTTP {status_code}).",
            suggestion="Check URL or authorization requirements.",
            status_code=status_code,
        )
    return TransientDownloadError(f"Unexpected HTTP status {status_code}.", status_code=status_code)


def map_httpx_exception(exc: Exception) -> Exception:
    """Convert low-level HTTPX/SSL exceptions into domain download exceptions."""
    if isinstance(exc, (PermanentDownloadError, TransientDownloadError, UnsafeUrlError)):
        return exc
    if (
        isinstance(exc, ssl.SSLError)
        or "SSL" in type(exc).__name__
        or "CERTIFICATE" in str(exc).upper()
    ):
        return PermanentDownloadError(
            f"SSL/TLS certificate verification failed: {exc}",
            suggestion="Do not proceed unless you trust the server certificate.",
        )
    if isinstance(
        exc,
        httpx.ConnectTimeout | httpx.ReadTimeout | httpx.WriteTimeout | httpx.PoolTimeout,
    ):
        return TransientDownloadError(
            f"Connection timed out: {exc}",
            suggestion="Check your internet connection or increase timeout in Network settings.",
        )
    if isinstance(
        exc,
        (httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError, httpx.NetworkError),
    ):
        return TransientDownloadError(
            f"Network interruption: {exc}",
            suggestion="Check internet connectivity; download will resume when back online.",
        )
    return TransientDownloadError(f"Unexpected transfer error: {exc}")


def build_httpx_client(cfg: HttpClientConfig) -> httpx.Client:
    """Build a configured httpx.Client with SSL verification and optional proxy."""
    timeout = httpx.Timeout(
        connect=cfg.connect_timeout,
        read=cfg.read_timeout,
        write=cfg.read_timeout,
        pool=cfg.connect_timeout,
    )
    return httpx.Client(
        timeout=timeout,
        limits=httpx.Limits(max_keepalive_connections=4, max_connections=16),
        verify=cfg.verify_ssl,
        proxy=cfg.proxy_url or None,
        follow_redirects=False,
        headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"},
        http2=False,
    )


def resolve_redirects_and_request(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    allow_private_network: bool = False,
    max_redirects: int = 10,
) -> httpx.Response:
    """Execute a request while validating every redirect hop against SSRF rules."""
    current_url = validate_download_url(url, allow_private_network=allow_private_network)
    req_headers = dict(headers or {})

    for _ in range(max_redirects + 1):
        resp = client.request(method, current_url, headers=req_headers)
        if resp.status_code in _REDIRECT_CODES:
            location = resp.headers.get("location")
            resp.close()
            if not location:
                raise PermanentDownloadError(
                    f"Redirect HTTP {resp.status_code} missing Location header.",
                    status_code=resp.status_code,
                )
            next_url = urljoin(current_url, location)
            current_url = validate_download_url(
                next_url, allow_private_network=allow_private_network
            )
            continue
        return resp

    raise PermanentDownloadError(
        f"Exceeded maximum redirects ({max_redirects}) for {redact_url(url)}."
    )


@contextmanager
def open_redirected_stream(
    client: httpx.Client,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    allow_private_network: bool = False,
    max_redirects: int = 10,
) -> Iterator[httpx.Response]:
    """Open a streaming GET response while validating every redirect hop."""
    current_url = validate_download_url(url, allow_private_network=allow_private_network)
    req_headers = dict(headers or {})

    for _ in range(max_redirects + 1):
        stream_ctx = client.stream("GET", current_url, headers=req_headers)
        resp = stream_ctx.__enter__()
        if resp.status_code in _REDIRECT_CODES:
            location = resp.headers.get("location")
            stream_ctx.__exit__(None, None, None)
            if not location:
                raise PermanentDownloadError(
                    f"Redirect HTTP {resp.status_code} missing Location header.",
                    status_code=resp.status_code,
                )
            current_url = validate_download_url(
                urljoin(current_url, location),
                allow_private_network=allow_private_network,
            )
            continue
        try:
            yield resp
        finally:
            stream_ctx.__exit__(None, None, None)
        return

    raise PermanentDownloadError(
        f"Exceeded maximum redirects ({max_redirects}) for {redact_url(url)}."
    )


def parse_content_range_total(content_range: str | None) -> tuple[int, int, int | None] | None:
    """Parse 'bytes start-end/total' -> (start, end, total_or_none)."""
    if not content_range:
        return None
    val = content_range.strip()
    if not val.lower().startswith("bytes "):
        return None
    body = val[6:].strip()
    if "/" not in body:
        return None
    span_part, total_part = body.split("/", 1)
    if "-" not in span_part:
        return None
    start_str, end_str = span_part.split("-", 1)
    try:
        start = int(start_str)
        end = int(end_str)
        total = None if total_part.strip() == "*" else int(total_part)
    except ValueError:
        return None
    if start < 0 or end < start:
        return None
    return start, end, total


def probe_download_url(
    url: str,
    cfg: HttpClientConfig,
    *,
    extra_headers: dict[str, str] | None = None,
) -> ProbeResult:
    """Probe remote resource metadata and verify byte-range capability safely."""
    try:
        with build_httpx_client(cfg) as client:
            resp = resolve_redirects_and_request(
                client,
                "HEAD",
                url,
                headers=extra_headers,
                allow_private_network=cfg.allow_private_network,
                max_redirects=cfg.max_redirects,
            )
            try:
                final_url = str(resp.url)
                status = resp.status_code
                headers = resp.headers
            finally:
                resp.close()

            # Some servers disallow HEAD (405/501) or omit Content-Length/Accept-Ranges
            if status in (405, 501) or (
                status == 200 and headers.get("content-length") is None
            ):
                range_headers = dict(extra_headers or {})
                range_headers["Range"] = "bytes=0-0"
                with open_redirected_stream(
                    client,
                    final_url if status in (405, 501) else url,
                    headers=range_headers,
                    allow_private_network=cfg.allow_private_network,
                    max_redirects=cfg.max_redirects,
                ) as get_resp:
                    final_url = str(get_resp.url)
                    status = get_resp.status_code
                    headers = get_resp.headers

            err = classify_http_status(status)
            if err is not None:
                raise err

            content_length: int | None = None
            accept_ranges = "bytes" in headers.get("accept-ranges", "").lower()

            if status == 206:
                parsed_cr = parse_content_range_total(headers.get("content-range"))
                if parsed_cr is not None and parsed_cr[2] is not None:
                    content_length = parsed_cr[2]
                    accept_ranges = True
            if content_length is None and headers.get("content-length"):
                try:
                    content_length = int(headers["content-length"])
                except ValueError:
                    content_length = None

            cd_header = headers.get("content-disposition")
            suggested = parse_content_disposition_filename(cd_header)
            if not suggested:
                suggested = derive_filename_from_url(final_url)

            return ProbeResult(
                final_url=final_url,
                status_code=status,
                content_length=content_length,
                accept_ranges=accept_ranges,
                etag=headers.get("etag"),
                last_modified=headers.get("last-modified"),
                content_disposition=cd_header,
                content_type=headers.get("content-type"),
                suggested_filename=suggested,
            )
    except Exception as exc:
        raise map_httpx_exception(exc) from exc
