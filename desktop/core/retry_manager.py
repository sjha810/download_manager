"""Retry classification and exponential backoff management."""

from __future__ import annotations

import random
import threading
from dataclasses import dataclass

from domain.exceptions import (
    DiskSpaceError,
    PathTraversalError,
    PermanentDownloadError,
    ResourceChangedError,
    TransientDownloadError,
    UnsafeUrlError,
)


@dataclass(slots=True)
class RetryPolicy:
    """Configuration for download retry backoff."""

    max_retries: int = 5
    base_delay_seconds: float = 1.5
    max_delay_seconds: float = 60.0
    jitter_ratio: float = 0.2


class RetryManager:
    """Determines retry eligibility and performs interruptible exponential backoff."""

    def __init__(self, policy: RetryPolicy | None = None) -> None:
        self.policy = policy or RetryPolicy()

    def is_retryable(self, exc: Exception) -> bool:
        """Return True only for transient errors that may succeed on retry."""
        if isinstance(
            exc,
            (
                PermanentDownloadError,
                UnsafeUrlError,
                PathTraversalError,
                DiskSpaceError,
                ResourceChangedError,
            ),
        ):
            return False
        return isinstance(exc, (TransientDownloadError, TimeoutError, ConnectionError, OSError))

    def should_retry(self, attempt: int, exc: Exception) -> bool:
        """Return True if another retry attempt is allowed."""
        return attempt < self.policy.max_retries and self.is_retryable(exc)

    def compute_delay(self, attempt: int) -> float:
        """Compute exponential backoff delay with bounded jitter for 0-based attempt."""
        raw = float(self.policy.base_delay_seconds) * float(2 ** max(0, attempt))
        capped = min(float(self.policy.max_delay_seconds), raw)
        jitter = capped * float(self.policy.jitter_ratio) * random.random()
        return float(round(capped + jitter, 3))

    def wait_for_retry(self, attempt: int, cancel_event: threading.Event) -> bool:
        """Sleep for the computed backoff unless cancelled. Returns True if completed wait."""
        delay = self.compute_delay(attempt)
        return not cancel_event.wait(delay)
