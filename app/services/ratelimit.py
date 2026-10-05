"""Simple in-memory rate limits for login and forgot-password.

The web app runs as a single process, so memory is enough. Limits reset on restart.
"""
import math
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable


class RateLimiter:
    """At most `limit` hits per key within any `window` seconds."""

    def __init__(self, limit: int, window: float, clock: Callable[[], float] = time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        hits = self._hits[key]
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        return hits

    def blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._prune(key, self.clock())) >= self.limit

    def hit(self, key: str) -> None:
        with self._lock:
            now = self.clock()
            self._prune(key, now).append(now)

    def retry_after_minutes(self, key: str) -> int:
        with self._lock:
            hits = self._prune(key, self.clock())
            if len(hits) < self.limit:
                return 0
            return max(1, math.ceil((hits[0] + self.window - self.clock()) / 60))

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


# Failed logins: 10 per IP address and 5 per email in 15 minutes.
LOGIN_BY_IP = RateLimiter(10, 15 * 60)
LOGIN_BY_EMAIL = RateLimiter(5, 15 * 60)
# Forgot-password requests: 5 per IP address and 3 per email per hour.
FORGOT_BY_IP = RateLimiter(5, 60 * 60)
FORGOT_BY_EMAIL = RateLimiter(3, 60 * 60)

ALL = (LOGIN_BY_IP, LOGIN_BY_EMAIL, FORGOT_BY_IP, FORGOT_BY_EMAIL)


def reset_all() -> None:
    for limiter in ALL:
        limiter.reset()
