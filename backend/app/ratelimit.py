"""Per-API-key rate limiting for the chat endpoint.

A simple in-memory sliding window: each API key may make
RATE_LIMIT_PER_MINUTE requests per rolling 60 seconds (default 60, set
0 to disable). In-memory means the limit is per gateway process, which
is fine for a single instance; a multi-instance deploy would move this
to Redis, where the prompt cache already lives.
"""
import threading
import time
from collections import deque

WINDOW_SECONDS = 60.0


class SlidingWindowLimiter:
    def __init__(self, window_seconds=WINDOW_SECONDS):
        self.window = window_seconds
        self._hits = {}
        self._lock = threading.Lock()

    def check(self, key_id, limit, now=None):
        """Record a hit. Return (allowed, retry_after_seconds)."""
        if limit <= 0:
            return True, 0.0
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits.setdefault(key_id, deque())
            cutoff = now - self.window
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= limit:
                return False, max(0.1, hits[0] + self.window - now)
            hits.append(now)
            return True, 0.0

    def clear(self):
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()
