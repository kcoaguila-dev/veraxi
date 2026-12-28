"""Tests for domain-separated HMAC-SHA256 document citation tokens (vxd_)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.security.scoped_tokens import (
    ScopedTokenError,
    mint_document_citation_token,
    mint_mcp_scoped_token,
    verify_document_citation_token,
    verify_mcp_scoped_token,
)


def test_document_citation_token_roundtrip_and_domain_separation(tmp_path):
    doc_a = tmp_path / "report_a.pdf"
    doc_b = tmp_path / "report_b.pdf"
    doc_a.write_bytes(b"%PDF-1.4\n%%EOF")
    doc_b.write_bytes(b"%PDF-1.4\n%%EOF")

    tok = mint_document_citation_token("tenant_a", str(doc_a), ttl_sec=300)
    assert tok.startswith("vxd_")
    assert verify_document_citation_token(tok, str(doc_a)) == "tenant_a"

    # Bound strictly to canonical path
    with pytest.raises(ScopedTokenError, match="does not match"):
        verify_document_citation_token(tok, str(doc_b))

    # Expired token rejected
    expired = mint_document_citation_token("tenant_a", str(doc_a), ttl_sec=-5)
    with pytest.raises(ScopedTokenError, match="expired"):
        verify_document_citation_token(expired, str(doc_a))

    # Domain separation: vxd_ token cannot be used as MCP vxs_ token and vice versa
    with pytest.raises(ScopedTokenError):
        verify_mcp_scoped_token(tok)
    mcp_tok, _, _ = mint_mcp_scoped_token("tenant_a")
    with pytest.raises(ScopedTokenError):
        verify_document_citation_token(mcp_tok, str(doc_a))


def test_raw_document_accepts_valid_doc_token_and_rejects_wrong_path(
    tmp_path, monkeypatch
):
    import backend.api_gateway as gw
    from backend.config import get_config

    cfg = get_config()
    gw_cfg = gw.config
    orig = (cfg.auth_enabled, gw_cfg.auth_enabled)
    cfg.auth_enabled = gw_cfg.auth_enabled = True

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    doc_a = docs_dir / "byod_doc.pdf"
    doc_b = docs_dir / "other_doc.pdf"
    doc_a.write_bytes(b"%PDF-1.4\n%%EOF")
    doc_b.write_bytes(b"%PDF-1.4\n%%EOF")
    monkeypatch.setenv("DOCUMENTS_DIR", str(docs_dir))

    tok = mint_document_citation_token("tenant_byod", str(doc_a), ttl_sec=300)
    try:
        client = TestClient(gw.app)
        # Raw browser tab: NO Authorization header, NO dependency override, AUTH_ENABLED=true
        resp_ok = client.get(
            "/api/documents/raw", params={"path": "byod_doc.pdf", "doc_token": tok}
        )
        assert resp_ok.status_code == 200
        assert resp_ok.headers.get("content-type") == "application/pdf"

        # Wrong path rejected even with valid token
        resp_wrong = client.get(
            "/api/documents/raw", params={"path": "other_doc.pdf", "doc_token": tok}
        )
        assert resp_wrong.status_code == 404

        # Without doc_token and without Authorization header -> 401
        resp_unauth = client.get(
            "/api/documents/raw", params={"path": "byod_doc.pdf"}
        )
        assert resp_unauth.status_code == 401

        # Mismatched Authorization tenant + doc_token tenant -> 404
        gw.app.dependency_overrides[gw.get_tenant_id] = lambda: "other_tenant"
        resp_mismatch = client.get(
            "/api/documents/raw",
            params={"path": "byod_doc.pdf", "doc_token": tok},
            headers={"Authorization": "Bearer dummy-header-triggers-check"},
        )
        assert resp_mismatch.status_code == 404
    finally:
        gw.app.dependency_overrides.clear()
        cfg.auth_enabled, gw_cfg.auth_enabled = orig


def test_post_documents_sign_and_proof_card_end_to_end(tmp_path, monkeypatch):
    import re
    from types import SimpleNamespace
    from urllib.parse import parse_qs, urlparse

    import backend.api_gateway as gw
    from backend.config import get_config
    from backend.mcp_server.handlers.tool_registry import _format_mcp_proof_card

    cfg = get_config()
    gw_cfg = gw.config
    orig = (cfg.auth_enabled, gw_cfg.auth_enabled)
    cfg.auth_enabled = gw_cfg.auth_enabled = True

    uploads = tmp_path / "uploads"
    tenant_dir = uploads / "tenant_a"
    other_dir = uploads / "tenant_b"
    tenant_dir.mkdir(parents=True)
    other_dir.mkdir(parents=True)
    owned_pdf = tenant_dir / "quarterly.pdf"
    other_pdf = other_dir / "secret.pdf"
    owned_pdf.write_bytes(b"%PDF-1.4\n%%EOF")
    other_pdf.write_bytes(b"%PDF-1.4\n%%EOF")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DOCUMENTS_DIR", str(tenant_dir))

    # 1. Proof card with tenant_id mints a working doc_token URL
    hits = [
        SimpleNamespace(
            payload={
                "source": "quarterly.pdf",
                "page_number": 2,
                "text": "Revenue grew 22% year-over-year.",
            }
        )
    ]
    card = _format_mcp_proof_card("revenue growth", hits, tenant_id="tenant_a")
    match = re.search(r"\((https?://[^)\s]+/documents/raw\?[^)\s#]+)", card)
    assert match is not None, f"Expected signed raw doc URL in proof card: {card}"
    qs = parse_qs(urlparse(match.group(1)).query)
    assert "doc_token" in qs and qs["doc_token"][0].startswith("vxd_")

    try:
        client = TestClient(gw.app)
        # Open the proof card link directly with ZERO headers
        resp = client.get(
            "/api/documents/raw",
            params={"path": qs["path"][0], "doc_token": qs["doc_token"][0]},
        )
        assert resp.status_code == 200

        # 2. POST /api/documents/sign works for owned file and rejects cross-tenant
        gw.app.dependency_overrides[gw.get_tenant_id] = lambda: "tenant_a"
        sign_ok = client.post(
            "/api/documents/sign", json={"path": "tenant_a/quarterly.pdf", "ttl_sec": 300}
        )
        assert sign_ok.status_code == 200
        body = sign_ok.json()
        assert body["doc_token"].startswith("vxd_")
        assert "doc_token=" in body["url"]

        sign_forbidden = client.post(
            "/api/documents/sign", json={"path": "tenant_b/secret.pdf", "ttl_sec": 300}
        )
        assert sign_forbidden.status_code == 404
    finally:
        gw.app.dependency_overrides.clear()
        cfg.auth_enabled, gw_cfg.auth_enabled = orig


def test_proof_card_preserves_tenant_upload_subpath_without_documents_dir(
    tmp_path, monkeypatch
):
    import re
    from types import SimpleNamespace
    from urllib.parse import parse_qs, urlparse

    import backend.api_gateway as gw
    from backend.config import get_config
    from backend.mcp_server.handlers.tool_registry import _format_mcp_proof_card

    cfg = get_config()
    gw_cfg = gw.config
    orig = (cfg.auth_enabled, gw_cfg.auth_enabled)
    cfg.auth_enabled = gw_cfg.auth_enabled = True

    uploads = tmp_path / "uploads" / "tenant_a"
    uploads.mkdir(parents=True)
    uploaded_pdf = uploads / "uploaded_report.pdf"
    uploaded_pdf.write_bytes(b"%PDF-1.4\n%%EOF")

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DOCUMENTS_DIR", raising=False)

    hits = [
        SimpleNamespace(
            payload={
                "source": "tenant_a/uploaded_report.pdf",
                "page_number": 1,
                "text": "Uploaded quarterly report.",
            }
        )
    ]
    card = _format_mcp_proof_card("quarterly", hits, tenant_id="tenant_a")
    match = re.search(r"\((https?://[^)\s]+/documents/raw\?[^)\s#]+)", card)
    assert match is not None, f"Expected signed URL in proof card: {card}"
    qs = parse_qs(urlparse(match.group(1)).query)
    assert qs["path"][0] == "tenant_a/uploaded_report.pdf"
    assert qs["doc_token"][0].startswith("vxd_")

    try:
        client = TestClient(gw.app)
        resp = client.get(
            "/api/documents/raw",
            params={"path": qs["path"][0], "doc_token": qs["doc_token"][0]},
        )
        assert resp.status_code == 200
        assert resp.headers.get("content-type") == "application/pdf"
    finally:
        gw.app.dependency_overrides.clear()
        cfg.auth_enabled, gw_cfg.auth_enabled = orig
