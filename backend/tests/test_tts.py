from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.api_gateway import app, get_tenant_id, verify_infrastructure_access
from backend.routes.tts import clean_text_for_tts


@pytest.fixture(autouse=True)
def override_dependencies():
    async def override_get_tenant_id_local():
        return "test_tenant_id"

    async def override_verify_infrastructure_access():
        return "test_tenant_id"

    app.dependency_overrides[get_tenant_id] = override_get_tenant_id_local
    app.dependency_overrides[verify_infrastructure_access] = (
        override_verify_infrastructure_access
    )
    yield
    app.dependency_overrides.clear()


client = TestClient(app)


def test_clean_text_for_tts_removes_markdown_syntax():
    text = """# **Quarterly update**

    See [the report](https://example.com/report) and `revenue = 42`.

    - Growth was **strong**.
    - `**markers are code**` stay readable.
    """

    assert clean_text_for_tts(text) == (
        "Quarterly update See the report and revenue = 42. "
        "Growth was strong. markers are code stay readable."
    )


@pytest.mark.asyncio
async def test_fish_audio_adds_model_header_for_free_tier(monkeypatch):
    # Verify that when no fish_speech_url or model is provided,
    # the request to api.fish.audio uses the catalog's default free tier model.
    from backend.services.fish_audio_catalog import fish_audio_catalog

    monkeypatch.setenv("MODEL_CATALOG_OFFLINE", "true")
    fish_audio_catalog.clear_cache()

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value.status_code = 200
        mock_post.return_value.content = b"fake_audio_bytes"

        response = client.post(
            "/api/chat/audio/fish",
            headers={"x-fish-audio-key": "fake_api_key"},
            json={"text": "Hello world"},
        )

        assert response.status_code == 200

        mock_post.assert_called_once()
        args, kwargs = mock_post.call_args

        assert args[0] == "https://api.fish.audio/v1/tts"
        headers = kwargs.get("headers", {})

        assert headers.get("model") == "s3-pro-free", (
            "The 'model' header must default to the catalog's free tier model"
        )
        assert headers.get("Authorization") == "Bearer fake_api_key"

        payload = kwargs.get("json", {})
        assert "model" not in payload, (
            "The 'model' parameter must be passed in the headers, not the JSON payload"
        )


def test_get_fish_audio_models_returns_snapshot_offline(monkeypatch):
    from backend.services.fish_audio_catalog import fish_audio_catalog

    monkeypatch.setenv("MODEL_CATALOG_OFFLINE", "true")
    fish_audio_catalog.clear_cache()

    response = client.get("/api/tts/fish/models")
    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "snapshot"
    assert data["default_model"] == "s3-pro"
    assert data["default_free_model"] == "s3-pro-free"
    model_ids = [m["id"] for m in data["models"]]
    assert "s3-pro" in model_ids
    assert "s3-pro-free" in model_ids


@pytest.mark.asyncio
async def test_fish_audio_retries_with_fallback_model_on_410(monkeypatch):
    from unittest.mock import MagicMock

    from backend.services.fish_audio_catalog import fish_audio_catalog

    monkeypatch.setenv("MODEL_CATALOG_OFFLINE", "true")
    fish_audio_catalog.clear_cache()

    retired_resp = MagicMock(status_code=410, text="model retired")
    ok_resp = MagicMock(status_code=200, content=b"recovered_audio")

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        side_effect=[retired_resp, ok_resp],
    ) as mock_post:
        response = client.post(
            "/api/chat/audio/fish",
            headers={"x-fish-audio-key": "fake_api_key"},
            json={"text": "Hello fallback", "model": "s1"},
        )

        assert response.status_code == 200
        assert response.content == b"recovered_audio"
        assert mock_post.call_count == 2
        first_headers = mock_post.call_args_list[0].kwargs["headers"]
        second_headers = mock_post.call_args_list[1].kwargs["headers"]
        assert first_headers["model"] == "s1"
        assert second_headers["model"] == "s3-pro"


def test_sync_fish_audio_catalog_extracts_openapi_models():
    from scripts.sync_fish_audio_catalog import extract_fish_models_from_openapi

    sample_spec = {
        "paths": {
            "/v1/tts": {
                "post": {
                    "parameters": [
                        {
                            "in": "header",
                            "name": "model",
                            "description": "Select TTS model",
                            "schema": {
                                "type": "string",
                                "default": "s3-pro",
                                "enum": ["s1", "s2.1-pro-free", "s3-pro", "s3-pro-free"],
                            },
                        }
                    ]
                }
            }
        }
    }
    catalog = extract_fish_models_from_openapi(sample_spec)
    assert catalog["default_model"] == "s3-pro"
    assert catalog["default_free_model"] == "s3-pro-free"
    assert [m["id"] for m in catalog["models"]] == [
        "s3-pro-free",
        "s3-pro",
        "s2.1-pro-free",
        "s1",
    ]
    assert catalog["models"][-1]["is_legacy"] is True


def test_tts_blocks_ssrf_metadata_url():
    # Attempting to query cloud metadata via custom TTS URL must return 400
    response = client.post(
        "/api/chat/audio/fish",
        headers={
            "x-fish-speech-url": "http://169.254.169.254/latest/meta-data/",
            "x-fish-audio-key": "test_key",
        },
        json={"text": "SSRF test"},
    )
    assert response.status_code == 400
    assert "Disallowed TTS endpoint URL" in response.json()["detail"]

    response_voices = client.get(
        "/api/voices",
        params={"gpt_sovits_url": "http://169.254.169.254/endpoint"},
    )
    assert response_voices.status_code == 400
    assert "Disallowed TTS endpoint URL" in response_voices.json()["detail"]


def test_get_audio_resolves_hashed_cache_file(tmp_path):
    import os
    from pathlib import Path

    tts_cache = Path(__file__).parent.parent / "tts" / "cache"
    tts_cache.mkdir(parents=True, exist_ok=True)
    msg_id = "test-msg-hash-lookup"
    cache_file = tts_cache / f"{msg_id}_fakehash123.wav"
    try:
        cache_file.write_bytes(b"cached audio wav payload")
        response = client.get(f"/api/chat/audio/{msg_id}")
        assert response.status_code == 200
        assert response.content == b"cached audio wav payload"
    finally:
        if cache_file.exists():
            os.remove(cache_file)
