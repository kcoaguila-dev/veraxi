"""Tests for unified search provider normalization, new BYOK providers, and Auto fallback."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from backend.mcp_server.tools.scrapers import build_scraper
from backend.mcp_server.tools.scrapers.trafilatura_scraper import TrafilaturaScraper
from backend.mcp_server.tools.search_providers import (
    AutoSearchProvider,
    BraveProvider,
    ExaProvider,
    SearXNGProvider,
    SerperProvider,
    TavilyProvider,
    get_search_provider,
)


def _mock_json_response(payload: dict, status: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status = status
    resp.read.return_value = json.dumps(payload).encode("utf-8")
    cm = MagicMock()
    cm.__enter__.return_value = resp
    return cm


def test_get_search_provider_normalizes_canonical_and_legacy_names():
    assert isinstance(get_search_provider({}), SearXNGProvider)
    assert isinstance(get_search_provider({"provider": "auto"}), AutoSearchProvider)
    assert isinstance(get_search_provider({"provider": "Auto (Zero-Config)"}), AutoSearchProvider)
    assert isinstance(get_search_provider({"provider": "Tavily API"}), TavilyProvider)
    assert isinstance(get_search_provider({"provider": "tavily"}), TavilyProvider)
    assert isinstance(get_search_provider({"provider": "Serper API"}), SerperProvider)
    assert isinstance(get_search_provider({"provider": "serper"}), SerperProvider)
    assert isinstance(get_search_provider({"provider": "Exa"}), ExaProvider)
    assert isinstance(get_search_provider({"provider": "Brave Search"}), BraveProvider)


def test_build_scraper_normalizes_legacy_trafilatura_and_auto():
    assert isinstance(build_scraper({"scraper": "Trafilatura (local)"}), TrafilaturaScraper)
    assert isinstance(build_scraper({"scraper": "trafilatura"}), TrafilaturaScraper)
    assert isinstance(build_scraper({"scraper": "auto"}), TrafilaturaScraper)
    assert build_scraper({"scraper": "none"}) is None


@patch("backend.mcp_server.tools.search_providers.urllib.request.urlopen")
def test_tavily_reads_tavily_api_key_or_generic_api_key(mock_urlopen):
    mock_urlopen.return_value = _mock_json_response(
        {"results": [{"title": "T1", "url": "https://t.test", "content": "Body"}]}
    )
    provider = TavilyProvider()
    res = provider.search("veraxi", "en", 3, {"tavily_api_key": "tvly-123"})
    assert len(res) == 1
    assert res[0]["url"] == "https://t.test"

    req = mock_urlopen.call_args[0][0]
    sent_payload = json.loads(req.data.decode("utf-8"))
    assert sent_payload["api_key"] == "tvly-123"


@patch("backend.mcp_server.tools.search_providers.urllib.request.urlopen")
def test_serper_provider_parses_organic_results(mock_urlopen):
    mock_urlopen.return_value = _mock_json_response(
        {
            "organic": [
                {
                    "title": "Serper Hit",
                    "link": "https://serper.example/doc",
                    "snippet": "Snippet text",
                }
            ]
        }
    )
    res = SerperProvider().search("test", "en", 5, {"serper_api_key": "serp-abc"})
    assert len(res) == 1
    assert res[0]["title"] == "Serper Hit"
    assert res[0]["url"] == "https://serper.example/doc"
    assert res[0]["snippet"] == "Snippet text"


@patch("backend.mcp_server.tools.search_providers.urllib.request.urlopen")
def test_exa_provider_parses_results(mock_urlopen):
    mock_urlopen.return_value = _mock_json_response(
        {
            "results": [
                {
                    "title": "Exa Paper",
                    "url": "https://arxiv.org/abs/1234",
                    "text": "Abstract text",
                }
            ]
        }
    )
    res = ExaProvider().search("transformers", "en", 5, {"exa_api_key": "exa-key"})
    assert len(res) == 1
    assert res[0]["title"] == "Exa Paper"
    assert res[0]["content"] == "Abstract text"


@patch("backend.mcp_server.tools.search_providers.urllib.request.urlopen")
def test_brave_provider_parses_web_results(mock_urlopen):
    mock_urlopen.return_value = _mock_json_response(
        {
            "web": {
                "results": [
                    {
                        "title": "Brave Result",
                        "url": "https://brave.example",
                        "description": "Fast private search",
                    }
                ]
            }
        }
    )
    res = BraveProvider().search("privacy", "en", 5, {"brave_api_key": "bsa-key"})
    assert len(res) == 1
    assert res[0]["url"] == "https://brave.example"
    assert res[0]["snippet"] == "Fast private search"


@patch("backend.mcp_server.tools.search_providers.get_config")
@patch("backend.mcp_server.tools.search_providers.WikipediaProvider.search")
@patch("backend.mcp_server.tools.search_providers.DuckDuckGoProvider.search")
def test_auto_provider_skips_unconfigured_searxng_and_falls_back_to_ddg_then_wiki(
    mock_ddg, mock_wiki, mock_get_config
):
    cfg = MagicMock()
    cfg.searxng_url = ""
    mock_get_config.return_value = cfg

    # 1. DDG returns hits -> Wikipedia not called
    mock_ddg.return_value = [
        {"title": "DDG", "url": "https://ddg.example", "content": "hi", "snippet": "hi"}
    ]
    res = AutoSearchProvider().search("hello", "en", 3, {})
    assert len(res) == 1
    assert res[0]["url"] == "https://ddg.example"
    mock_wiki.assert_not_called()

    # 2. DDG returns empty -> falls back to Wikipedia
    mock_ddg.return_value = []
    mock_wiki.return_value = [
        {"title": "Wiki", "url": "https://en.wikipedia.org/wiki/Hello", "content": "c", "snippet": "c"}
    ]
    res2 = AutoSearchProvider().search("hello", "en", 3, {})
    assert len(res2) == 1
    assert res2[0]["title"] == "Wiki"


@patch("backend.mcp_server.tools.search_providers.get_config")
@patch("backend.mcp_server.tools.search_providers.DuckDuckGoProvider.search")
@patch("backend.mcp_server.tools.search_providers.SearXNGProvider.search")
def test_auto_provider_probes_searxng_with_fast_timeout(
    mock_searx, mock_ddg, mock_get_config
):
    cfg = MagicMock()
    cfg.searxng_url = "https://searx.be/search"
    mock_get_config.return_value = cfg
    mock_searx.return_value = []
    mock_ddg.return_value = [
        {"title": "DDG", "url": "https://ddg.example", "content": "ok", "snippet": "ok"}
    ]

    res = AutoSearchProvider().search("veraxi", "en", 3, {})
    assert len(res) == 1
    passed_settings = mock_searx.call_args[0][3]
    assert passed_settings["_timeout"] == 3
