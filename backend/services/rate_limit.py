"""In-memory, per-client-IP fixed-window rate limiter.

State lives only in this process: it resets on restart and is not shared
across multiple workers. That is acceptable for now; a shared store (e.g.
Redis) would be needed for multi-worker/global limits.
"""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass

from fastapi import Request


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after_seconds: int = 0


def get_client_ip(request: Request) -> str:
    """Resolve the client IP, honoring proxy forwarding headers when present."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    real_ip = request.headers.get("x-real-ip")
    if real_ip and real_ip.strip():
        return real_ip.strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


class InMemoryRateLimiter:
    """Fixed-window counter keyed by client identifier."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._windows: dict[str, tuple[float, int]] = {}

    def check(self, key: str, limit: int, window_seconds: float) -> RateLimitDecision:
        now = time.monotonic()
        with self._lock:
            start, count = self._windows.get(key, (now, 0))
            elapsed = now - start
            if elapsed >= window_seconds:
                start, count = now, 0
                elapsed = 0.0

            if count >= limit:
                retry_after = max(1, int(math.ceil(window_seconds - elapsed)))
                self._windows[key] = (start, count)
                return RateLimitDecision(allowed=False, retry_after_seconds=retry_after)

            self._windows[key] = (start, count + 1)
            # Opportunistically prune old keys when the map grows.
            if len(self._windows) > 10_000:
                cutoff = now - window_seconds
                self._windows = {
                    k: v for k, v in self._windows.items() if v[0] > cutoff
                }
            return RateLimitDecision(allowed=True)

    def reset(self) -> None:
        with self._lock:
            self._windows.clear()
