"""Zero-download remote archive X-Ray, forensics, mirror racer, and sidecar checksums."""

from modules.xray.forensics import ForensicAuditResult, audit_file_bytes, fetch_head_bytes
from modules.xray.mirror_racer import MirrorBenchmarkResult, benchmark_mirrors
from modules.xray.remote_zip import (
    RemoteZipEntry,
    RemoteZipReport,
    extract_remote_zip_entry,
    inspect_remote_zip,
)
from modules.xray.sidecar_checksum import (
    SidecarChecksumMatch,
    discover_sidecar_checksum,
    parse_checksum_manifest,
)

__all__ = [
    "ForensicAuditResult",
    "MirrorBenchmarkResult",
    "RemoteZipEntry",
    "RemoteZipReport",
    "SidecarChecksumMatch",
    "audit_file_bytes",
    "benchmark_mirrors",
    "discover_sidecar_checksum",
    "extract_remote_zip_entry",
    "fetch_head_bytes",
    "inspect_remote_zip",
    "parse_checksum_manifest",
]
