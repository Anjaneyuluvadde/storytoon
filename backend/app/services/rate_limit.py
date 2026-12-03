import threading
import time
from collections import deque


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter with bounded bucket eviction."""

    def __init__(self, *, max_attempts: int, window_sec: int, max_buckets: int = 10_000) -> None:
        self._max_attempts = max_attempts
        self._window_sec = float(window_sec)
        self._max_buckets = max_buckets
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check_and_record(self, key: str, *, now: float | None = None) -> tuple[bool, int]:
        """Check rate limit and record attempt; return (allowed, retry_after_sec)."""
        ts = time.monotonic() if now is None else now
        cutoff = ts - self._window_sec

        with self._lock:
            if len(self._buckets) >= self._max_buckets:
                self._evict_stale(cutoff)

            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = deque()
                self._buckets[key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self._max_attempts:
                oldest = bucket[0]
                retry_after = max(1, int(self._window_sec - (ts - oldest)) + 1)
                return False, retry_after

            bucket.append(ts)
            return True, 0

    def _evict_stale(self, cutoff: float) -> None:
        stale_keys = [
            key
            for key, bucket in self._buckets.items()
            if not bucket or bucket[-1] <= cutoff
        ]
        for key in stale_keys:
            self._buckets.pop(key, None)

        while len(self._buckets) >= self._max_buckets:
            oldest_key = next(iter(self._buckets))
            self._buckets.pop(oldest_key, None)

    def reset(self) -> None:
        """Clear all recorded rate-limit state (for tests)."""
        with self._lock:
            self._buckets.clear()
