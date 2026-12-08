"""
Scraper strategy factory.

Scrapers enrich SearXNG search results by fetching the actual page content,
giving the LLM the full article text instead of only the ~200-char search snippet.

Dependency direction (per AGENTS.md): mcp_server/tools → (no imports from retrieval/storage)
"""

from backend.mcp_server.tools.scrapers.base import PageScraper, ScraperResult
from backend.mcp_server.tools.scrapers.cache import ScrapeCache
from backend.mcp_server.tools.scrapers.firecrawl_scraper import FirecrawlScraper
from backend.mcp_server.tools.scrapers.jina_scraper import JinaScraper
from backend.mcp_server.tools.scrapers.robots_gate import RobotsGate
from backend.mcp_server.tools.scrapers.trafilatura_scraper import TrafilaturaScraper

__all__ = [
    "PageScraper",
    "RobotsGate",
    "ScrapeCache",
    "ScraperResult",
    "build_scraper",
]


_SCRAPER_ALIASES: dict[str, str] = {
    "none": "none",
    "": "none",
    "serper scrape api": "none",
    "serper_scrape": "none",
    "tavily extract api": "none",
    "tavily_extract": "none",
    "auto": "trafilatura",
    "auto (recommended)": "trafilatura",
    "readability_webview": "trafilatura",
    "trafilatura": "trafilatura",
    "trafilatura (local)": "trafilatura",
    "jina": "jina",
    "jina reader": "jina",
    "firecrawl": "firecrawl",
    "firecrawl api": "firecrawl",
}


def build_scraper(web_settings: dict) -> "PageScraper | None":
    """
    Factory: returns the appropriate PageScraper based on user tool_settings,
    or None if no scraper is selected (snippet-only mode).

    Args:
        web_settings: the ``tool_settings['web_search']`` dict from the client.
    """
    raw_name = str(web_settings.get("scraper") or "None").strip().lower()
    canonical = _SCRAPER_ALIASES.get(raw_name, raw_name)

    if canonical == "none":
        # Serper/Tavily extract APIs are handled by those providers' search results
        # directly — we don't implement a separate fetch step for them here.
        return None

    if canonical == "trafilatura":
        return TrafilaturaScraper()

    if canonical == "jina":
        api_key = (
            web_settings.get("jina_api_key")
            or web_settings.get("api_key")
            or ""
        )
        return JinaScraper(api_key=api_key)

    if canonical == "firecrawl":
        base_url = web_settings.get("firecrawl_url") or "https://api.firecrawl.dev"
        api_key = web_settings.get("firecrawl_api_key") or ""
        return FirecrawlScraper(base_url=base_url.rstrip("/"), api_key=api_key)

    return None
