"""FTP / FTPS protocol client supporting SIZE probing, passive streaming, and REST resume."""

from __future__ import annotations

import contextlib
import ftplib
import ssl
import threading
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import unquote, urlparse

from domain.entities import ProbeResult
from domain.exceptions import PermanentDownloadError, TransientDownloadError
from infrastructure.security import sanitize_filename
from modules.bandwidth_control.limiter import BandwidthLimiter, SpeedTracker


def _open_ftp_connection(
    url: str,
    *,
    timeout: float = 30.0,
    verify_ssl: bool = True,
    credentials: tuple[str, str] | None = None,
) -> tuple[ftplib.FTP, str]:
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    host = parsed.hostname or ""
    port = parsed.port or 21
    user = unquote(parsed.username) if parsed.username else (
        credentials[0] if credentials else "anonymous"
    )
    passwd = unquote(parsed.password) if parsed.password else (
        credentials[1] if credentials else "anonymous@fluxdm.local"
    )

    try:
        if scheme == "ftps":
            ctx = ssl.create_default_context()
            if not verify_ssl:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            ftp: ftplib.FTP = ftplib.FTP_TLS(context=ctx, timeout=timeout)  # noqa: S321
            ftp.connect(host, port, timeout=timeout)
            ftp.login(user=user, passwd=passwd)
            if isinstance(ftp, ftplib.FTP_TLS):
                ftp.prot_p()
        else:
            ftp = ftplib.FTP(timeout=timeout)  # noqa: S321
            ftp.connect(host, port, timeout=timeout)
            ftp.login(user=user, passwd=passwd)
        ftp.set_pasv(True)
    except ftplib.error_perm as exc:
        raise PermanentDownloadError(f"FTP authentication/permission error: {exc}") from exc
    except Exception as exc:
        raise TransientDownloadError(f"FTP connection error: {exc}") from exc

    remote_path = unquote(parsed.path or "/")
    return ftp, remote_path


def probe_ftp_url(
    url: str,
    *,
    timeout: float = 30.0,
    verify_ssl: bool = True,
    credentials: tuple[str, str] | None = None,
) -> ProbeResult:
    """Query remote FTP/FTPS file size and resume capability cleanly."""
    ftp, remote_path = _open_ftp_connection(
        url, timeout=timeout, verify_ssl=verify_ssl, credentials=credentials
    )
    try:
        with contextlib.suppress(Exception):
            ftp.voidcmd("TYPE I")
        content_length: int | None = None
        try:
            content_length = ftp.size(remote_path)
        except Exception:
            content_length = None

        leaf = remote_path.rstrip("/").split("/")[-1]
        fname = sanitize_filename(leaf, fallback="ftp_download.bin")
        return ProbeResult(
            final_url=url,
            status_code=200,
            content_length=content_length,
            accept_ranges=True,
            etag=None,
            last_modified=None,
            content_disposition=None,
            content_type="application/octet-stream",
            suggested_filename=fname,
        )
    finally:
        try:
            ftp.quit()
        except Exception:
            ftp.close()


def download_ftp_file(
    url: str,
    part_path: Path,
    *,
    timeout: float = 30.0,
    verify_ssl: bool = True,
    credentials: tuple[str, str] | None = None,
    stop_event: threading.Event,
    global_limiter: BandwidthLimiter,
    per_dl_limiter: BandwidthLimiter,
    tracker: SpeedTracker,
    on_bytes: Callable[[int, float], None],
) -> int:
    """Stream an FTP/FTPS file to `part_path` with passive mode, REST resume, and throttling."""
    ftp, remote_path = _open_ftp_connection(
        url, timeout=timeout, verify_ssl=verify_ssl, credentials=credentials
    )
    part_path.parent.mkdir(parents=True, exist_ok=True)
    resume_offset = part_path.stat().st_size if part_path.exists() else 0
    written = resume_offset
    last_emit = time.monotonic()

    try:
        ftp.voidcmd("TYPE I")
        mode = "ab" if resume_offset > 0 else "wb"
        rest_arg = resume_offset if resume_offset > 0 else None

        with part_path.open(mode) as fh:

            def _on_chunk(chunk: bytes) -> None:
                nonlocal written, last_emit
                if stop_event.is_set():
                    raise InterruptedError("FTP transfer stopped by user.")
                if not chunk:
                    return
                if not global_limiter.acquire(len(chunk), cancel_event=stop_event):
                    raise InterruptedError("FTP transfer stopped by user.")
                if not per_dl_limiter.acquire(len(chunk), cancel_event=stop_event):
                    raise InterruptedError("FTP transfer stopped by user.")
                fh.write(chunk)
                written += len(chunk)
                tracker.record(len(chunk))
                now = time.monotonic()
                if now - last_emit >= 0.25:
                    spd, _eta = tracker.get_speed_and_eta(written, 0)
                    on_bytes(written, spd)
                    last_emit = now

            try:
                ftp.retrbinary(f"RETR {remote_path}", _on_chunk, blocksize=65536, rest=rest_arg)
            except InterruptedError:
                pass
            except ftplib.error_perm as exc:
                raise PermanentDownloadError(f"FTP transfer error: {exc}") from exc
            except Exception as exc:
                if stop_event.is_set():
                    return written
                raise TransientDownloadError(f"FTP stream interrupted: {exc}") from exc

        spd_final, _eta = tracker.get_speed_and_eta(written, 0)
        on_bytes(written, spd_final)
        return written
    finally:
        try:
            ftp.quit()
        except Exception:
            ftp.close()
