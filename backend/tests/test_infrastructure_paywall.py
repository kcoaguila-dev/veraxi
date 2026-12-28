"""Regression tests for surgical HTTP 402 infrastructure paywall gating."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


class _FakeRedis:
    def __init__(self, subscribed: bool = False):
        self._subscribed = subscribed

    async def get(self, key: str):
        if key.endswith(":subscription_status"):
            return b"true" if self._subscribed else b"false"
        return None

    async def setex(self, key: str, ttl: int, value: str):
        return True


@pytest.fixture
def enterprise_free_client():
    import backend.api_gateway as gw
    from backend.config import get_config

    cfg = get_config()
    orig = (
        cfg.is_enterprise,
        cfg.auth_enabled,
        gw.config.is_enterprise,
        gw.config.auth_enabled,
    )
    cfg.is_enterprise = gw.config.is_enterprise = True
    cfg.auth_enabled = gw.config.auth_enabled = True
    gw.app.state.redis = _FakeRedis(subscribed=False)
    gw.app.dependency_overrides[gw.get_tenant_id] = lambda: "free_tenant_123"
    try:
        yield TestClient(gw.app)
    finally:
        gw.app.dependency_overrides.clear()
        (
            cfg.is_enterprise,
            cfg.auth_enabled,
            gw.config.is_enterprise,
            gw.config.auth_enabled,
        ) = orig


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/v1/code/repos", None),
        ("POST", "/api/v1/code/ingest", {"repo_path": "/app/data/demo"}),
        ("GET", "/api/v1/corpus/briefing", None),
        ("POST", "/api/v1/dbt/ingest", {"manifest": {"nodes": {}}}),
        (
            "POST",
            "/api/v1/github-app/index",
            {"installation_id": 1, "repo_full_name": "acme/repo"},
        ),
        ("POST", "/api/v1/sandboxes/test", {}),
    ],
)
def test_free_tier_enterprise_user_receives_402_on_infra_routes(
    enterprise_free_client, method, path, body
):
    resp = enterprise_free_client.request(method, path, json=body)
    assert resp.status_code == 402, f"{method} {path} returned {resp.status_code}: {resp.text}"


def test_reverse_states_remain_accessible_without_402(enterprise_free_client):
    with patch("backend.api_gateway._get_supabase", return_value=None):
        resp_gh = enterprise_free_client.delete("/api/v1/github-app/repos/acme/repo")
        assert resp_gh.status_code != 402

        resp_sb = enterprise_free_client.delete(
            "/api/v1/sandboxes/sessions/00000000-0000-0000-0000-000000000000"
        )
        assert resp_sb.status_code != 402

    resp_acp = enterprise_free_client.post("/api/acp/sessions/nonexistent/cancel")
    assert resp_acp.status_code != 402
