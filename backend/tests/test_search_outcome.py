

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
