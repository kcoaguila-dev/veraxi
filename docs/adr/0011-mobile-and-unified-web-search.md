# 11. Mobile and Unified Web Search Architecture

Date: 2026-12-07

## Status

Accepted

## Context

Veraxi's web search was originally designed around a self-hosted Docker SearXNG instance (`SEARXNG_URL`), with `web_search_dialog.dart` defaulting to `SearXNG` and an empty URL field. On mobile (Android/iOS) and in standalone on-device (`fllama` `.gguf`) mode, this creates three problems:

1. **First-run brick wall**: Mobile users without a self-hosted SearXNG container cannot use web search without manual configuration.
2. **Schema & storage mismatches**: `web_search_dialog.dart` stored Tavily keys under `serper_api_key`, sent display strings (`'Tavily API'`, `'Trafilatura (local)'`) that did not match `search_providers.py` / `scrapers/__init__.py`, and persisted API keys in plaintext `SharedPreferences` instead of `FlutterSecureStorage`.
3. **On-device local chat isolation**: `LocalChatDataSource` (`.gguf` via `fllama`) ignored `tool_settings['web_search']` completely, while `AgentToolRouter._webSearch` used raw regex on `html.duckduckgo.com` and discarded titles and URLs.

## Decision

1. **Unified Canonical Contract (`tool_settings["web_search"]`)**:
   - Canonical lowercase slugs across Flutter, FastAPI/MCP, and `vx` CLI:
     - `provider`: `auto | webview | tavily | exa | brave | serper | searxng | duckduckgo | wikipedia`
     - `scraper`: `auto | none | trafilatura | readability_webview | jina | firecrawl | serper_scrape | tavily_extract`
   - Legacy display strings (e.g., `'Tavily API'`, `'Trafilatura (local)'`) remain accepted via normalization helpers for backward compatibility.
   - When `provider` is omitted in backend `mcp_web_search` calls, `SearXNGProvider` remains the default to preserve existing backend test contracts. When `provider == "auto"` (the new Flutter UI default), `AutoSearchProvider` runs `SearXNG (if configured) → DuckDuckGo → Wikipedia`.

2. **Secrets Isolation on Client**:
   - Search and scraper API keys are stored in `ApiKeyStorage` (`flutter_secure_storage`) under `web_search_<provider>` keys, never in `SharedPreferences`.
   - Legacy plaintext keys in `SharedPreferences` are migrated once on load and scrubbed.
   - Only the active provider/scraper key is hydrated into outbound `tool_settings['web_search']` per request.

3. **On-Device & Mobile Execution (`MobileWebSearchService`)**:
   - Standalone `.gguf` (`fllama`) chats run deterministic pre-search when `web_search.enabled == true`, because small 1.5B–4B local models do not reliably execute multi-turn JSON tool-calling loops.
   - `MobileWebSearchService` supports direct BYOK HTTPS providers (`tavily`, `exa`, `brave`, `serper`, `searxng`), zero-key `duckduckgo` + `wikipedia`, and (on Android/iOS) an off-screen `webview_flutter` search & DOM extraction engine that leverages the phone's residential IP and OS browser stack without automated CAPTCHA bypassing.
   - Extracted pages are chunked and ranked with a pure-Dart BM25 ranker (`Bm25ChunkRanker`) into a strict token budget with `[Title](URL)` citations, emitting `on_tool_start` / `on_tool_end` events matching the backend SSE schema.

4. **Runtime Boundaries**:
   - **Native LangGraph (`veraxi`)**: Uses `backend/mcp_server/tools/search_providers.py` and `scrapers/`.
   - **On-Device (`fllama`)**: Uses `MobileWebSearchService` + `Bm25ChunkRanker`.
   - **External ACP (`antigravity_acp`, ADR-0005)**: Out of scope; ACP agent owns its own web tools.

## Consequences

- **Positive**: Zero-config web search works out of the box on Android/iOS and desktop; zero new Python or Dart dependencies; API keys are encrypted at rest on mobile; grounded `[Title](URL)` citations work identically across local and cloud modes.
- **Negative**: Small on-device models rely on deterministic pre-search rather than autonomous multi-hop search tool loops; mobile WebView search requires an active widget tree mount on Android/iOS and falls back to HTTP/Wikipedia in headless/desktop/test environments.
