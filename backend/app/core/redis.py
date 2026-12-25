"""Redis helpers with an in-process fallback.

Redis is used for login rate limiting and short-lived dashboard caches. If Redis is
not configured or unreachable the app keeps working with per-process memory, which
is fine for local development but not shared between replicas.
"""

import json
import logging
import threading
import time
from functools import lru_cache
from typing import Any

import redis

from app.core.config import get_settings

log = logging.getLogger(__name__)


@lru_cache
def get_redis() -> redis.Redis | None:
    url = get_settings().redis_url
    if not url:
        return None
    return redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5, decode_responses=True)


class _MemoryStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data: dict[str, tuple[Any, float]] = {}

    def incr(self, key: str, ttl: int) -> tuple[int, int]:
        now = time.monotonic()
        with self._lock:
            value, expires = self._data.get(key, (0, now + ttl))
            if expires <= now:
                value, expires = 0, now + ttl
            value += 1
            self._data[key] = (value, expires)
            return value, max(1, int(expires - now))

    def window(self, key: str) -> tuple[int, int]:
        with self._lock:
            item = self._data.get(key)
            now = time.monotonic()
            if not item or item[1] <= now:
                return 0, 0
            return int(item[0]), max(1, int(item[1] - now))

    def get(self, key: str) -> Any:
        with self._lock:
            item = self._data.get(key)
            if not item or item[1] <= time.monotonic():
                return None
            return item[0]

    def set(self, key: str, value: Any, ttl: int) -> None:
        with self._lock:
            self._data[key] = (value, time.monotonic() + ttl)

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


memory_store = _MemoryStore()


def incr_window(key: str, ttl: int) -> tuple[int, int]:
    """Increment a fixed-window counter. Returns (count, seconds until reset)."""
    client = get_redis()
    if client is not None:
        try:
            pipe = client.pipeline()
            pipe.incr(key)
            pipe.expire(key, ttl, nx=True)
            pipe.ttl(key)
            count, _, remaining = pipe.execute()
            return int(count), max(1, int(remaining))
        except redis.RedisError:
            log.warning("redis unavailable, using in-memory rate limit", extra={"key": key})
    return memory_store.incr(key, ttl)


def read_window(key: str) -> tuple[int, int]:
    """Current value of a fixed-window counter without incrementing it: (count, seconds until reset)."""
    client = get_redis()
    if client is not None:
        try:
            pipe = client.pipeline()
            pipe.get(key)
            pipe.ttl(key)
            count, remaining = pipe.execute()
            return int(count or 0), max(1, int(remaining))
        except redis.RedisError:
            pass
    return memory_store.window(key)


def reset_key(key: str) -> None:
    client = get_redis()
    if client is not None:
        try:
            client.delete(key)
            return
        except redis.RedisError:
            pass
    memory_store.delete(key)


def cache_get_json(key: str) -> Any:
    client = get_redis()
    if client is not None:
        try:
            raw = client.get(key)
            return json.loads(raw) if raw else None
        except redis.RedisError:
            pass
    return memory_store.get(key)


def cache_set_json(key: str, value: Any, ttl: int) -> None:
    client = get_redis()
    if client is not None:
        try:
            client.set(key, json.dumps(value, default=str), ex=ttl)
            return
        except redis.RedisError:
            pass
    memory_store.set(key, value, ttl)
