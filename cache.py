"""A tiny in-memory cache so the frontend never makes CTA do extra work."""
import time
from typing import Any, Callable


class TTLCache:
    def __init__(self, ttl: float, clock: Callable[[], float] = time.monotonic):
        self.ttl = ttl
        self._clock = clock
        self._items: dict[Any, tuple[float, Any]] = {}

    def get(self, key):
        """Return (value, is_fresh). (None, False) if we have never seen the key."""
        if key not in self._items:
            return None, False
        stored_at, value = self._items[key]
        return value, (self._clock() - stored_at) < self.ttl

    def set(self, key, value) -> None:
        self._items[key] = (self._clock(), value)
