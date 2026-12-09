"""In-memory, thread-safe sliding-window rate limiter."""

import math
import threading
import time
from collections import deque
from typing import Callable, Deque, Dict, Optional

from app.core.config import settings

WINDOW_SECONDS = 60.0

_lock = threading.Lock()
_hits: Dict[str, Deque[float]] = {}
_clock: Callable[[], float] = time.monotonic


def _limit() -> int:
    return int(getattr(settings, "RATE_LIMIT_PER_MIN", 20))


def set_clock(clock: Optional[Callable[[], float]]) -> None:
    """Inject a clock for tests; None restores the default."""
    global _clock
    _clock = clock or time.monotonic


def reset_rate_limits() -> None:
    with _lock:
        _hits.clear()


def _prune(q: Deque[float], now: float) -> None:
    while q and q[0] <= now - WINDOW_SECONDS:
        q.popleft()


def check_rate_limit(key: str) -> bool:
    """Record a hit for key. True = allowed, False = limited."""
    now = _clock()
    with _lock:
        q = _hits.setdefault(key, deque())
        _prune(q, now)
        if len(q) >= _limit():
            return False
        q.append(now)
        return True


def retry_after_seconds(key: str) -> int:
    """Seconds until the oldest hit for key leaves the window (min 1)."""
    now = _clock()
    with _lock:
        q = _hits.get(key)
        if not q:
            return 1
        _prune(q, now)
        if not q:
            return 1
        return max(1, math.ceil(q[0] + WINDOW_SECONDS - now))
