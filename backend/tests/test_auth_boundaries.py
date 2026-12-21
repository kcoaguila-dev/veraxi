"""Security tests for local_guest isolation, JWT algorithm restriction, and allowed roots."""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.api_gateway import _get_jwt_payload, app
from backend.config import get_config
from backend.routes.code_intel import _allowed_roots


@pytest.fixture
def auth_enabled_cfg():
    cfg = get_config()
    orig_auth = cfg.auth_enabled
    orig_ent = cfg.is_enterprise
    cfg.auth_enabled = True
    cfg.is_enterprise = True
    yield cfg
    cfg.auth_enabled = orig_auth
    cfg.is_enterprise = orig_ent


def test_guest_header_rejected_on_protected_routes(auth_enabled_cfg):
    from backend.api_gateway import _path_allows_guest

    client = TestClient(app, raise_server_exceptions=False)
    for path in ("/api/v1/code/repos", "/api/user/api-keys", "/api/chat/files"):
        resp = client.get(path, headers={"X-Guest": "true"})
        assert resp.status_code == 401, f"Expected 401 on {path}, got {resp.status_code}"

    # Normalized path traversal / double-slash bypasses must be rejected by _path_allows_guest
    assert _path_allows_guest("/api/chat/files") is False
    assert _path_allows_guest("/api/chat//files") is False
    assert _path_allows_guest("/api/chat/./files") is False
    assert _path_allows_guest("/api/chat/files/..") is False
    assert _path_allows_guest("/api/chat/upload_attachment") is False
    assert _path_allows_guest("/api/chat//upload_attachment") is False
    assert _path_allows_guest("/api/chat") is True


def test_jwt_decode_disallows_hs256():
    fake_key = MagicMock(key="public-key")
    with (
        patch("backend.api_gateway.jwks_client.get_signing_key_from_jwt", return_value=fake_key),
        patch("backend.api_gateway.jwt.decode", return_value={"sub": "user-1"}) as mock_decode,
    ):
        _get_jwt_payload("dummy.jwt.token")
        _, kwargs = mock_decode.call_args
        assert "HS256" not in kwargs["algorithms"]
        assert set(kwargs["algorithms"]) == {"RS256", "ES256"}


def test_allowed_roots_has_no_hardcoded_personal_ubuntu_book_path(monkeypatch):
    monkeypatch.delenv("DOCUMENTS_DIR", raising=False)
    monkeypatch.delenv("VERAXI_CODE_ROOTS", raising=False)
    roots = _allowed_roots()
    assert "/home/ubuntu/Documents/book" not in roots
