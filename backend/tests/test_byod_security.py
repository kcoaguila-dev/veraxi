"""Security tests for BYOD SSRF protection, local-path rejection, and bounded caches."""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend import context as byod_context
from backend.api_gateway import app
from backend.config import get_config
from backend.security.ssrf import (
    SsrfBlockedError,
    validate_byod_neo4j_uri,
    validate_byod_qdrant_url,
)
from backend.storage import neo4j_client as neo4j_mod
from backend.storage import qdrant_client as qdrant_mod


@pytest.fixture
def enterprise_cfg():
    cfg = get_config()
    orig_ent = cfg.is_enterprise
    orig_auth = cfg.auth_enabled
    cfg.is_enterprise = True
    cfg.auth_enabled = True
    yield cfg
    cfg.is_enterprise = orig_ent
    cfg.auth_enabled = orig_auth


def test_validate_byod_qdrant_url_blocks_local_paths_and_file_scheme():
    for bad in ("/tmp/pwned", "./local_qdrant", "file:///etc/passwd", ":memory:"):
        with pytest.raises(SsrfBlockedError):
            validate_byod_qdrant_url(bad, allow_private=True)


def test_validate_byod_qdrant_url_blocks_metadata_and_private_ips():
    with (
        patch("backend.security.ssrf._resolve", return_value=["169.254.169.254"]),
        pytest.raises(SsrfBlockedError),
    ):
        validate_byod_qdrant_url(
            "http://169.254.169.254/latest/meta-data", allow_private=False
        )
    with (
        patch("backend.security.ssrf._resolve", return_value=["127.0.0.1"]),
        pytest.raises(SsrfBlockedError),
    ):
        validate_byod_qdrant_url("http://127.0.0.1:6333", allow_private=False)
    with (
        patch("backend.security.ssrf._resolve", return_value=["172.18.0.4"]),
        pytest.raises(SsrfBlockedError),
    ):
        validate_byod_qdrant_url("http://redis:6379", allow_private=False)


def test_validate_byod_neo4j_uri_blocks_bad_schemes_and_private_ips():
    for bad in ("http://neo4j.example.com", "file:///etc/passwd", "not-a-uri"):
        with pytest.raises(SsrfBlockedError):
            validate_byod_neo4j_uri(bad, allow_private=False)

    with (
        patch("backend.security.ssrf._resolve", return_value=["10.0.0.5"]),
        pytest.raises(SsrfBlockedError),
    ):
        validate_byod_neo4j_uri("bolt://neo4j:7687", allow_private=False)

    with patch("backend.security.ssrf._resolve", return_value=["93.184.216.34"]):
        assert (
            validate_byod_neo4j_uri("neo4j+s://aura.example.com:7687", allow_private=False)
            == "neo4j+s://aura.example.com:7687"
        )


def test_qdrant_from_config_rejects_local_path_from_byod_header():
    cfg = get_config()
    tok = byod_context.request_qdrant_url.set("/tmp/attacker_qdrant")
    try:
        with pytest.raises(SsrfBlockedError):
            qdrant_mod.QdrantStorageClient.from_config(cfg)
    finally:
        byod_context.request_qdrant_url.reset(tok)


def test_byod_middleware_rejects_malicious_headers_in_enterprise(enterprise_cfg):
    client = TestClient(app)
    resp = client.get(
        "/api/admin/stats",
        headers={
            "X-BYOD-QDRANT-URL": "file:///etc/passwd",
            "X-BYOD-NEO4J-URI": "bolt://169.254.169.254:7687",
        },
    )
    assert resp.status_code == 400


def test_neo4j_and_qdrant_caches_are_bounded_lru():
    neo4j_mod.close_all_neo4j_drivers()
    qdrant_mod.close_all_qdrant_clients()

    created_drivers = [MagicMock() for _ in range(neo4j_mod._MAX_CACHE_SIZE + 5)]
    for i, drv in enumerate(created_drivers):
        neo4j_mod._cache_put_driver((f"bolt://host-{i}.example.com:7687", "u", "p"), drv)

    assert len(neo4j_mod._DRIVER_CACHE) == neo4j_mod._MAX_CACHE_SIZE
    assert all(d.close.called for d in created_drivers[:5])

    created_qdrant = [MagicMock() for _ in range(qdrant_mod._MAX_CACHE_SIZE + 5)]
    for i, cli in enumerate(created_qdrant):
        qdrant_mod._cache_put_client((f"https://qdrant-{i}.example.com:6333", "k"), cli)

    assert len(qdrant_mod._CLIENT_CACHE) == qdrant_mod._MAX_CACHE_SIZE
    assert all(c.close.called for c in created_qdrant[:5])

    neo4j_mod.close_all_neo4j_drivers()
    qdrant_mod.close_all_qdrant_clients()
