"""Token-bucket bandwidth limiter and EMA speed/ETA tracker."""

from __future__ import annotations

import threading
import time
from collections import deque


class BandwidthLimiter:
    """Thread-safe token-bucket bandwidth throttler (KB/s, 0 = unlimited)."""

    def __init__(self, rate_kbps: int = 0) -> None:
        self._lock = threading.Lock()
        self._rate_bps: float = max(0, rate_kbps) * 1024.0
        self._tokens: float = self._rate_bps
        self._last_refill = time.monotonic()

    @property
    def rate_kbps(self) -> int:
        with self._lock:
            return int(self._rate_bps / 1024.0)

    def set_rate_kbps(self, rate_kbps: int) -> None:
        with self._lock:
            self._rate_bps = max(0, rate_kbps) * 1024.0
            self._tokens = min(self._tokens, self._rate_bps)
            self._last_refill = time.monotonic()

    def acquire(self, num_bytes: int, cancel_event: threading.Event | None = None) -> bool:
        """Consume tokens for `num_bytes`, sleeping cooperatively if throttled."""
        if num_bytes <= 0:
            return True

        remaining = float(num_bytes)
        while remaining > 0:
            if cancel_event is not None and cancel_event.is_set():
                return False

            wait_time = 0.0
            with self._lock:
                if self._rate_bps <= 0:
                    return True
                now = time.monotonic()
                elapsed = max(0.0, now - self._last_refill)
                self._last_refill = now
                self._tokens = min(self._rate_bps, self._tokens + elapsed * self._rate_bps)

                if self._tokens >= remaining:
                    self._tokens -= remaining
                    return True
                if self._tokens > 0:
                    remaining -= self._tokens
                    self._tokens = 0.0

                wait_time = min(0.25, max(0.01, remaining / self._rate_bps))

            if cancel_event is not None:
                if cancel_event.wait(wait_time):
                    return False
            else:
                time.sleep(wait_time)
        return True


class SpeedTracker:
    """Calculates smoothed transfer speed (bytes/sec) and ETA."""

    def __init__(self, window_seconds: float = 3.0, alpha: float = 0.35) -> None:
        self._lock = threading.Lock()
        self._window_seconds = window_seconds
        self._alpha = alpha
        self._samples: deque[tuple[float, int]] = deque()
        self._ema_speed: float = 0.0

    def record(self, num_bytes: int) -> None:
        if num_bytes <= 0:
            return
        now = time.monotonic()
        with self._lock:
            self._samples.append((now, num_bytes))
            self._prune(now)

    def get_speed_and_eta(
        self, downloaded_bytes: int, total_bytes: int
    ) -> tuple[float, float | None]:
        """Return (smoothed_bytes_per_sec, eta_seconds_or_none)."""
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            if not self._samples:
                self._ema_speed *= 0.5
                if self._ema_speed < 1.0:
                    self._ema_speed = 0.0
                speed = self._ema_speed
            else:
                oldest_t = self._samples[0][0]
                span = max(0.25, now - oldest_t)
                total_recent = sum(b for _, b in self._samples)
                instant = total_recent / span
                if self._ema_speed <= 0.0:
                    self._ema_speed = instant
                else:
                    self._ema_speed = (
                        (self._alpha * instant) + ((1.0 - self._alpha) * self._ema_speed)
                    )
                speed = self._ema_speed

        eta: float | None = None
        if total_bytes > 0 and speed > 1.0:
            remaining = max(0, total_bytes - downloaded_bytes)
            eta = remaining / speed
        return speed, eta

    def reset(self) -> None:
        with self._lock:
            self._samples.clear()
            self._ema_speed = 0.0

    def _prune(self, now: float) -> None:
        cutoff = now - self._window_seconds
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.popleft()
