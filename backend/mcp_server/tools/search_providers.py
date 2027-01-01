"""
Search providers for Veraxi Web Search.

Supports multiple backends (SearXNG, Tavily, DuckDuckGo, Wikipedia) with a unified interface
returning a list of dicts: [{'title': str, 'url': str, 'content': str, 'snippet': str}].

Includes resilient multi-endpoint resolution and fallback chains inspired by AI_PROJECT.
"""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod

import sentry_sdk
from backend.config import get_config
from backend.mcp_server.tools.scrapers.headers import get_browser_headers
from backend.mcp_server.tools.scrapers.sanitizer import (
    apply_authority_weights,
    is_bot_challenge_or_boilerplate,
)
from backend.mcp_server.tools.search_outcome import (
    SearchOutcome,
    classify_search_exception,
    missing_key_outcome,
    outcome_from_results,
)
from backend.security.ssrf import (
    SsrfBlockedError,
    fetch_external_url_safe,
    validate_external_url,
)
from backend.storage.errors import HTTP_ERRORS, PARSE_ERRORS

logger = logging.getLogger(__name__)


class SearchProvider(ABC):
    """Abstract base class for web search providers returning standardized result dicts."""

    provider_name: str = "search"
    api_key_setting: str | None = None
    api_key_env_var: str | None = None

    @abstractmethod
    def search(
        self, query: str, language: str, max_results: int, web_settings: dict
    ) -> list[dict]:
        """Execute search and return standardized results."""

    def search_outcome(
        self, query: str, language: str, max_results: int, web_settings: dict
    ) -> SearchOutcome:
        """Execute search and return a structured SearchOutcome."""
        if self.api_key_setting and self.api_key_env_var:
            key = _resolve_api_key(
                web_settings, self.api_key_setting, self.api_key_env_var
            )
            if not key:
                return missing_key_outcome(provider=self.provider_name)
        try:
            results = self.search(query, language, max_results, web_settings)
        except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,) as exc:
            return classify_search_exception(exc, provider=self.provider_name)
        return outcome_from_results(results, provider=self.provider_name)


class DuckDuckGoProvider(SearchProvider):
    """
    Zero-key public DuckDuckGo search provider.
    Uses duckduckgo_search (DDGS) with TLS impersonation, with direct HTTP fallback.
    Immune to API quotas and acts as a sovereign zero-key provider.
    """

    provider_name = "duckduckgo"

    def search(
        self, query: str, language: str, max_results: int, web_settings: dict
    ) -> list[dict]:
        """Search DuckDuckGo via DDGS with direct HTTP fallback."""
        clean_query = query.strip()
        results: list[dict] = []

        # 1. Primary: Use duckduckgo_search (DDGS) for rich titles and snippets
        try:
            from duckduckgo_search import DDGS

            region = "wt-wt"
            if language and len(language) == 2:
                region = f"{language.lower()}-{language.lower()}"

            with DDGS() as ddgs:
                raw_hits = list(
                    ddgs.text(clean_query, region=region, max_results=max_results)
                )
                for item in raw_hits:
                    title = item.get("title", "").strip()
                    url = item.get("href", "").strip()
                    snippet = item.get("body", "").strip()
                    if url and (title or snippet):
                        results.append(
                            {
                                "title": title or "Web Source",
                                "url": url,
                                "content": snippet,
                                "snippet": snippet,
                            }
                        )
                if results:
                    return results
        except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,) as exc:
            logger.debug(
                "DDGS query failed or unavailable, falling back to direct parser: %s",
                exc,
            )

        # 2. Resilient Fallback: Direct HTTP search
        encoded = urllib.parse.quote_plus(clean_query)
        url = f"https://html.duckduckgo.com/html/?q={encoded}"

        headers = get_browser_headers()
        req = urllib.request.Request(url, headers=headers)

        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status != 200:
                    return []
                html = resp.read().decode("utf-8", errors="replace")

            snippet_pattern = re.compile(
                r'<a class="result__snippet[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
                re.DOTALL,
            )

            raw_snippets = snippet_pattern.findall(html)
            for link, snippet_raw in raw_snippets[:max_results]:
                clean_snippet = re.sub(r"<[^>]*>", "", snippet_raw).strip()
                clean_snippet = (
                    clean_snippet.replace("&quot;", '"')
                    .replace("&amp;", "&")
                    .replace("&#x27;", "'")
                )
                actual_url = link
                if "uddg=" in link:
                    try:
                        query_params = urllib.parse.parse_qs(
                            urllib.parse.urlparse(link).query
                        )
                        actual_url = query_params.get("uddg", [link])[0]
                    except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,):
                        actual_url = link

                title = (
                    actual_url.split("/")[-1].replace("-", " ").title() or "Web Source"
                )
                results.append(
                    {
                        "title": title,
                        "url": actual_url,
                        "content": clean_snippet,
                        "snippet": clean_snippet,
                    }
                )
        except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,) as exc:
            sentry_sdk.capture_exception(exc)
            logger.warning("DuckDuckGo direct HTTP search failed: %s", exc)

        return results


class WikipediaProvider(SearchProvider):
    """
    Academic and open knowledge discovery provider via Wikipedia REST API.
    Zero-key, high-veracity, immune to commercial search engine bot blocks.
    Inspired by AI_PROJECT's AcademicAdapter.
    """

    provider_name = "wikipedia"

    def search(
        self, query: str, language: str, max_results: int, web_settings: dict
    ) -> list[dict]:
        """Query Wikipedia OpenSearch and fetch REST page summaries."""
        clean_query = query.strip()
        encoded = urllib.parse.quote_plus(clean_query)
        lang_code = (
            language.lower()
            if language and len(language) == 2 and language.isalpha()
            else "en"
        )
        opensearch_url = f"https://{lang_code}.wikipedia.org/w/api.php?action=opensearch&search={encoded}&limit={max_results}&namespace=0&format=json"

        headers = get_browser_headers({"Accept": "application/json"})
        results: list[dict] = []

        try:
            req = urllib.request.Request(opensearch_url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status != 200:
                    return []
                data = json.loads(resp.read().decode("utf-8"))

            titles = data[1] if len(data) > 1 else []
            links = data[3] if len(data) > 3 else []

            for title, link in zip(titles, links):
                if len(results) >= max_results:
                    break
                # Fetch structured summary for veracity
                title_encoded = urllib.parse.quote(title.replace(" ", "_"))
                summary_url = f"https://{lang_code}.wikipedia.org/api/rest_v1/page/summary/{title_encoded}"
                try:
                    s_req = urllib.request.Request(summary_url, headers=headers)
                    with urllib.request.urlopen(s_req, timeout=5) as s_resp:
                        if s_resp.status == 200:
                            s_data = json.loads(s_resp.read().decode("utf-8"))
                            extract = s_data.get("extract", "")
                            if extract:
                                results.append(
                                    {
                                        "title": title,
                                        "url": link,
                                        "content": extract,
                                        "snippet": extract,
                                    }
                                )
                except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,) as exc:
                    logger.debug(
                        "Failed fetching Wikipedia summary for %s: %s", title, exc
                    )
                    continue
        except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,) as exc:
            sentry_sdk.capture_exception(exc)
            logger.warning("Wikipedia discovery failed: %s", exc)

        return results


class SearXNGProvider(SearchProvider):
    """
    SearXNG private meta-search engine provider.
    Supports confirmed-working engine whitelist and categories (e.g. science, it).
    Applies heritage domain authority weighting and bot-challenge sanitization.
    """

    provider_name = "searxng"

    def search(
        self, query: str, language: str, max_results: int, web_settings: dict
    ) -> list[dict]:
        """Query the configured or user-overridden SearXNG instance."""
        config = get_config()
        searxng_url = config.searxng_url

        # Allow user to override with their own SearXNG instance (SSRF-validated)
        is_user_override = bool(web_settings.get("searxng_url"))
        if is_user_override:
            try:
                searxng_url = validate_external_url(str(web_settings["searxng_url"]))
            except SsrfBlockedError as exc:
                logger.warning("Blocked unsafe searxng_url override: %s", exc)
                return []

        if not searxng_url:
            logger.error("SEARXNG_URL is not configured.")
            return []

        # 🛡️ SearXNG Parameter & Category optimization (learned from AI_PROJECT)
        # Avoid combining explicit engines with time_range which zeroes results
        params_dict: dict[str, str] = {
            "q": query,
            "format": "json",
        }

        # Categories support (e.g. 'science' for arXiv/Scholar/PubMed; 'it' for GitHub/StackOverflow)
        if web_settings.get("categories"):
            params_dict["categories"] = web_settings["categories"]
        else:
            # Engines fallback whitelist avoiding CAPTCHA-suspended / honeypot engines
            params_dict["engines"] = web_settings.get(
                "engines", "yandex,bing news,wikipedia"
            )

        if language and language.lower() not in ("auto", "all"):
            params_dict["language"] = language
        else:
            # Default to English to prevent geo-IP localized defaults on cloud servers
            params_dict["language"] = "en"

        url = f"{searxng_url}?{urllib.parse.urlencode(params_dict)}"
        results: list[dict] = []

        try:
            raw_timeout = web_settings.get("_timeout")
            timeout = max(1, min(int(raw_timeout), 15)) if raw_timeout is not None else 10
        except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,):
            timeout = 10

        try:
            if is_user_override:
                body, _, _ = fetch_external_url_safe(
                    url,
                    headers=get_browser_headers(),
                    timeout=timeout,
                    max_bytes=5 * 1024 * 1024,
                    max_redirects=3,
                    allow_private=None,
                )
            else:
                req = urllib.request.Request(url, headers=get_browser_headers())
                with urllib.request.urlopen(req, timeout=timeout) as response:
                    if response.status != 200:
                        logger.error("SearXNG returned status %s", response.status)
                        return []
                    body = response.read(5 * 1024 * 1024)
            data = json.loads(body.decode("utf-8"))
            seen_urls = set()
            for res in data.get("results", []):
                u = res.get("url", "").strip()
                content = res.get("content", "").strip()
                if not u or u in seen_urls:
                    continue
                # Reject bot challenges in snippets
                if is_bot_challenge_or_boilerplate(content):
                    continue
                seen_urls.add(u)
                results.append(
                    {
                        "title": res.get("title", ""),
                        "url": u,
                        "content": content,
                        "snippet": content,
                        "score": float(res.get("score") or 1.0),
                    }
                )
        except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,) as exc:
            sentry_sdk.capture_exception(exc)
            logger.error("SearXNG search failed: %s", exc)
            return []

        # 🏛️ Apply heritage domain authority weighting (.edu, .gov, arxiv, nature, reuters)
        ranked = apply_authority_weights(results)
        return ranked[:max_results]


def _resolve_api_key(web_settings: dict, key_name: str, env_var: str) -> str:
    """Resolve an API key strictly from its provider-specific setting or (if allowed) env.

    Never falls back to a generic ``api_key`` field so a tenant's key for one
    vendor cannot leak to a different search provider. Server-side environment
    fallback is gated on ``config.allow_server_search_keys`` (enabled by default
    for self-hosted installs; disabled in hosted multi-tenant deployments).
    """
    explicit = (web_settings.get(key_name) or "").strip()
    if explicit:
        return explicit
    try:
        allow_env = get_config().allow_server_search_keys
    except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,):
        allow_env = os.environ.get("ALLOW_SERVER_SEARCH_KEYS", "true").lower() == "true"
    if not allow_env:
        return ""
    return (os.environ.get(env_var) or "").strip()


def _post_json(url: str, payload: dict, headers: dict, timeout: int = 10) -> dict | None:
    """POST JSON payload and return parsed response dict, or None on error."""
    body = json.dumps(payload).encode("utf-8")
    req_headers = get_browser_headers({"Content-Type": "application/json", **headers})
    req = urllib.request.Request(url, data=body, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        if response.status != 200:
            logger.error("HTTP %s from %s", response.status, url)
            return None
        return json.loads(response.read().decode("utf-8"))


class TavilyProvider(SearchProvider):
    """Tavily Search API provider (https://api.tavily.com/search)."""

    provider_name = "tavily"
    api_key_setting = "tavily_api_key"
    api_key_env_var = "TAVILY_API_KEY"

    def search(
        self, query: str, language: str, max_results: int, web_settings: dict
    ) -> list[dict]:
        """Query the Tavily Search API and normalize results."""
        api_key = _resolve_api_key(web_settings, "tavily_api_key", "TAVILY_API_KEY")
        if not api_key:
            logger.error("Tavily API key is not configured in settings or environment.")
            return []

        payload = {
            "api_key": api_key,
            "query": query,
            "search_depth": "basic",
            "max_results": max_results,
            "include_answer": False,
        }
        try:
            data = _post_json("https://api.tavily.com/search", payload, {})
            if not data:
                return []
            return [
                {
                    "title": res.get("title", ""),
                    "url": res.get("url", ""),
                    "content": res.get("content", ""),
                    "snippet": res.get("content", ""),
                }
                for res in data.get("results", [])
                if res.get("url")
            ]
        except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,) as exc:
            sentry_sdk.capture_exception(exc)
            logger.error("Tavily search failed: %s", exc)
            return []


class SerperProvider(SearchProvider):
    """Google Serper API provider (https://google.serper.dev/search)."""

    provider_name = "serper"
    api_key_setting = "serper_api_key"
    api_key_env_var = "SERPER_API_KEY"

    def search(
        self, query: str, language: str, max_results: int, web_settings: dict
    ) -> list[dict]:
        """Query the Google Serper API and normalize organic results."""
        api_key = _resolve_api_key(web_settings, "serper_api_key", "SERPER_API_KEY")
        if not api_key:
            logger.error("Serper API key is not configured in settings or environment.")
            return []

        payload: dict[str, object] = {"q": query, "num": max_results}
        if language and language.lower() not in ("auto", "all"):
            payload["hl"] = language.split("-")[0].lower()

        try:
            data = _post_json(
                "https://google.serper.dev/search",
                payload,
                {"X-API-KEY": api_key},
            )
            if not data:
                return []
            return [
                {
                    "title": item.get("title", ""),
                    "url": item.get("link", ""),
                    "content": item.get("snippet", ""),
                    "snippet": item.get("snippet", ""),
                }
                for item in data.get("organic", [])[:max_results]
                if item.get("link")
            ]
        except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,) as exc:
            sentry_sdk.capture_exception(exc)
            logger.error("Serper search failed: %s", exc)
            return []


class ExaProvider(SearchProvider):
    """Exa semantic search provider (https://api.exa.ai/search)."""

    provider_name = "exa"
    api_key_setting = "exa_api_key"
    api_key_env_var = "EXA_API_KEY"

    def search(
        self, query: str, language: str, max_results: int, web_settings: dict
    ) -> list[dict]:
        """Query the Exa semantic search API and normalize highlights/text."""
        api_key = _resolve_api_key(web_settings, "exa_api_key", "EXA_API_KEY")
        if not api_key:
            logger.error("Exa API key is not configured in settings or environment.")
            return []

        payload = {
            "query": query,
            "numResults": max_results,
            "contents": {"text": {"maxCharacters": 1500}},
        }
        try:
            data = _post_json(
                "https://api.exa.ai/search",
                payload,
                {"x-api-key": api_key},
            )
            if not data:
                return []
            results: list[dict] = []
            for item in data.get("results", [])[:max_results]:
                url = item.get("url", "")
                if not url:
                    continue
                text = (item.get("text") or "").strip()
                highlights = item.get("highlights") or []
                snippet = (
                    highlights[0].strip() if highlights else text[:300]
                )
                results.append(
                    {
                        "title": item.get("title", "") or url,
                        "url": url,
                        "content": text or snippet,
                        "snippet": snippet,
                    }
                )
            return results
        except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,) as exc:
            sentry_sdk.capture_exception(exc)
            logger.error("Exa search failed: %s", exc)
            return []


class BraveProvider(SearchProvider):
    """Brave Search API provider (https://api.search.brave.com/res/v1/web/search)."""

    provider_name = "brave"
    api_key_setting = "brave_api_key"
    api_key_env_var = "BRAVE_API_KEY"

    def search(
        self, query: str, language: str, max_results: int, web_settings: dict
    ) -> list[dict]:
        """Query the Brave Search REST API and normalize web results."""
        api_key = _resolve_api_key(web_settings, "brave_api_key", "BRAVE_API_KEY")
        if not api_key:
            logger.error("Brave API key is not configured in settings or environment.")
            return []

        params = {
            "q": query,
            "count": str(max(1, min(max_results, 20))),
        }
        url = f"https://api.search.brave.com/res/v1/web/search?{urllib.parse.urlencode(params)}"
        headers = get_browser_headers(
            {
                "Accept": "application/json",
                "X-Subscription-Token": api_key,
            }
        )
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as response:
                if response.status != 200:
                    logger.error("Brave Search returned status %s", response.status)
                    return []
                data = json.loads(response.read().decode("utf-8"))
            web_results = (data.get("web") or {}).get("results") or []
            return [
                {
                    "title": item.get("title", ""),
                    "url": item.get("url", ""),
                    "content": item.get("description", ""),
                    "snippet": item.get("description", ""),
                }
                for item in web_results[:max_results]
                if item.get("url")
            ]
        except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,) as exc:
            sentry_sdk.capture_exception(exc)
            logger.error("Brave Search failed: %s", exc)
            return []


class AutoSearchProvider(SearchProvider):
    """Zero-config resilient fallback chain: SearXNG (if configured) -> DuckDuckGo -> Wikipedia."""

    provider_name = "auto"

    def search(
        self, query: str, language: str, max_results: int, web_settings: dict
    ) -> list[dict]:
        """Run the automatic fallback chain across SearXNG, DuckDuckGo, and Wikipedia."""
        config = get_config()
        has_searxng = bool(
            (web_settings.get("searxng_url") or config.searxng_url or "").strip()
        )
        if has_searxng:
            probe_settings = {**web_settings, "_timeout": 3}
            results = SearXNGProvider().search(
                query, language, max_results, probe_settings
            )
            if results:
                return results

        ddg_results = DuckDuckGoProvider().search(query, language, max_results, web_settings)
        if ddg_results:
            return ddg_results

        return WikipediaProvider().search(query, language, max_results, web_settings)


_PROVIDER_ALIASES: dict[str, str] = {
    "auto": "auto",
    "auto (zero-config)": "auto",
    "tavily": "tavily",
    "tavily api": "tavily",
    "serper": "serper",
    "serper api": "serper",
    "exa": "exa",
    "exa api": "exa",
    "brave": "brave",
    "brave search": "brave",
    "brave api": "brave",
    "duckduckgo": "duckduckgo",
    "ddg": "duckduckgo",
    "wikipedia": "wikipedia",
    "academic": "wikipedia",
    "searxng": "searxng",
}


def get_search_provider(web_settings: dict) -> SearchProvider:
    """Factory to return the appropriate search provider based on settings."""
    raw = str(web_settings.get("provider", "SearXNG") or "SearXNG").lower().strip()
    canonical = _PROVIDER_ALIASES.get(raw, raw)

    providers: dict[str, type[SearchProvider]] = {
        "auto": AutoSearchProvider,
        "tavily": TavilyProvider,
        "serper": SerperProvider,
        "exa": ExaProvider,
        "brave": BraveProvider,
        "duckduckgo": DuckDuckGoProvider,
        "wikipedia": WikipediaProvider,
        "searxng": SearXNGProvider,
    }
    cls = providers.get(canonical, SearXNGProvider)
    return cls()
