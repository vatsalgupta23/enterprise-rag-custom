"""Fixed-window rate limits, counted in Redis."""

import hashlib
import hmac
from functools import lru_cache

import redis
from fastapi import HTTPException

from app.settings import get_settings


@lru_cache
def _redis() -> redis.Redis:
    return redis.Redis.from_url(
        get_settings().redis_url.get_secret_value(), socket_timeout=2, socket_connect_timeout=2
    )


def _name(key: str) -> str:
    """Keys can hold emails and addresses, so only a keyed hash of them is stored."""
    secret = get_settings().session_secret.get_secret_value().encode()
    return "limit:" + hmac.new(secret, key.encode(), hashlib.sha256).hexdigest()


def limit(key: str, count: int, seconds: int) -> None:
    """Count one use of `key`. Raises 429 after `count` uses in the window."""
    name = _name(key)
    with _redis().pipeline() as pipe:
        pipe.set(name, 0, ex=seconds, nx=True)
        pipe.incr(name)
        pipe.ttl(name)
        _, used, ttl = pipe.execute()
    if used > count:
        raise HTTPException(
            429,
            "Too many attempts. Please wait and try again.",
            headers={"Retry-After": str(max(1, ttl))},
        )


# One step, because a counter that ran out in between would come back without an end.
_GIVE_BACK = "if redis.call('EXISTS', KEYS[1]) == 1 then redis.call('DECR', KEYS[1]) end"


def give_back(key: str) -> None:
    """Undo one use, for attempts that turned out to be fine."""
    _redis().eval(_GIVE_BACK, 1, _name(key))
