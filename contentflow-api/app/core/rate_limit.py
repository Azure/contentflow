"""In-process, per-replica fixed-window rate limiting."""

import math
import threading
import time

from fastapi import Request


class RateLimiter:
    """Counts hits per key in one-minute windows. Memory is bounded by pruning expired windows."""

    def __init__(self, window_seconds: int = 60, max_keys: int = 50_000):
        self._window = window_seconds
        self._max_keys = max_keys
        self._lock = threading.Lock()
        self._counters: dict[str, tuple[int, int]] = {}

    def hit(self, key: str, limit: int) -> bool:
        """Record a hit; return False when the key has exceeded ``limit`` in the current window."""
        if limit <= 0:
            return True
        window = int(time.time() // self._window)
        with self._lock:
            if len(self._counters) > self._max_keys:
                self._counters = {k: v for k, v in self._counters.items() if v[0] == window}
            current_window, count = self._counters.get(key, (window, 0))
            if current_window != window:
                count = 0
            count += 1
            self._counters[key] = (window, count)
            return count <= limit

    def retry_after(self) -> int:
        """Seconds until the current window ends (the value for a ``Retry-After`` header)."""
        return max(1, math.ceil(self._window - (time.time() % self._window)))


def client_ip(request: Request) -> str:
    """Client address as seen by the Container Apps ingress (last X-Forwarded-For hop)."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"
