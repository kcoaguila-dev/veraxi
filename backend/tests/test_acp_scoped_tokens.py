"""Tests for short-lived, single-tenant MCP scoped tokens (ADR-0005)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.acp.broker import AcpSessionBroker
from backend.config import get_config


@pytest.fixture
def auth_enabled_env(monkeypatch):
    import backend.api_gateway as gw

    cfg = get_config()
    gw_cfg = gw.config
    orig = (
        cfg.auth_enabled,
        cfg.is_enterprise,
        cfg.internal_service_key,
        gw_cfg.auth_enabled,
        gw_cfg.is_enterprise,
        gw_cfg.internal_service_key,
    )
    for c in (cfg, gw_cfg):
        c.auth_enabled = True
        c.is_enterprise = True
        c.internal_service_key = "test-internal-service-key-32bytes!!"
    yield cfg
    (
        cfg.auth_enabled,
        cfg.is_enterprise,
        cfg.internal_service_key,
        gw_cfg.auth_enabled,
        gw_cfg.is_enterprise,
        gw_cfg.internal_service_key,
    ) = orig


def test_mint_and_verify_mcp_scoped_token(auth_enabled_env):
    from backend.security.scoped_tokens import (
        ScopedTokenError,
        mint_mcp_scoped_token,
        revoke_mcp_scoped_token,
        verify_mcp_scoped_token,
    )

    token, jti, exp = mint_mcp_scoped_token("tenant-abc", ttl_sec=300)
    assert token.startswith("vxs_")
    assert verify_mcp_scoped_token(token) == "tenant-abc"

    # Tampered signature is rejected
    tampered = token[:-4] + ("aaaa" if not token.endswith("aaaa") else "bbbb")
    with pytest.raises(ScopedTokenError):
        verify_mcp_scoped_token(tampered)

    # Revoked token is immediately rejected
    revoke_mcp_scoped_token(jti, exp)
    with pytest.raises(ScopedTokenError):
        verify_mcp_scoped_token(token)


def test_expired_mcp_scoped_token_is_rejected(auth_enabled_env):
    from backend.security.scoped_tokens import (
        ScopedTokenError,
        mint_mcp_scoped_token,
        verify_mcp_scoped_token,
    )

    token, _, _ = mint_mcp_scoped_token("tenant-expired", ttl_sec=-1)
    with pytest.raises(ScopedTokenError):
        verify_mcp_scoped_token(token)


def test_acp_broker_mints_scoped_bearer_when_auth_enabled(auth_enabled_env):
    from backend.security.scoped_tokens import verify_mcp_scoped_token

    broker = AcpSessionBroker()
    servers = broker._build_veraxi_mcp_servers("tenant-acp-1", attach_veraxi_mcp=True)
    assert len(servers) == 1
    headers = servers[0]["headers"]
    assert "x-internal-token" not in headers
    assert "x-tenant-id" not in headers
    auth = headers.get("Authorization", "")
    assert auth.startswith("Bearer vxs_")
    assert verify_mcp_scoped_token(auth[7:]) == "tenant-acp-1"


def test_mcp_endpoint_accepts_scoped_token_and_ignores_forged_tenant_header(
    auth_enabled_env,
):
    from backend.api_gateway import app
    from backend.security.scoped_tokens import (
        mint_mcp_scoped_token,
        revoke_mcp_scoped_token,
    )

    token, jti, exp = mint_mcp_scoped_token("tenant-real", ttl_sec=300)
    with TestClient(app) as client:
        # /mcp should NOT return 401 for a valid vxs_ token
        resp = client.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {token}",
                "X-Tenant-Id": "tenant-attacker",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        )
        assert resp.status_code != 401

        # Non-MCP routes MUST reject vxs_ tokens (least privilege)
        admin_resp = client.get(
            "/api/admin/stats",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert admin_resp.status_code == 401

        # After revocation, /mcp rejects the token with 401
        revoke_mcp_scoped_token(jti, exp)
        revoked_resp = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {token}"},
            json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
        )
        assert revoked_resp.status_code == 401
