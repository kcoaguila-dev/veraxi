"""Tests for structured SearchOutcome classification and status mapping."""

from __future__ import annotations

from email.message import Message
import io
import urllib.error

from backend.mcp_server.tools.search_outcome import (
    classify_search_exception,
    missing_key_outcome,
    outcome_from_results,
)


def test_outcome_from_results_distinguishes_ok_and_empty() -> None:
    ok = outcome_from_results([{"title": "A", "url": "https://a.test"}], provider="tavily")
    assert ok.status == "ok"
    assert ok.error_code is None
    assert len(ok.results) == 1

    empty = outcome_from_results([], provider="tavily")
    assert empty.status == "empty"
    assert empty.error_code is None


def test_missing_key_outcome_never_reports_empty() -> None:
    out = missing_key_outcome(provider="brave")
    assert out.status == "missing_key"
    assert out.error_code == "missing_api_key"
    assert out.results == []


def test_classify_search_exception_maps_timeout_5xx_429_and_network_errors() -> None:
    timeout = classify_search_exception(TimeoutError("timed out"), provider="exa")
    assert timeout.status == "failed"
    assert timeout.error_code == "timeout"

    err_503 = urllib.error.HTTPError(
        "https://api.example.com", 503, "Service Unavailable", Message(), io.BytesIO(b"")
    )
    out_503 = classify_search_exception(err_503, provider="serper")
    assert out_503.status == "failed"
    assert out_503.error_code == "http_503"

    err_429 = urllib.error.HTTPError(
        "https://api.example.com", 429, "Too Many Requests", Message(), io.BytesIO(b"")
    )
    out_429 = classify_search_exception(err_429, provider="brave")
    assert out_429.status == "degraded"
    assert out_429.error_code == "rate_limited"

    net = classify_search_exception(ConnectionError("reset"), provider="searxng")
    assert net.status == "failed"
    assert net.error_code == "network_error"


def test_all_keyed_providers_return_missing_key_status_when_unconfigured(monkeypatch) -> None:
    from backend.config import get_config
    from backend.mcp_server.tools.search_providers import (
        BraveProvider,
        ExaProvider,
        SerperProvider,
        TavilyProvider,
    )

    monkeypatch.setenv("ALLOW_SERVER_SEARCH_KEYS", "false")
    get_config.cache_clear()
    try:
        for provider_cls, expected_name in (
            (TavilyProvider, "tavily"),
            (SerperProvider, "serper"),
            (ExaProvider, "exa"),
            (BraveProvider, "brave"),
        ):
            outcome = provider_cls().search_outcome("test query", "en", 3, {})
            assert outcome.status == "missing_key"
            assert outcome.provider == expected_name
            assert outcome.error_code == "missing_api_key"
            assert outcome.results == []
    finally:
        get_config.cache_clear()


def test_mcp_web_search_outcome_returns_missing_key_for_unconfigured_provider(
    monkeypatch,
) -> None:
    """mcp_web_search_outcome distinguishes missing_key from empty results."""
    from backend.mcp_server.tools.web_search import mcp_web_search_outcome

    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setenv("ALLOW_SERVER_SEARCH_KEYS", "false")

    outcome = mcp_web_search_outcome(
        query="veraxi graphrag",
        tool_settings={"web_search": {"provider": "tavily"}},
    )
    assert outcome.status == "missing_key"
    assert outcome.provider == "tavily"
    assert outcome.error_code == "missing_api_key"
    assert outcome.results == []


def test_tool_registry_web_search_surfaces_missing_key_status(monkeypatch) -> None:
    """MCP _handle_web_search returns structured outcome JSON on missing_key."""
    import json

    from backend.mcp_server.handlers.tool_registry import _handle_web_search

    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setenv("ALLOW_SERVER_SEARCH_KEYS", "false")

    content = _handle_web_search(
        {
            "query": "veraxi",
            "_tool_settings": {"web_search": {"provider": "tavily"}},
        },
        tenant_id="tenant-a",
    )
    payload = json.loads(content[0].text)
    assert payload["status"] == "missing_key"
    assert payload["provider"] == "tavily"
    assert payload["error_code"] == "missing_api_key"
    assert payload["results"] == []


def test_builtin_handler_web_search_surfaces_missing_key_diagnostic(monkeypatch) -> None:
    """builtin_handlers._handle_web_search emits diagnostic hit on missing_key instead of empty."""
    from backend.mcp_server.dispatch.builtin_handlers import (
        ToolDispatchContext,
        _handle_web_search,
    )

    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setenv("ALLOW_SERVER_SEARCH_KEYS", "false")

    ctx = ToolDispatchContext(
        tool_name="mcp_web_search",
        tool_input={"query": "veraxi"},
        tenant_id="tenant-a",
        tool_settings={"web_search": {"enabled": True, "provider": "tavily"}},
        settings={"web_search": {"enabled": True, "provider": "tavily"}},
        config=None,
        doc_tools_enabled=False,
    )
    hits, extra = _handle_web_search(ctx)
    assert extra == []
    assert len(hits) == 1
    assert hits[0].payload["retrieval_status"] == "missing_key"
    assert "missing_key" in hits[0].payload["text"]


def test_web_specialist_node_surfaces_missing_key_status(monkeypatch) -> None:
    """Multi-agent web_specialist_node surfaces missing_key instead of silent empty."""
    import asyncio

    from backend.mcp_server.orchestrator_multi_agent import web_specialist_node

    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setenv("ALLOW_SERVER_SEARCH_KEYS", "false")

    out = asyncio.run(
        web_specialist_node(
            {
                "query": "veraxi graphrag",
                "tool_settings": {"web_search": {"enabled": True, "provider": "tavily"}},
            }
        )
    )
    assert out["web_search_status"] == "missing_key"
    assert "MISSING_KEY" in out["web_data"]
    assert "tavily" in out["web_data"]


def test_ephemeral_web_rag_surfaces_missing_key_status(monkeypatch) -> None:
    """mcp_ephemeral_web_rag returns structured status/provider/error_code on missing_key."""
    from backend.mcp_server.tools.ephemeral_web_rag import mcp_ephemeral_web_rag

    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setenv("ALLOW_SERVER_SEARCH_KEYS", "false")

    res = mcp_ephemeral_web_rag(
        query="veraxi graphrag",
        tenant_id="tenant-a",
        tool_settings={"web_search": {"enabled": True, "provider": "tavily"}},
    )
    assert res["status"] == "missing_key"
    assert res["provider"] == "tavily"
    assert res["error_code"] == "missing_api_key"
    assert res["results"] == []
