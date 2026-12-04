"""Concurrent Multi-Mirror Benchmarker and Poisoned-Mirror Detector."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from domain.exceptions import ValidationError
from infrastructure.http_client import (
    HttpClientConfig,
    build_httpx_client,
    open_redirected_stream,
    probe_download_url,
)
from infrastructure.security import validate_download_url


@dataclass(frozen=True, slots=True)
class MirrorBenchmarkResult:
    """Benchmark telemetry and integrity parity result for one candidate mirror URL."""

    url: str
    final_url: str
    healthy: bool
    parity_verified: bool
    file_size: int | None
    accept_ranges: bool
    ttfb_ms: float
    burst_kbps: float
    fingerprint_hex: str
    error: str | None = None


def _probe_single_mirror(
    url: str,
    cfg: HttpClientConfig,
    *,
    burst_bytes: int = 65536,
) -> tuple[MirrorBenchmarkResult, bytes]:
    started = time.perf_counter()
    try:
        validated = validate_download_url(url, allow_private_network=cfg.allow_private_network)
        probe = probe_download_url(validated, cfg)
        ttfb_ms = (time.perf_counter() - started) * 1000.0

        burst_start = time.perf_counter()
        sample = bytearray()
        with (
            build_httpx_client(cfg) as client,
            open_redirected_stream(
                client,
                probe.final_url,
                headers={"Range": f"bytes=0-{max(63, burst_bytes - 1)}"},
                allow_private_network=cfg.allow_private_network,
                max_redirects=cfg.max_redirects,
            ) as resp,
        ):
            for chunk in resp.iter_bytes(16384):
                sample.extend(chunk)
                if len(sample) >= burst_bytes:
                    break

        elapsed = max(0.001, time.perf_counter() - burst_start)
        raw_sample = bytes(sample[:burst_bytes])
        burst_kbps = (len(raw_sample) / 1024.0) / elapsed
        fp_hex = raw_sample[:32].hex()

        return (
            MirrorBenchmarkResult(
                url=url,
                final_url=probe.final_url,
                healthy=True,
                parity_verified=True,
                file_size=probe.content_length,
                accept_ranges=probe.accept_ranges,
                ttfb_ms=round(ttfb_ms, 1),
                burst_kbps=round(burst_kbps, 1),
                fingerprint_hex=fp_hex,
                error=None,
            ),
            raw_sample[:64],
        )
    except Exception as exc:
        ttfb_ms = (time.perf_counter() - started) * 1000.0
        return (
            MirrorBenchmarkResult(
                url=url,
                final_url=url,
                healthy=False,
                parity_verified=False,
                file_size=None,
                accept_ranges=False,
                ttfb_ms=round(ttfb_ms, 1),
                burst_kbps=0.0,
                fingerprint_hex="",
                error=str(exc),
            ),
            b"",
        )


def benchmark_mirrors(
    urls: list[str],
    cfg: HttpClientConfig,
    *,
    burst_bytes: int = 65536,
) -> list[MirrorBenchmarkResult]:
    """Benchmark candidate mirrors in parallel, verify parity, and rank fastest healthy first."""
    unique: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        u = raw.strip()
        if u and u not in seen:
            seen.add(u)
            unique.append(u)
    if not unique:
        raise ValidationError("Provide at least one mirror URL to benchmark.")

    max_workers = min(8, len(unique))
    with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="mirror-race") as pool:
        outcomes = list(
            pool.map(lambda u: _probe_single_mirror(u, cfg, burst_bytes=burst_bytes), unique)
        )

    # Anchor parity against the first healthy mirror (primary URL)
    ref_size: int | None = None
    ref_head: bytes = b""
    for res, head in outcomes:
        if res.healthy:
            ref_size = res.file_size
            ref_head = head
            break

    verified: list[MirrorBenchmarkResult] = []
    for res, head in outcomes:
        if not res.healthy:
            verified.append(res)
            continue
        mismatch_reason: str | None = None
        if ref_size is not None and res.file_size is not None and res.file_size != ref_size:
            mismatch_reason = f"Size mismatch ({res.file_size} != {ref_size} bytes)"
        elif ref_head and head and head != ref_head:
            mismatch_reason = "Poisoned/mismatch mirror: leading bytes differ from primary."

        if mismatch_reason:
            verified.append(
                MirrorBenchmarkResult(
                    url=res.url,
                    final_url=res.final_url,
                    healthy=False,
                    parity_verified=False,
                    file_size=res.file_size,
                    accept_ranges=res.accept_ranges,
                    ttfb_ms=res.ttfb_ms,
                    burst_kbps=res.burst_kbps,
                    fingerprint_hex=res.fingerprint_hex,
                    error=mismatch_reason,
                )
            )
        else:
            verified.append(res)

    # Sort healthy parity-verified mirrors fastest burst_kbps desc, lowest ttfb_ms asc
    verified.sort(
        key=lambda r: (
            0 if r.healthy else 1,
            -r.burst_kbps,
            r.ttfb_ms,
        )
    )
    return verified
