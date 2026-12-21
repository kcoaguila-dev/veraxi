"""Wave 1 AppSec regression tests — Cross-Tenant IDORs & Shared-State Isolation.

Verifies fixes for:
- C-9: Cross-tenant IDORs on Sandbox pause/delete/approve, ACP permission/cancel/close,
       Chat thread delete/edit, and Qdrant link backpropagation/hydration
- H-2: Cross-tenant Neo4j relationship deletion (r.tenant_id IS NULL)
- H-3: Cross-tenant TTS audio cache theft via glob wildcard
- H-4: Shared global LRU Neo4j/Qdrant driver cache eviction DoS via BYOD headers
- M-3: handle_read_schema missing tenant_id; fail-open delete_vector / update_document
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient


@pytest.mark.asyncio
async def test_acp_broker_blocks_cross_tenant_permission_cancel_close():
    from backend.acp.broker import AcpSessionBroker

    broker = AcpSessionBroker()
    broker._session_tenants["sess-1"] = "tenant-a"
    broker.local_driver = MagicMock()
    broker.local_driver.resolve_permission = AsyncMock(return_value=True)
    broker.local_driver.cancel_session_turn = AsyncMock(return_value=True)
    broker.local_driver.close_session = AsyncMock(return_value=None)

    assert await broker.resolve_permission("tenant-b", "sess-1", "req-1", "allow_session") is False
    assert await broker.cancel_session("tenant-b", "sess-1") is False
    assert await broker.close_session("sess-1", tenant_id="tenant-b") is False

    broker.local_driver.resolve_permission.assert_not_awaited()
    broker.local_driver.cancel_session_turn.assert_not_awaited()
    broker.local_driver.close_session.assert_not_awaited()


def test_sandbox_pause_delete_approve_reject_cross_tenant_idor():
    import backend.api_gateway as gw
    from backend.config import get_config

    cfg = get_config()
    gw_cfg = gw.config
    orig_auth = (cfg.auth_enabled, gw_cfg.auth_enabled)
    orig_internal = (cfg.internal_service_key, gw_cfg.internal_service_key)
    cfg.auth_enabled = gw_cfg.auth_enabled = True
    cfg.internal_service_key = gw_cfg.internal_service_key = "wave1-internal-key"

    fake_info = MagicMock(tenant_id="tenant-a")
    fake_provider = MagicMock()
    fake_mgr = MagicMock()
    fake_mgr.get_session.return_value = (fake_provider, fake_info)
    fake_mgr.pause_session = AsyncMock()
    fake_mgr.stop_session = AsyncMock()
    fake_mgr.approve_session = MagicMock()

    headers_b = {
        "X-Tenant-Id": "tenant-b",
        "X-Internal-Token": "wave1-internal-key",
    }
    try:
        with (
            patch("backend.routes.sandboxes.SandboxManager", return_value=fake_mgr),
            patch("backend.routes.sandboxes.store.get_session", return_value=None),
            TestClient(gw.app, raise_server_exceptions=False) as client,
        ):
            r1 = client.post("/api/v1/sandboxes/sessions/s1/pause", headers=headers_b)
            r2 = client.delete("/api/v1/sandboxes/sessions/s1", headers=headers_b)
            r3 = client.post(
                "/api/v1/sandboxes/sessions/s1/approve",
                headers=headers_b,
                json={"approve": True, "tool_name": "sandbox_exec"},
            )
            assert r1.status_code == 404
            assert r2.status_code == 404
            assert r3.status_code == 404
            fake_mgr.pause_session.assert_not_awaited()
            fake_mgr.stop_session.assert_not_awaited()
            fake_mgr.approve_session.assert_not_called()
    finally:
        cfg.auth_enabled, gw_cfg.auth_enabled = orig_auth
        cfg.internal_service_key, gw_cfg.internal_service_key = orig_internal


def test_delete_thread_requires_tenant_ownership():
    import backend.api_gateway as gw
    from backend.config import get_config

    cfg = get_config()
    gw_cfg = gw.config
    orig_auth = (cfg.auth_enabled, gw_cfg.auth_enabled)
    orig_internal = (cfg.internal_service_key, gw_cfg.internal_service_key)
    cfg.auth_enabled = gw_cfg.auth_enabled = True
    cfg.internal_service_key = gw_cfg.internal_service_key = "wave1-internal-key"
    try:
        with (
            patch("backend.routes.chat._delete_postgres_checkpoints", new=AsyncMock()) as mock_del,
            TestClient(gw.app, raise_server_exceptions=False) as client,
        ):
            resp = client.delete(
                "/api/chat/threads/victim-thread-123",
                headers={
                    "X-Tenant-Id": "tenant-b",
                    "X-Internal-Token": "wave1-internal-key",
                },
            )
            assert resp.status_code == 404
            mock_del.assert_not_awaited()
    finally:
        cfg.auth_enabled, gw_cfg.auth_enabled = orig_auth
        cfg.internal_service_key, gw_cfg.internal_service_key = orig_internal


def test_tts_get_audio_rejects_glob_wildcard():
    import backend.api_gateway as gw
    from backend.config import get_config

    cfg = get_config()
    gw_cfg = gw.config
    orig_auth = (cfg.auth_enabled, gw_cfg.auth_enabled)
    orig_internal = (cfg.internal_service_key, gw_cfg.internal_service_key)
    cfg.auth_enabled = gw_cfg.auth_enabled = True
    cfg.internal_service_key = gw_cfg.internal_service_key = "wave1-internal-key"
    try:
        with TestClient(gw.app, raise_server_exceptions=False) as client:
            resp = client.get(
                "/api/chat/audio/*",
                headers={
                    "X-Tenant-Id": "tenant-b",
                    "X-Internal-Token": "wave1-internal-key",
                },
            )
            assert resp.status_code in (400, 404)
    finally:
        cfg.auth_enabled, gw_cfg.auth_enabled = orig_auth
        cfg.internal_service_key, gw_cfg.internal_service_key = orig_internal


def test_qdrant_backpropagate_and_hydrate_ignore_foreign_tenant_points():
    from backend.mcp_server.tools.query_graph import _hydrate_graph_hits_from_qdrant
    from backend.storage.graph_operations import _backpropagate_links_to_qdrant

    fake_qdrant = MagicMock()
    fake_qdrant.get_points.return_value = [
        {"id": "pt-victim", "payload": {"tenant_id": "tenant-victim", "text": "SECRET"}},
        {"id": "pt-own", "payload": {"tenant_id": "tenant-a", "text": "OK"}},
    ]
    cfg = MagicMock(qdrant_collection_name="veraxi_docs")

    with patch("backend.storage.qdrant_client.QdrantStorageClient.from_config", return_value=fake_qdrant):
        _backpropagate_links_to_qdrant(
            cfg,
            {"pt-victim": (["n1"], ["E1"]), "pt-own": (["n2"], ["E2"])},
            tenant_id="tenant-a",
        )
        call_kwargs = fake_qdrant.batch_set_payloads.call_args.kwargs
        assert "pt-victim" not in call_kwargs["payload_by_point_id"]
        assert "pt-own" in call_kwargs["payload_by_point_id"]

        hits = [
            MagicMock(id="pt-victim", payload={}),
            MagicMock(id="pt-own", payload={}),
        ]
        _hydrate_graph_hits_from_qdrant(cfg, hits, tenant_id="tenant-a")
        assert "text" not in hits[0].payload
        assert hits[1].payload.get("text") == "OK"


def test_delete_vector_and_update_document_fail_closed_on_missing_tenant_id():
    from backend.mcp_server.tools.delete_vector import delete_vector
    from backend.mcp_server.tools.update_document import update_document_metadata

    fake_qdrant = MagicMock()
    fake_qdrant.get_points.return_value = [{"id": "pt-unowned", "payload": {"text": "orphan"}}]

    with (
        patch("backend.mcp_server.tools.delete_vector.QdrantStorageClient.from_config", return_value=fake_qdrant),
        patch("backend.mcp_server.tools.update_document.QdrantStorageClient.from_config", return_value=fake_qdrant),
    ):
        res_del = delete_vector("pt-unowned", tenant_id="tenant-a")
        assert "Unauthorized" in res_del
        fake_qdrant.delete_points.assert_not_called()

        res_upd = update_document_metadata("pt-unowned", {"title": "hijack"}, tenant_id="tenant-a")
        assert "Unauthorized" in res_upd
        fake_qdrant.client.set_payload.assert_not_called()


def test_purge_cooccurrence_relationships_scopes_endpoints_by_tenant():
    from backend.storage.graph_operations import purge_cooccurrence_relationships

    fake_neo4j = MagicMock()
    fake_neo4j.execute_write.return_value = [{"deleted_count": 0}]
    with patch("backend.storage.graph_operations.Neo4jStorageClient.from_config", return_value=fake_neo4j):
        purge_cooccurrence_relationships(tenant_id="tenant-a")
        assert fake_neo4j.execute_write.called
        query = fake_neo4j.execute_write.call_args.args[0]
        assert "IS NULL" not in query
        assert "tenant_id: $tenant_id" in query


def test_handle_read_schema_passes_tenant_id():
    from backend.mcp_server.context import tenant_context
    from backend.mcp_server.server import handle_read_schema

    tok = tenant_context.set("tenant-xyz")
    try:
        with patch("backend.mcp_server.server.get_graph_schema", return_value=[]) as mock_schema:
            handle_read_schema()
            mock_schema.assert_called_once_with(tenant_id="tenant-xyz")
    finally:
        tenant_context.reset(tok)


def test_byod_lru_cache_does_not_evict_hosted_driver_or_client():
    from backend.storage.neo4j_client import (
        _DRIVER_CACHE,
        _cache_put_driver,
        close_all_neo4j_drivers,
    )
    from backend.storage.qdrant_client import (
        _CLIENT_CACHE,
        _cache_put_client,
        close_all_qdrant_clients,
    )

    close_all_neo4j_drivers()
    close_all_qdrant_clients()
    hosted_driver = MagicMock()
    hosted_client = MagicMock()
    _cache_put_driver(("bolt://hosted:7687", "neo4j", "pw"), hosted_driver, pinned=True)
    _cache_put_client(("http://hosted:6333", "key"), hosted_client, pinned=True)

    for i in range(40):
        _cache_put_driver((f"bolt://byod-{i}:7687", "neo4j", "pw"), MagicMock())
        _cache_put_client((f"http://byod-{i}:6333", None), MagicMock())

    hosted_driver.close.assert_not_called()
    hosted_client.close.assert_not_called()
    assert ("bolt://hosted:7687", "neo4j", "pw") not in _DRIVER_CACHE
    assert ("http://hosted:6333", "key") not in _CLIENT_CACHE
    close_all_neo4j_drivers()
    close_all_qdrant_clients()
