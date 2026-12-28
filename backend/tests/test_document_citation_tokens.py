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
    gw.app.dependency_overrides[gw.get_tenant_id] = lambda: "tenant_byod"
    try:
        client = TestClient(gw.app)
        resp_ok = client.get(
            "/api/documents/raw", params={"path": "byod_doc.pdf", "doc_token": tok}
        )
        assert resp_ok.status_code == 200
        assert resp_ok.headers.get("content-type") == "application/pdf"

        resp_wrong = client.get(
            "/api/documents/raw", params={"path": "other_doc.pdf", "doc_token": tok}
        )
        assert resp_wrong.status_code == 404
    finally:
        gw.app.dependency_overrides.clear()
        cfg.auth_enabled, gw_cfg.auth_enabled = orig
