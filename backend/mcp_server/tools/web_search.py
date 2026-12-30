"""
MCP web search tool — SearXNG search with optional page-content enrichment.

Pipeline:
  1. Optimize and sanitize user query terms to maximize engine hit accuracy.
  2. Query SearXNG (or configured provider) → get title, url, content (short snippet per result).
  3. If a scraper is configured in tool_settings, check freshness cache and concurrently
     fetch uncached pages, replacing `content` with the full extracted text.
  4. Return results to the LLM for synthesis and citation.

IMPORTANT (to LLM): When citing sources in your response, use inline markdown
links with the source title and the exact URL from the results
(e.g. [Yahoo Finance](https://finance.yahoo.com/...), [Reuters](https://www.reuters.com/...)).
Do not use bare numbers (like [1]) as citations.
"""

from __future__ import annotations

import logging

import sentry_sdk

from backend.mcp_server.tools.query_optimizer import (
    inject_temporal_context,
    optimize_search_query,
)
from backend.mcp_server.tools.scrapers import build_scraper
from backend.mcp_server.tools.scrapers.cache import ScrapeCache
from backend.mcp_server.tools.search_outcome import SearchOutcome
from backend.mcp_server.tools.search_providers import get_search_provider

logger = logging.getLogger(__name__)

# Maximum pages to enrich with full content (caps latency impact).
_DEFAULT_MAX_FETCH = 5
# Total time budget (seconds) shared across all concurrent fetches.
_TOTAL_FETCH_BUDGET = 10.0


def mcp_web_search_outcome(
    query: str,
    language: str = "auto",
    max_results: int = 10,
    tool_settings: dict | None = None,
) -> SearchOutcome:
    """Run web search and return a structured ``SearchOutcome`` (ok/empty/degraded/failed/missing_key)."""
    tool_settings = tool_settings or {}
    web_settings = tool_settings.get("web_search") or {}

    optimized_q = optimize_search_query(query)
    search_q = inject_temporal_context(optimized_q if optimized_q else query)

    provider = get_search_provider(web_settings)
    outcome = provider.search_outcome(search_q, language, max_results, web_settings)
    if not outcome.results:
        return outcome

    enriched = _enrich(outcome.results, web_settings)
    return SearchOutcome(
        results=enriched,
        status=outcome.status,
        provider=outcome.provider,
        error_code=outcome.error_code,
    )


def mcp_web_search(
    query: str,
    language: str = "auto",
    max_results: int = 10,
    tool_settings: dict | None = None,
) -> list[dict]:
    """
    Performs a web search using the configured SearXNG instance, then optionally
    enriches results with full page content via the configured scraper strategy.

    IMPORTANT: When citing sources, you MUST use inline markdown links containing the source title EXACTLY as it appears in the results and the exact URL from the results (e.g. `[Yahoo Finance](https://finance.yahoo.com/...)`, `[Reuters](https://www.reuters.com/...)`). Always repeat the full markdown link on every claim or table row—NEVER write shorthand like "Same source", "Same article", or "Ibid.", and NEVER use bare numeric citations like `[1]`. ONLY cite URLs explicitly provided in the results.

    Args:
        query: The search string.
        language: ISO 639-1 language code (e.g. 'en-US', 'es', 'ja') to filter
            results. You MUST detect the language of the user's query and provide
            the specific code to avoid IP-based geolocation issues (do not use
            'auto' or 'all').
    Returns:
        List of dicts with 'title', 'url', and 'content'.
    """
    return mcp_web_search_outcome(
        query=query,
        language=language,
        max_results=max_results,
        tool_settings=tool_settings,
    ).results


# ── private helpers ────────────────────────────────────────────────────────────


def _enrich(results: list[dict], web_settings: dict) -> list[dict]:
    """
    Optionally replace `content` fields with full page text from the scraper.

    Only enriches the top _DEFAULT_MAX_FETCH results. Checks local freshness
    cache first, and only invokes network scrapers for uncached URLs.
    Keeps the original snippet for any URL the scraper fails to fetch.
    """
    scraper = build_scraper(web_settings)
    if scraper is None:
        return results

    max_fetch = int(web_settings.get("scraper_max_pages") or _DEFAULT_MAX_FETCH)
    candidate_urls = [r["url"] for r in results[:max_fetch] if r.get("url")]

    if not candidate_urls:
        return results

    # 1. Resolve cached contents first (deduplication)
    enriched: dict[str, str] = {}
    urls_to_fetch: list[str] = []
    for u in candidate_urls:
        cached_text = ScrapeCache.get(u)
        if cached_text:
            enriched[u] = cached_text
        else:
            urls_to_fetch.append(u)

    # 2. Concurrently fetch only uncached URLs
    if urls_to_fetch:
        timeout_per_url = _TOTAL_FETCH_BUDGET / max(len(urls_to_fetch), 1)
        try:
            newly_fetched = scraper.fetch_batch(
                urls_to_fetch, timeout_per_url=timeout_per_url
            )
            enriched.update(newly_fetched)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as exc:
            # Never let scraping failures break the search result entirely.
            sentry_sdk.capture_exception(exc)
            logger.error("Scraper fetch_batch raised unexpectedly: %s", exc)

    # 3. Populate results with extracted content
    for result in results:
        url = result.get("url", "")
        full_text = enriched.get(url)
        if full_text:
            # Truncate to 4000 chars to stay within typical context windows
            result["content"] = full_text[:4000]

    return results
