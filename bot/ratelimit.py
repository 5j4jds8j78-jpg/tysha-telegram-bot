"""Per-user token bucket: short bursts are fine, sustained flooding is not."""

from __future__ import annotations

import time
from typing import Callable


class RateLimiter:
    def __init__(self, burst: int = 6, per_minute: int = 12, clock: Callable[[], float] = time.monotonic):
        self.capacity = float(burst)
        self.rate = per_minute / 60.0
        self.clock = clock
        self._buckets: dict[int, tuple[float, float]] = {}
        self._warned: dict[int, float] = {}

    def allow(self, user_id: int) -> bool:
        now = self.clock()
        tokens, last = self._buckets.get(user_id, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - last) * self.rate)
        if tokens >= 1.0:
            self._buckets[user_id] = (tokens - 1.0, now)
            return True
        self._buckets[user_id] = (tokens, now)
        return False

    def should_warn(self, user_id: int, every: float = 30.0) -> bool:
        """Tell a limited user once per `every` seconds instead of answering every message."""
        now = self.clock()
        if now - self._warned.get(user_id, -1e9) >= every:
            self._warned[user_id] = now
            return True
        return False

    def cleanup(self, idle: float = 3600.0) -> None:
        now = self.clock()
        for uid in [u for u, (_, last) in self._buckets.items() if now - last > idle]:
            self._buckets.pop(uid, None)
            self._warned.pop(uid, None)
