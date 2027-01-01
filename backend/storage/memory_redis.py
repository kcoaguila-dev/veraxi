"""In-memory async Redis-compatible adapter for single-container (REDIS_URL=memory://) deployments."""

from __future__ import annotations

import builtins
import time
from typing import Any


def _to_bytes(val: Any) -> bytes:
    if isinstance(val, bytes):
        return val
    return str(val).encode("utf-8")


class InMemoryRedisPool:
    """Lightweight async in-memory replacement for ARQ/redis-py pool when REDIS_URL=memory://."""

    def __init__(self) -> None:
        self._kv: dict[str, bytes] = {}
        self._expirations: dict[str, float] = {}
        self._hashes: dict[str, dict[bytes, bytes]] = {}
        self._sets: dict[str, set[bytes]] = {}

    def _evict_if_expired(self, key: str) -> None:
        exp = self._expirations.get(key)
        if exp is not None and time.monotonic() >= exp:
            self._expirations.pop(key, None)
            self._kv.pop(key, None)
            self._hashes.pop(key, None)
            self._sets.pop(key, None)

    async def get(self, key: str) -> bytes | None:
        """Return the raw bytes stored for ``key``, or ``None`` if absent or expired."""
        self._evict_if_expired(key)
        return self._kv.get(key)

    async def getdel(self, key: str) -> bytes | None:
        """Atomically fetch and remove ``key``, returning its bytes or ``None``."""
        self._evict_if_expired(key)
        self._expirations.pop(key, None)
        return self._kv.pop(key, None)

    async def set(self, key: str, value: Any, *args: Any, **kwargs: Any) -> bool:
        """Store ``value`` at ``key`` with optional ``nx``, ``ex``, or ``px`` semantics."""
        self._evict_if_expired(key)
        if kwargs.get("nx") and key in self._kv:
            return False
        self._kv[key] = _to_bytes(value)
        ex = kwargs.get("ex")
        px = kwargs.get("px")
        if ex is not None:
            self._expirations[key] = time.monotonic() + float(ex)
        elif px is not None:
            self._expirations[key] = time.monotonic() + (float(px) / 1000.0)
        else:
            self._expirations.pop(key, None)
        return True

    async def setex(self, key: str, ttl: int, value: Any) -> bool:
        """Store ``value`` at ``key`` with a ``ttl`` in seconds."""
        self._kv[key] = _to_bytes(value)
        self._expirations[key] = time.monotonic() + float(ttl)
        return True

    async def expire(self, key: str, ttl: int) -> bool:
        """Set a ``ttl`` in seconds on an existing key; return ``True`` if the key exists."""
        self._evict_if_expired(key)
        if key in self._kv or key in self._hashes or key in self._sets:
            self._expirations[key] = time.monotonic() + float(ttl)
            return True
        return False

    async def delete(self, *keys: str) -> int:
        """Delete one or more keys and return the number of keys removed."""
        removed = 0
        for k in keys:
            self._evict_if_expired(k)
            removed += int(k in self._kv or k in self._hashes or k in self._sets)
            self._expirations.pop(k, None)
            self._kv.pop(k, None)
            self._hashes.pop(k, None)
            self._sets.pop(k, None)
        return removed

    async def hset(
        self,
        name: str,
        key: str | None = None,
        value: Any = None,
        mapping: dict[Any, Any] | None = None,
    ) -> int:
        """Set one or more field/value pairs in hash ``name`` and return the count set."""
        bucket = self._hashes.setdefault(name, {})
        count = 0
        if key is not None and value is not None:
            bucket[_to_bytes(key)] = _to_bytes(value)
            count += 1
        if mapping:
            for mk, mv in mapping.items():
                bucket[_to_bytes(mk)] = _to_bytes(mv)
                count += 1
        return count

    async def hget(self, name: str, key: str) -> bytes | None:
        """Return the raw bytes for ``key`` in hash ``name``, or ``None``."""
        return self._hashes.get(name, {}).get(_to_bytes(key))

    async def hgetall(self, name: str) -> dict[bytes, bytes]:
        """Return a copy of all field/value byte pairs in hash ``name``."""
        return dict(self._hashes.get(name, {}))

    async def hdel(self, name: str, *keys: str) -> int:
        """Remove ``keys`` from hash ``name`` and return how many fields were deleted."""
        bucket = self._hashes.get(name, {})
        removed = 0
        for k in keys:
            if _to_bytes(k) in bucket:
                del bucket[_to_bytes(k)]
                removed += 1
        return removed

    async def hexists(self, name: str, key: str) -> bool:
        """Return ``True`` if ``key`` exists in hash ``name``."""
        return _to_bytes(key) in self._hashes.get(name, {})

    async def sadd(self, name: str, *values: Any) -> int:
        """Add ``values`` to set ``name`` and return the number of new members added."""
        s = self._sets.setdefault(name, set())
        before = len(s)
        for v in values:
            s.add(_to_bytes(v))
        return len(s) - before

    async def srem(self, name: str, *values: Any) -> int:
        """Remove ``values`` from set ``name`` and return the number of members removed."""
        s = self._sets.get(name, set())
        before = len(s)
        for v in values:
            s.discard(_to_bytes(v))
        return before - len(s)

    async def smembers(self, name: str) -> builtins.set[bytes]:
        """Return a copy of all byte members in set ``name``."""
        return set(self._sets.get(name, set()))

    async def sismember(self, name: str, value: Any) -> bool:
        """Return ``True`` if ``value`` is a member of set ``name``."""
        return _to_bytes(value) in self._sets.get(name, set())

    async def publish(self, channel: str, message: Any) -> int:
        """No-op publish returning ``0`` subscribers in single-process fallback mode."""
        _ = (channel, message)
        return 0

    def pubsub(self) -> Any:
        """Return a no-op in-memory pub/sub handle."""
        return _InMemoryPubSub()

    async def close(self) -> None:
        """No-op close hook matching the async Redis client interface."""
        return


class _InMemoryPubSub:
    async def subscribe(self, *channels: str) -> None:
        _ = channels

    async def unsubscribe(self, *channels: str) -> None:
        _ = channels

    async def listen(self) -> Any:
        empty: tuple[Any, ...] = ()
        for item in empty:
            yield item
