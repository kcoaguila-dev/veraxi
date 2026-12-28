"""Tests for per-provider search API key scoping and ALLOW_SERVER_SEARCH_KEYS."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from backend.config import get_config
from backend.mcp_server.tools.scrapers import JinaScraper, build_scraper
from backend.mcp_server.tools.search_providers import (
    BraveProvider,
    ExaProvider,
    SerperProvider,
    TavilyProvider,
    _resolve_api_key,
)


@pytest.fixture(autouse=True)
def _reset_cfg():
    get_config.cache_clear()
    yield
    get_config.cache_clear()


def test_generic_api_key_is_never_forwarded_to_search_providers(monkeypatch):
    """Generic web_settings['api_key'] must never be sent to any search vendor."""
    for env_var in (
        "TAVILY_API_KEY",
        "SERPER_API_KEY",
        "EXA_API_KEY",
        "BRAVE_API_KEY",
    ):
        monkeypatch.delenv(env_var, raising=False)

    web_settings = {"api_key": "generic-secret-key"}
    assert _resolve_api_key(web_settings, "tavily_api_key", "TAVILY_API_KEY") == ""
    assert _resolve_api_key(web_settings, "serper_api_key", "SERPER_API_KEY") == ""
    assert _resolve_api_key(web_settings, "exa_api_key", "EXA_API_KEY") == ""
    assert _resolve_api_key(web_settings, "brave_api_key", "BRAVE_API_KEY") == ""


def test_provider_key_never_leaks_to_other_vendors(monkeypatch):
    """A Tavily key must never be used by Brave, Exa, or Serper."""
    for env_var in (
        "TAVILY_API_KEY",
        "SERPER_API_KEY",
        "EXA_API_KEY",
        "BRAVE_API_KEY",
    ):
        monkeypatch.delenv(env_var, raising=False)

    web_settings = {"tavily_api_key": "tvly-only-secret"}
    with patch("backend.mcp_server.tools.search_providers._post_json") as mock_post:
        assert SerperProvider().search("test", "en", 3, web_settings) == []
        assert ExaProvider().search("test", "en", 3, web_settings) == []
        mock_post.assert_not_called()

    with patch("urllib.request.urlopen") as mock_urlopen:
        assert BraveProvider().search("test", "en", 3, web_settings) == []
        mock_urlopen.assert_not_called()


def test_jina_scraper_does_not_use_generic_api_key():
    """JinaScraper must only read jina_api_key, never generic api_key."""
    scraper = build_scraper({"scraper": "jina", "api_key": "other-vendor-key"})
    assert isinstance(scraper, JinaScraper)
    assert scraper._api_key == ""


def test_server_env_key_blocked_when_allow_server_search_keys_false(monkeypatch):
    """With ALLOW_SERVER_SEARCH_KEYS=false, operator env keys are never used."""
    monkeypatch.setenv("ALLOW_SERVER_SEARCH_KEYS", "false")
    monkeypatch.setenv("TAVILY_API_KEY", "server-tavily-secret")
    get_config.cache_clear()

    assert _resolve_api_key({}, "tavily_api_key", "TAVILY_API_KEY") == ""
    with patch("backend.mcp_server.tools.search_providers._post_json") as mock_post:
        assert TavilyProvider().search("test", "en", 3, {}) == []
        mock_post.assert_not_called()


def test_server_env_key_allowed_when_allow_server_search_keys_true(monkeypatch):
    """Self-hosted default (ALLOW_SERVER_SEARCH_KEYS=true) allows env fallback."""
    monkeypatch.setenv("ALLOW_SERVER_SEARCH_KEYS", "true")
    monkeypatch.setenv("TAVILY_API_KEY", "server-tavily-secret")
    get_config.cache_clear()

    assert (
        _resolve_api_key({}, "tavily_api_key", "TAVILY_API_KEY")
        == "server-tavily-secret"
    )
