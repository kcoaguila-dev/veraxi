"""Regression tests for second-hop SSRF, SearXNG timeout parsing, raw doc isolation, and migration 010."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.security.ssrf import SsrfBlockedError, fetch_external_url_safe


def test_fetch_external_url_safe_blocks_redirect_to_internal_ip():
    redirect_resp = MagicMock(spec=httpx.Response)
    redirect_resp.status_code = 302
    redirect_resp.headers = {"location": "http://169.254.169.254/latest/meta-data/"}
    redirect_resp.is_redirect = True

    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.stream.return_value.__enter__.return_value = redirect_resp

    def _fake_resolve(host: str) -> list[str]:
        if host == "public.example.com":
            return ["93.184.216.34"]
        return ["169.254.169.254"]

    with (
        patch("backend.security.ssrf._resolve", side_effect=_fake_resolve),
        patch("backend.security.ssrf.httpx.Client", return_value=mock_client),
        pytest.raises(SsrfBlockedError),
    ):
        fetch_external_url_safe("https://public.example.com/start", allow_private=False)


def test_searxng_non_numeric_timeout_does_not_raise():
    from backend.mcp_server.tools.search_providers import SearXNGProvider

    provider = SearXNGProvider()
    with (
        patch("backend.security.ssrf._resolve", return_value=["93.184.216.34"]),
        patch(
            "backend.mcp_server.tools.search_providers.fetch_external_url_safe",
            return_value=(b'{"results": []}', "application/json", "https://searx.example.com/search"),
        ) as mock_fetch,
    ):
        res = provider.search(
            "veraxi",
            "en",
            5,
            {"searxng_url": "https://searx.example.com/search", "_timeout": "not-a-number"},
        )
    assert res == []
    assert mock_fetch.called
    assert mock_fetch.call_args.kwargs["timeout"] == 10


def test_raw_document_blocks_cross_tenant_read(tmp_path, monkeypatch):
    import backend.api_gateway as gw
    from backend.config import get_config

    cfg = get_config()
    gw_cfg = gw.config
    orig = (cfg.auth_enabled, gw_cfg.auth_enabled)
    cfg.auth_enabled = True
    gw_cfg.auth_enabled = True

    monkeypatch.chdir(tmp_path)
    uploads_a = tmp_path / "uploads" / "tenant_a"
    uploads_a.mkdir(parents=True)
    secret_file = uploads_a / "secret.pdf"
    secret_file.write_bytes(b"%PDF-1.4 tenant-a-secret")

    class _FakeRedis:
        async def hgetall(self, key: str):
            return {}

    gw.app.state.redis = _FakeRedis()
    gw.app.dependency_overrides[gw.get_tenant_id] = lambda: "tenant_b"
    try:
        client = TestClient(gw.app)
        resp = client.get("/api/documents/raw", params={"path": "tenant_a/secret.pdf"})
        assert resp.status_code == 404
    finally:
        gw.app.dependency_overrides.clear()
        cfg.auth_enabled, gw_cfg.auth_enabled = orig


def test_migration_010_uses_not_valid_and_individual_check_guards():
    mig = Path(__file__).resolve().parents[1] / "migrations" / "010_rls_hardening.sql"
    sql = mig.read_text(encoding="utf-8")
    assert "NOT VALID" in sql
    assert "VALIDATE CONSTRAINT fk_gh_app_repos_installation" in sql
    for chk in (
        "chk_sandbox_cpu",
        "chk_sandbox_mem",
        "chk_sandbox_disk",
        "chk_sandbox_max_sec",
    ):
        assert f"conname = '{chk}'" in sql
