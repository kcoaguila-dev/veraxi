"""Tests for backend.services.provider_discovery and catalog/discover endpoints."""

from __future__ import annotations

import hashlib
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.api_gateway import app
from backend.services import provider_discovery as pd_mod
from backend.services.provider_discovery import (
    ProviderDiscoveryError,
    ProviderDiscoveryService,
)


def _mock_http_response(status_code: int, payload: dict):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    return resp


@pytest.mark.asyncio
async def test_discover_openai_google_anthropic_groq_and_filter_non_chat():
    svc = ProviderDiscoveryService()

    async def fake_get(url, headers=None, timeout=None, **kwargs):
        if "api.openai.com/v1/models" in url:
            assert headers["Authorization"] == "Bearer sk-openai"
            return _mock_http_response(
                200,
                {
                    "data": [
                        {"id": "gpt-6.9-day0"},
                        {"id": "text-embedding-3-large"},
                        {"id": "whisper-1"},
                        {"id": "dall-e-3"},
                    ]
                },
            )
        if "generativelanguage.googleapis.com/v1beta/models" in url:
            assert "sk-google" not in url
            assert headers["x-goog-api-key"] == "sk-google"
            return _mock_http_response(
                200,
                {
                    "models": [
                        {
                            "name": "models/gemini-3.5-flash",
                            "displayName": "Gemini 3.5 Flash",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/text-embedding-004",
                            "supportedGenerationMethods": ["embedContent"],
                        },
                    ]
                },
            )
        if "api.anthropic.com/v1/models" in url:
            assert headers["x-api-key"] == "sk-ant"
            return _mock_http_response(
                200,
                {"data": [{"id": "claude-opus-5", "display_name": "Claude Opus 5"}]},
            )
        if "api.groq.com/openai/v1/models" in url:
            return _mock_http_response(
                200,
                {
                    "data": [
                        {"id": "openai/gpt-oss-20b"},
                        {"id": "canopylabs/orpheus-v1-english"},
                    ]
                },
            )
        return _mock_http_response(404, {})

    with patch("httpx.AsyncClient.get", side_effect=fake_get):
        openai_models = await svc.discover("openai", api_key="sk-openai")
        assert [m.id for m in openai_models] == ["gpt-6.9-day0"]
        assert openai_models[0].source == "live"
        assert openai_models[0].is_legacy is False

        google_models = await svc.discover("google", api_key="sk-google")
        assert [m.id for m in google_models] == ["gemini-3.5-flash"]

        ant_models = await svc.discover("anthropic", api_key="sk-ant")
        assert [m.id for m in ant_models] == ["claude-opus-5"]

        groq_models = await svc.discover("groq", api_key="sk-groq")
        assert [m.id for m in groq_models] == ["openai/gpt-oss-20b"]


@pytest.mark.asyncio
async def test_discover_local_falls_back_to_ollama_tags():
    svc = ProviderDiscoveryService()

    async def fake_get(url, headers=None, timeout=None, **kwargs):
        if url.endswith("/models"):
            return _mock_http_response(404, {})
        if url.endswith("/api/tags"):
            return _mock_http_response(
                200, {"models": [{"name": "qwen3:8b"}, {"name": "nomic-embed-text"}]}
            )
        return _mock_http_response(404, {})

    with patch("httpx.AsyncClient.get", side_effect=fake_get):
        local_models = await svc.discover(
            "local", base_url="http://localhost:11434/v1"
        )
        assert [m.id for m in local_models] == ["qwen3:8b"]
        assert local_models[0].source == "local"


@pytest.mark.asyncio
async def test_discover_caches_by_hmac_and_respects_force_refresh():
    svc = ProviderDiscoveryService()
    call_count = 0

    async def fake_get(url, headers=None, timeout=None, **kwargs):
        nonlocal call_count
        call_count += 1
        return _mock_http_response(200, {"data": [{"id": f"gpt-test-{call_count}"}]})

    with patch("httpx.AsyncClient.get", side_effect=fake_get):
        first = await svc.discover("openai", api_key="key-A")
        second = await svc.discover("openai", api_key="key-A")
        assert first == second
        assert call_count == 1

        # Different key gets its own cache entry
        third = await svc.discover("openai", api_key="key-B")
        assert third[0].id == "gpt-test-2"
        assert call_count == 2

        # force_refresh bypasses cache
        fourth = await svc.discover("openai", api_key="key-A", force_refresh=True)
        assert fourth[0].id == "gpt-test-3"
        assert call_count == 3


@pytest.mark.asyncio
async def test_discover_rejects_missing_key_or_auth_error():
    svc = ProviderDiscoveryService()
    with pytest.raises(ProviderDiscoveryError) as exc_info:
        await svc.discover("openai", api_key="")
    assert exc_info.value.status_code == 400

    async def fake_401(url, headers=None, timeout=None, **kwargs):
        return _mock_http_response(401, {"error": "invalid"})

    with (
        patch("httpx.AsyncClient.get", side_effect=fake_401),
        pytest.raises(ProviderDiscoveryError) as exc_401,
    ):
        await svc.discover("openai", api_key="bad-key")
    assert exc_401.value.status_code == 401


def test_api_models_catalog_and_discover_endpoints():
    client = TestClient(app)
    res = client.get("/api/models/catalog")
    assert res.status_code == 200
    body = res.json()
    assert "providers" in body
    assert "google" in body["providers"]
    first_google = body["providers"]["google"]["models"][0]
    assert "display_name" in first_google
    assert "thinking" in first_google

    # SSRF block on /api/models/discover
    ssrf = client.post(
        "/api/models/discover",
        headers={"x-guest": "true"},
        json={
            "provider": "local",
            "base_url": "http://169.254.169.254/latest/meta-data/",
        },
    )
    assert ssrf.status_code == 400


def test_explicit_provider_routing_decouples_from_static_list():
    from backend.mcp_server.orchestrator import normalize_litellm_model
    from backend.services.repo_files import code_budget_for_model

    # Day-0 unknown model with explicit provider routes directly without static lookup
    model, base_url = normalize_litellm_model("brand-new-day0-model", provider="groq")
    assert model == "groq/brand-new-day0-model"
    assert base_url is None

    model_oai, _ = normalize_litellm_model(
        "openai/gpt-oss-999b-day0", provider="groq"
    )
    assert model_oai == "groq/openai/gpt-oss-999b-day0"

    # code_budget_for_model respects explicit provider="groq" for day-0 models
    assert code_budget_for_model("brand-new-day0-model", provider="groq") == (
        1_200,
        8_000,
    )


@pytest.mark.asyncio
async def test_cloud_cache_key_uses_pbkdf2_and_never_stores_raw_key():
    raw_key = "sk-secret-value-12345"
    derived = pd_mod._derive_cloud_cache_key("openai", raw_key, "https://api.example.com/v1")
    expected = hashlib.pbkdf2_hmac(
        "sha256",
        f"openai\x00{raw_key}\x00https://api.example.com/v1".encode(),
        pd_mod._PROCESS_CACHE_SALT,
        pd_mod._PBKDF2_ITERATIONS,
    ).hex()
    assert derived == expected
    assert raw_key not in derived

    svc = ProviderDiscoveryService()

    async def fake_get(url, headers=None, timeout=None, **kwargs):
        return _mock_http_response(200, {"data": [{"id": "gpt-test-1"}]})

    with patch("httpx.AsyncClient.get", side_effect=fake_get):
        await svc.discover("openai", api_key=raw_key)
    assert len(svc._cache) == 1
    assert all(raw_key not in k for k in svc._cache)


@pytest.mark.asyncio
async def test_cache_key_normalizes_whitespace_and_prevents_delimiter_collision():
    key_a = pd_mod._derive_cloud_cache_key("openai", "a:b", "c")
    key_b = pd_mod._derive_cloud_cache_key("openai", "a", "b:c")
    assert key_a != key_b

    svc = ProviderDiscoveryService()
    call_count = 0

    async def fake_get(url, headers=None, timeout=None, **kwargs):
        nonlocal call_count
        call_count += 1
        return _mock_http_response(200, {"data": [{"id": f"gpt-ws-{call_count}"}]})

    with patch("httpx.AsyncClient.get", side_effect=fake_get):
        first = await svc.discover("openai", api_key="key-A")
        second = await svc.discover("openai", api_key="  key-A  ")
    assert first == second
    assert call_count == 1


@pytest.mark.asyncio
async def test_local_discovery_skips_pbkdf2_derivation():
    svc = ProviderDiscoveryService()

    async def fake_get(url, headers=None, timeout=None, **kwargs):
        return _mock_http_response(200, {"data": [{"id": "qwen3:8b"}]})

    with (
        patch("httpx.AsyncClient.get", side_effect=fake_get),
        patch.object(pd_mod, "_derive_cloud_cache_key") as mock_kdf,
    ):
        models = await svc.discover("local", base_url="http://localhost:11434/v1")
    assert [m.id for m in models] == ["qwen3:8b"]
    mock_kdf.assert_not_called()


@pytest.mark.asyncio
async def test_discover_rejects_oversized_api_key_before_hashing():
    svc = ProviderDiscoveryService()
    oversized = "k" * (pd_mod._MAX_API_KEY_LENGTH + 1)

    with (
        patch.object(pd_mod, "_derive_cloud_cache_key") as mock_kdf,
        pytest.raises(ProviderDiscoveryError) as exc_info,
    ):
        await svc.discover("openai", api_key=oversized)

    assert exc_info.value.status_code == 400
    mock_kdf.assert_not_called()


def test_discover_cache_evicts_expired_and_caps_size():
    svc = ProviderDiscoveryService()
    svc._cache["expired"] = (10.0, [])
    with patch.object(pd_mod, "_MAX_CACHE_ENTRIES", 2):
        svc._set_cached("k1", [], now=20.0)
        assert "expired" not in svc._cache
        svc._set_cached("k2", [], now=21.0)
        svc._set_cached("k3", [], now=22.0)
    assert len(svc._cache) == 2
    assert "k1" not in svc._cache
    assert set(svc._cache.keys()) == {"k2", "k3"}


def test_validate_provider_url_blocks_dns_rebinding_to_metadata(monkeypatch):
    from fastapi import HTTPException
    from backend.routes.admin import _validate_provider_url
    from backend.security import ssrf as ssrf_mod

    monkeypatch.setattr(
        ssrf_mod, "_resolve", lambda host: ["169.254.169.254"]
    )
    with pytest.raises(HTTPException) as exc_info:
        _validate_provider_url(
            "http://169.254.169.254.nip.io/v1", is_enterprise=False
        )
    assert exc_info.value.status_code == 400


def test_discover_endpoint_requires_auth_when_enabled(monkeypatch):
    from backend import api_gateway

    monkeypatch.setattr(api_gateway.config, "auth_enabled", True)
    client = TestClient(app)
    res = client.post(
        "/api/models/discover",
        json={"provider": "openai", "api_key": "sk-test"},
    )
    assert res.status_code == 401
