"""Domain and infrastructure exception hierarchy for FluxDM."""

from __future__ import annotations


class FluxDMError(Exception):
    """Base exception for all FluxDM application errors."""


class ValidationError(FluxDMError):
    """Raised when input metadata or configuration fails validation."""


class SecurityError(FluxDMError):
    """Base exception for security boundary violations."""


class UnsafeUrlError(SecurityError):
    """Raised when a URL fails scheme, host, or SSRF validation."""


class PathTraversalError(SecurityError):
    """Raised when a path or filename attempts directory traversal."""


class DiskSpaceError(FluxDMError):
    """Raised when available disk space is insufficient for a download."""


class StateTransitionError(FluxDMError):
    """Raised when an invalid download state transition is attempted."""


class DownloadError(FluxDMError):
    """Base exception for download transfer failures."""

    def __init__(
        self, message: str, *, suggestion: str = "", status_code: int | None = None
    ) -> None:
        super().__init__(message)
        self.suggestion = suggestion
        self.status_code = status_code


class TransientDownloadError(DownloadError):
    """Retryable network or temporary server error."""


class PermanentDownloadError(DownloadError):
    """Non-retryable download error (e.g., 404, 403, unsupported protocol)."""


class RangeValidationError(TransientDownloadError):
    """Raised when server Content-Range or byte boundaries are invalid."""


class ResourceChangedError(DownloadError):
    """Raised when ETag or Last-Modified changed before resume."""


class DatabaseError(FluxDMError):
    """Raised when database initialization, migration, or persistence fails."""


class NativeMessagingError(FluxDMError):
    """Raised when native messaging framing or payload validation fails."""


class AuthenticationError(SecurityError):
    """Raised when browser extension pairing or token authentication fails."""
