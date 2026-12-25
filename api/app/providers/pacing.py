"""Keeps requests under a per-minute limit."""

import time
from collections import deque
from collections.abc import Callable
from threading import Lock

from app.providers.base import ProviderRateLimited

MINUTE = 60.0


class _Waited:
    seconds = 0.0


# All time spent waiting in this process, so that measurements can leave it out.
waited = _Waited()


class Pacer:
    """At most `per_minute` requests in any 60 seconds, from this process."""

    def __init__(
        self,
        per_minute: int,
        max_wait: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._starts: deque[float] = deque(maxlen=max(1, per_minute))
        self._max_wait = max_wait
        self._clock = clock
        self._sleep = sleep
        self._lock = Lock()

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            start = now
            if len(self._starts) == self._starts.maxlen:
                start = max(now, self._starts[0] + MINUTE)
            if start - now > self._max_wait:
                raise ProviderRateLimited(retry_after=start - now)
            self._starts.append(start)
        if start > now:
            waited.seconds += start - now
            self._sleep(start - now)
