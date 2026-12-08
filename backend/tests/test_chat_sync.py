"""Tests for $0 cross-device chat sync: Redis version ETag (304) and SSE hardening."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from backend.routes.chat import (
    _notify_thread_message_mutation,
    notify_sync_event,
    register_chat_routes,
)


class _FakeRedis:
    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.sets: dict[str, set[bytes]] = {}
        self.hashes: dict[str, dict[bytes, bytes]] = {}
        self.published: list[tuple[str, str]] = []

    async def get(self, key: str):
        val = self.kv.get(key)
        return val.encode("utf-8") if val is not None else None

    async def incr(self, key: str) -> int:
        nxt = int(self.kv.get(key, "0")) + 1
        self.kv[key] = str(nxt)
        return nxt

    async def publish(self, channel: str, payload: str) -> int:
        self.published.append((channel, payload))
        return 1

    async def smembers(self, key: str):
        return self.sets.get(key, set())

    async def sismember(self, key: str, member: str) -> bool:
        return member.encode("utf-8") in self.sets.get(key, set())

    async def sadd(self, key: str, member: str) -> int:
        s = self.sets.setdefault(key, set())
        b = member.encode("utf-8")
        before = len(s)
        s.add(b)
        return 1 if len(s) > before else 0

    async def srem(self, key: str, member: str) -> int:
        s = self.sets.setdefault(key, set())
        b = member.encode("utf-8")
        if b in s:
            s.remove(b)
            return 1
        return 0

    async def hgetall(self, key: str):
        return self.hashes.get(key, {})

    async def hset(self, key: str, field: str, value: str) -> int:
        h = self.hashes.setdefault(key, {})
        h[field.encode("utf-8")] = value.encode("utf-8")
        return 1

    async def hdel(self, key: str, field: str) -> int:
        h = self.hashes.setdefault(key, {})
        return 1 if h.pop(field.encode("utf-8"), None) is not None else 0


def _build_test_app(redis_client: _FakeRedis, *, live_sse: bool = True) -> FastAPI:
    app = FastAPI()
    app.state.redis = redis_client
    router = APIRouter()
    cfg = SimpleNamespace(
        chat_live_sync_sse=live_sse,
        rate_limit_chat="100/minute",
        postgres_url="",
    )

    class _NoopLimiter:
        def limit(self, *_args, **_kwargs):
            def _dec(fn):
                return fn

            return _dec

    register_chat_routes(
        router,
        get_tenant_id=lambda: "tenant-1",
        verify_infrastructure_access=AsyncMock(),
        limiter=_NoopLimiter(),
        config=cfg,
    )
    app.include_router(router)
    return app


@pytest.mark.asyncio
async def test_notify_sync_event_increments_version_and_publishes():
    redis = _FakeRedis()
    await notify_sync_event(redis, "tenant-1", "thread_created", {"thread_id": "t1"})
    await notify_sync_event(redis, "tenant-1", "thread_renamed", {"thread_id": "t1"})

    assert redis.kv["tenant:tenant-1:threads_version"] == "2"
    assert len(redis.published) == 2
    channel, raw = redis.published[-1]
    assert channel == "tenant:tenant-1:sync_events"
    payload = json.loads(raw)
    assert payload["event"] == "thread_renamed"
    assert payload["version"] == "2"
    assert payload["data"] == {"thread_id": "t1"}


def test_list_threads_etag_returns_304_and_invalidates_on_rename():
    redis = _FakeRedis()
    redis.sets["tenant:tenant-1:threads"] = {b"t1"}
    redis.hashes["tenant:tenant-1:thread_titles"] = {b"t1": b"Initial"}
    redis.kv["tenant:tenant-1:threads_version"] = "5"

    app = _build_test_app(redis)
    client = TestClient(app)

    r1 = client.get("/api/chat/threads")
    assert r1.status_code == 200
    etag1 = r1.headers.get("etag")
    assert etag1 is not None
    assert r1.json()["threads"][0]["title"] == "Initial"

    # Unchanged -> 304 Not Modified
    r2 = client.get("/api/chat/threads", headers={"If-None-Match": etag1})
    assert r2.status_code == 304

    # Rename mutates version -> new ETag & 200 OK
    rename = client.put("/api/chat/threads/t1/title", json={"title": "Updated Title"})
    assert rename.status_code == 200
    assert redis.kv["tenant:tenant-1:threads_version"] == "6"

    r3 = client.get("/api/chat/threads", headers={"If-None-Match": etag1})
    assert r3.status_code == 200
    assert r3.headers.get("etag") != etag1
    assert r3.json()["threads"][0]["title"] == "Updated Title"


def test_chat_sync_returns_204_when_live_sse_disabled():
    redis = _FakeRedis()
    app = _build_test_app(redis, live_sse=False)
    client = TestClient(app)

    resp = client.get("/api/chat/sync")
    assert resp.status_code == 204


def test_delete_and_duplicate_thread_invalidate_etag_and_publish():
    redis = _FakeRedis()
    redis.sets["tenant:tenant-1:threads"] = {b"t1"}
    redis.hashes["tenant:tenant-1:thread_titles"] = {b"t1": b"Original"}
    redis.kv["tenant:tenant-1:threads_version"] = "1"

    app = _build_test_app(redis)
    client = TestClient(app)

    dup = client.post("/api/chat/threads/t1/duplicate")
    assert dup.status_code == 200
    assert redis.kv["tenant:tenant-1:threads_version"] == "2"
    assert any(
        json.loads(raw)["event"] == "thread_created" for _, raw in redis.published
    )

    dele = client.delete("/api/chat/threads/t1")
    assert dele.status_code == 200
    assert redis.kv["tenant:tenant-1:threads_version"] == "3"
    assert any(
        json.loads(raw)["event"] == "thread_deleted" for _, raw in redis.published
    )


@pytest.mark.asyncio
async def test_notify_thread_message_mutation_bumps_timestamp_and_publishes():
    redis = _FakeRedis()
    await _notify_thread_message_mutation(
        redis, "tenant-1", "t9", event_type="message_added"
    )

    assert b"t9" in redis.hashes["tenant:tenant-1:thread_timestamps"]
    assert redis.kv["tenant:tenant-1:threads_version"] == "1"
    assert len(redis.published) == 1
    payload = json.loads(redis.published[0][1])
    assert payload["event"] == "message_added"
    assert payload["data"] == {"thread_id": "t9"}


def test_import_threads_publishes_only_when_threads_imported(monkeypatch):
    from contextlib import asynccontextmanager

    from backend.routes import chat as chat_routes
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    class _FakeMemory:
        async def aget_tuple(self, _cfg):
            return None

    class _FakeCompiledApp:
        async def aupdate_state(self, _cfg, _values):
            return None

    class _FakeWorkflow:
        def compile(self, checkpointer=None):
            return _FakeCompiledApp()

    @asynccontextmanager
    async def _fake_saver(_conn_str):
        yield _FakeMemory()

    monkeypatch.setattr(
        AsyncPostgresSaver, "from_conn_string", staticmethod(_fake_saver)
    )
    monkeypatch.setattr(
        chat_routes,
        "setup_postgres_checkpointer_once",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(chat_routes, "_get_workflow", lambda: _FakeWorkflow())
    monkeypatch.setattr(
        "backend.config.get_config",
        lambda: SimpleNamespace(postgres_url="postgresql://mock"),
    )

    redis = _FakeRedis()
    app = _build_test_app(redis)
    client = TestClient(app)

    empty = client.post("/api/chat/threads/import", json={"threads": []})
    assert empty.status_code == 200
    assert empty.json() == {"imported": 0, "skipped": 0}
    assert len(redis.published) == 0

    non_empty = client.post(
        "/api/chat/threads/import",
        json={
            "threads": [
                {
                    "thread_id": "imp-1",
                    "title": "Imported Mobile Chat",
                    "timestamp": 1700000000,
                    "messages": [],
                }
            ]
        },
    )
    assert non_empty.status_code == 200
    assert non_empty.json()["imported"] == 1
    assert redis.kv["tenant:tenant-1:threads_version"] == "1"
    assert any(
        json.loads(raw)["event"] == "thread_created" for _, raw in redis.published
    )
