"""Tests for backend.services.model_catalog (3-layer hybrid catalog, Layer 1)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx

from backend.services.model_catalog import (
    CatalogModel,
    ModelCatalogService,
    is_chat_model_entry,
    is_legacy_model_entry,
)


def test_is_chat_model_entry_filters_non_chat_and_allows_chat():
    # Standard chat model
    assert is_chat_model_entry(
        "gpt-4o",
        {"modalities": {"input": ["text", "image"], "output": ["text"]}},
    )
    # Embedding model (non-text output)
    assert not is_chat_model_entry(
        "mistral-embed",
        {"modalities": {"input": ["text"], "output": ["embedding"]}},
    )
    # Pattern-filtered models even if modalities missing
    for non_chat_id in (
        "canopylabs/orpheus-v1-english",
        "meta-llama/llama-prompt-guard-2-22m",
        "whisper-1",
        "tts-1",
        "dall-e-3",
        "gpt-4o-realtime-preview",
        "gpt-4o-audio-preview",
        "davinci-002",
        "babbage-002",
        "gpt-3.5-turbo-instruct",
        "gemini-2.5-flash-image",
    ):
        assert not is_chat_model_entry(non_chat_id, {}), f"{non_chat_id} should be excluded"


def test_is_legacy_model_entry_marks_snapshots_and_deprecated():
    assert is_legacy_model_entry("claude-3-5-sonnet-20241022", {})
    assert is_legacy_model_entry("gpt-4-0613", {})
    assert is_legacy_model_entry("gemini-3.1-pro-preview-customtools", {})
    assert is_legacy_model_entry("gpt-3.5-turbo", {})
    assert is_legacy_model_entry("llama-3.1-8b-instant", {"status": "deprecated"})
    assert not is_legacy_model_entry("gemini-3.5-flash", {"release_date": "2026-06-01"})
    assert not is_legacy_model_entry("claude-sonnet-4-6", {"release_date": "2026-02-17"})


def test_bundled_snapshot_loads_clean_models_without_network(monkeypatch):
    monkeypatch.setenv("MODEL_CATALOG_OFFLINE", "true")
    service = ModelCatalogService()
    catalog = service.get_catalog()

    assert "openai" in catalog
    assert "anthropic" in catalog
    assert "google" in catalog
    assert "groq" in catalog
    assert "kimi" in catalog
    assert "mistral" in catalog
    assert "deepseek" in catalog

    # Non-chat / deprecated models must not leak into default selectable lists
    default_map = service.get_default_provider_models()
    assert "OpenAI" in default_map
    assert "Google" in default_map
    assert "groq" in default_map
    assert "Local" in default_map
    assert "davinci-002" not in default_map["OpenAI"]
    assert "babbage-002" not in default_map["OpenAI"]
    assert "mistral-embed" not in default_map["Mistral"]
    assert "canopylabs/orpheus-v1-english" not in default_map["groq"]
    assert "meta-llama/llama-prompt-guard-2-22m" not in default_map["groq"]
    assert "llama-3.1-8b-instant" not in default_map["groq"]
    assert "openai/gpt-oss-20b" in default_map["groq"]


def test_catalog_sorts_non_legacy_newest_first():
    service = ModelCatalogService()
    payload = {
        "schema_version": 1,
        "synced_at": "2026-12-01T00:00:00Z",
        "providers": {
            "google": {
                "id": "google",
                "name": "Google",
                "models": {
                    "gemini-2.5-flash": {
                        "id": "gemini-2.5-flash",
                        "name": "Gemini 2.5 Flash",
                        "release_date": "2025-05-20",
                        "modalities": {"input": ["text"], "output": ["text"]},
                    },
                    "gemini-3.5-flash": {
                        "id": "gemini-3.5-flash",
                        "name": "Gemini 3.5 Flash",
                        "release_date": "2026-06-01",
                        "modalities": {"input": ["text", "image"], "output": ["text"]},
                        "tool_call": True,
                        "reasoning": True,
                        "limit": {"context": 1048576, "output": 65536},
                    },
                    "gemini-2.5-pro-20250506": {
                        "id": "gemini-2.5-pro-20250506",
                        "name": "Gemini 2.5 Pro Snapshot",
                        "release_date": "2025-05-06",
                        "modalities": {"input": ["text"], "output": ["text"]},
                    },
                },
            }
        },
    }
    parsed = service._parse_snapshot_payload(payload)
    ids = [m.id for m in parsed["google"]]
    assert ids == ["gemini-3.5-flash", "gemini-2.5-flash", "gemini-2.5-pro-20250506"]
    assert parsed["google"][0].supports_vision is True
    assert parsed["google"][0].supports_tools is True
    assert parsed["google"][0].supports_reasoning is True
    assert parsed["google"][0].context_window == 1048576
    assert parsed["google"][-1].is_legacy is True


def test_remote_refresh_and_fallback_on_network_error(tmp_path: Path, monkeypatch):
    snapshot_file = tmp_path / "snapshot.json"
    snapshot_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "synced_at": "2026-12-01T00:00:00Z",
                "providers": {
                    "openai": {
                        "id": "openai",
                        "name": "OpenAI",
                        "models": {
                            "gpt-4o": {
                                "id": "gpt-4o",
                                "name": "GPT-4o",
                                "release_date": "2024-05-13",
                                "modalities": {"input": ["text"], "output": ["text"]},
                            }
                        },
                    }
                },
            }
        )
    )

    monkeypatch.setenv("MODEL_CATALOG_OFFLINE", "false")
    service = ModelCatalogService(snapshot_path=snapshot_file, ttl_seconds=60)

    # Network error -> cleanly falls back to bundled snapshot
    with patch("httpx.get", side_effect=httpx.RequestError("offline")):
        catalog = service.get_catalog(force_refresh=True)
        assert [m.id for m in catalog["openai"]] == ["gpt-4o"]

    # Successful remote fetch -> uses fresh models.dev payload
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "openai": {
            "name": "OpenAI",
            "models": {
                "gpt-6-sol": {
                    "id": "gpt-6-sol",
                    "name": "GPT-6 Sol",
                    "release_date": "2026-11-01",
                    "modalities": {"input": ["text"], "output": ["text"]},
                    "tool_call": True,
                    "reasoning": True,
                    "limit": {"context": 400000, "output": 128000},
                }
            },
        }
    }
    with patch("httpx.get", return_value=mock_resp):
        catalog = service.get_catalog(force_refresh=True)
        assert [m.id for m in catalog["openai"]] == ["gpt-6-sol"]
        assert isinstance(catalog["openai"][0], CatalogModel)
