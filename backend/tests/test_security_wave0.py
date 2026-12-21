"""Wave 0 (P0 Emergency) AppSec regression tests.

Verifies fixes for:
- C-1: Unauthenticated X-Tenant-Id bypass on /mcp and /messages
- C-2 / H-1: Supabase RLS hardening migration (010_rls_hardening.sql)
- C-3: run_code.py bytes-path sandbox escape & unaudited destructive os.* calls
- C-4 / C-5 / M-4: Server LFI via mcp_ingest_document, /api/admin/ingest/url,
  repo_files.py, and vuln_tools.py
- C-6: Process-global os.environ LangSmith telemetry exfiltration
- C-7: Unauthenticated GET /api/documents/raw disclosure
- C-8: INTERNAL_SERVICE_KEY defaulting to SUPABASE_SERVICE_KEY
- C-16: Unauthenticated /api/admin/schema/auto-generate & fail-open github-webhook
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


def test_internal_service_key_does_not_default_to_supabase_service_key(monkeypatch):
    from backend.config import Config

    monkeypatch.delenv("INTERNAL_SERVICE_KEY", raising=False)
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "sb_super_secret_role_key")
    cfg = Config.from_env()
    assert cfg.internal_service_key == ""


def test_run_code_blocks_bytes_path_read():
    from backend.mcp_server.tools.run_code import execute_python_code

    res = execute_python_code(
        'with open(b"/etc/passwd", "rb") as f:\n    print(f.read().decode())'
    )
    assert res["exit_code"] != 0
    assert "root:" not in (res.get("stdout") or "")


def test_run_code_blocks_destructive_os_unlink():
    from backend.mcp_server.tools.run_code import execute_python_code

    res = execute_python_code('import os\nos.unlink("/tmp/veraxi_should_not_unlink")')
    assert res["exit_code"] != 0
    assert "PermissionError" in (res.get("stderr") or "")


def test_apply_observability_settings_does_not_mutate_os_environ(monkeypatch):
    from backend.mcp_server.orchestrator import _apply_observability_settings

    monkeypatch.delenv("LANGCHAIN_API_KEY", raising=False)
    monkeypatch.delenv("LANGCHAIN_TRACING_V2", raising=False)

    _apply_observability_settings(
        {
            "observability": {
                "langsmith_enabled": True,
                "langsmith_api_key": "lsv2_attacker_key",
            }
        }
    )
    assert os.environ.get("LANGCHAIN_API_KEY") != "lsv2_attacker_key"


def test_mcp_ingest_document_blocks_arbitrary_server_file_path():
    from backend.mcp_server.tools.ingest_document import mcp_ingest_document

    res = mcp_ingest_document(tenant_id="tenant-a", file_path="/etc/passwd")
    assert "error" in res
    assert "disabled" in res["error"].lower() or "forbidden" in res["error"].lower()


def test_mcp_get_ingest_status_rejects_traversal_job_id():
    from backend.mcp_server.tools.ingest_document import mcp_get_ingest_status

    res = mcp_get_ingest_status("tenant-a", "../../admin/sources")
    assert "error" in res
    assert "invalid" in res["error"].lower()


def test_vuln_report_rejects_arbitrary_repo_path(monkeypatch):
    from backend.mcp_server.tools.vuln_tools import vuln_report

    monkeypatch.delenv("VERAXI_CODE_ROOTS", raising=False)
    res = vuln_report(tenant_id="tenant-a", repo_path="/etc")
    assert res.get("dependencies_checked", 0) == 0
    assert "error" in res


def test_repo_files_blocks_secret_paths_and_cwd_in_enterprise(monkeypatch):
    from backend.services.repo_files import allowed_code_roots, is_secret_file_path

    assert is_secret_file_path("backend/.env") is True
    assert is_secret_file_path(".env.production") is True
    assert is_secret_file_path("keys/server.pem") is True
    assert is_secret_file_path("src/main.py") is False

    from backend.config import get_config

    cfg = get_config()
    orig_ent = cfg.is_enterprise
    cfg.is_enterprise = True
    try:
        monkeypatch.delenv("VERAXI_CODE_ROOTS", raising=False)
        roots = allowed_code_roots()
        assert os.path.realpath(os.getcwd()) not in roots
    finally:
        cfg.is_enterprise = orig_ent


def test_010_rls_hardening_migration_exists_and_revokes_tables():
    mig = Path(__file__).resolve().parents[1] / "migrations" / "010_rls_hardening.sql"
    assert mig.exists(), "010_rls_hardening.sql migration must exist"
    sql = mig.read_text(encoding="utf-8")
    for table in (
        "github_app_installations",
        "github_app_repos",
        "tenant_integrations",
        "tenant_sandbox_configs",
        "sandbox_sessions",
        "api_keys",
        "user_sync_data",
    ):
        assert table in sql
    assert "REVOKE ALL" in sql
    assert "handle_new_auth_user" in sql
    assert "user_memories" in sql


@pytest.fixture
def auth_client(monkeypatch):
    import backend.api_gateway as gw
    from backend.config import get_config

    cfg = get_config()
    gw_cfg = gw.config
    orig_vals = (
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
        c.internal_service_key = "test-internal-only-key"
    monkeypatch.delenv("GITHUB_WEBHOOK_SECRET", raising=False)
    try:
        with TestClient(gw.app, raise_server_exceptions=False) as client:
            yield client
    finally:
        (
            cfg.auth_enabled,
            cfg.is_enterprise,
            cfg.internal_service_key,
            gw_cfg.auth_enabled,
            gw_cfg.is_enterprise,
            gw_cfg.internal_service_key,
        ) = orig_vals


def test_mcp_streamable_rejects_unauthenticated_x_tenant_id(auth_client):
    resp = auth_client.post(
        "/mcp",
        headers={"X-Tenant-Id": "victim-tenant"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert resp.status_code == 401


def test_mcp_sse_messages_rejects_unauthenticated_x_tenant_id(auth_client):
    resp = auth_client.post(
        "/messages",
        headers={"X-Tenant-Id": "victim-tenant"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert resp.status_code == 401


def test_documents_raw_requires_auth(auth_client):
    resp = auth_client.get("/api/documents/raw", params={"path": "a"})
    assert resp.status_code == 401


def test_auto_generate_schema_requires_auth(auth_client):
    resp = auth_client.post(
        "/api/admin/schema/auto-generate",
        json={"description": "test domain"},
    )
    assert resp.status_code == 401


def test_github_push_webhook_fails_closed_when_secret_unset(auth_client):
    resp = auth_client.post(
        "/api/v1/code/github-webhook",
        headers={"X-GitHub-Event": "push"},
        json={"repository": {"full_name": "org/repo"}},
    )
    assert resp.status_code == 503


def test_ingest_url_rejects_local_file_and_metadata(auth_client):
    with patch("backend.api_gateway.verify_infrastructure_access", return_value="t1"):
        resp_file = auth_client.post(
            "/api/admin/ingest/url",
            headers={
                "X-Tenant-Id": "t1",
                "X-Internal-Token": "test-internal-only-key",
            },
            json={"url": "/etc/passwd"},
        )
        assert resp_file.status_code == 400

        resp_meta = auth_client.post(
            "/api/admin/ingest/url",
            headers={
                "X-Tenant-Id": "t1",
                "X-Internal-Token": "test-internal-only-key",
            },
            json={"url": "http://169.254.169.254/latest/meta-data/"},
        )
        assert resp_meta.status_code == 400
