"""Veraxi Web Engine for Termux & Headless CLI Agents.

Provides multi-provider web search (DuckDuckGo, SearXNG, Serper, Tavily)
and clean markdown page extraction (via Jina Reader).
Designed for mobile (Termux) and desktop agentic workflows.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from veraxi.cli.config import load_cli_config, set_config_value

SUPPORTED_PROVIDERS = {
    "duckduckgo": {
        "label": "DuckDuckGo",
        "description": "Zero-key public HTML search (default, zero configuration)",
        "requires_key": False,
    },
    "searxng": {
        "label": "SearXNG",
        "description": "Self-hosted private meta-search engine (Docker / localhost:8080)",
        "requires_key": False,
        "config_key": "searxng_url",
        "env_var": "SEARXNG_URL",
        "default_url": "http://localhost:8080",
    },
    "serper": {
        "label": "Serper (Google)",
        "description": "High-speed Google Search API for structured web snippets",
        "requires_key": True,
        "config_key": "serper_api_key",
        "env_var": "SERPER_API_KEY",
    },
    "tavily": {
        "label": "Tavily",
        "description": "AI-native search engine optimized for LLM agent context",
        "requires_key": True,
        "config_key": "tavily_api_key",
        "env_var": "TAVILY_API_KEY",
    },
    "wikipedia": {
        "label": "Wikipedia",
        "description": "Zero-key academic & encyclopedic knowledge discovery",
        "requires_key": False,
    },
}


def _search_duckduckgo(query: str, limit: int = 5) -> list[dict[str, str]]:
    clean_query = query.strip()
    results: list[dict[str, str]] = []

    # 1. Primary: Use duckduckgo_search (DDGS) with TLS impersonation
    try:
        from duckduckgo_search import DDGS

        with DDGS() as ddgs:
            raw_hits = list(ddgs.text(clean_query, max_results=limit))
            for item in raw_hits:
                url = item.get("href", "").strip()
                snippet = item.get("body", "").strip()
                if url:
                    results.append({"snippet": snippet, "url": url})
            if results:
                return results
    except (OSError, RuntimeError, ValueError) as _exc:
        logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    # 2. Resilient fallback: Direct HTTP scraping
    encoded = urllib.parse.quote_plus(clean_query)
    url = f"https://html.duckduckgo.com/html/?q={encoded}"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
    }

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            html = resp.read().decode("utf-8", errors="replace")
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError) as e:
        print(f"Error connecting to DuckDuckGo: {e}", file=sys.stderr)
        return []

    snippet_pattern = re.compile(
        r'<a class="result__snippet[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
        re.DOTALL,
    )
    generic_pattern = re.compile(
        r'class="result__snippet"[^>]*>(.*?)<\/(?:td|a|div)>',
        re.DOTALL,
    )

    results = []
    matches = snippet_pattern.findall(html)
    if matches:
        for link, snippet_raw in matches[:limit]:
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
                except (OSError, RuntimeError, ValueError, TimeoutError, ImportError):
                    actual_url = link

            results.append({"snippet": clean_snippet, "url": actual_url})
    else:
        generic_matches = generic_pattern.findall(html)
        for snippet_raw in generic_matches[:limit]:
            clean_snippet = re.sub(r"<[^>]*>", "", snippet_raw).strip()
            clean_snippet = (
                clean_snippet.replace("&quot;", '"')
                .replace("&amp;", "&")
                .replace("&#x27;", "'")
            )
            results.append({"snippet": clean_snippet, "url": ""})

    return results


def _search_searxng(
    query: str, limit: int = 5, base_url: str = "http://localhost:8080"
) -> list[dict[str, str]]:
    clean_url = base_url.rstrip("/")
    target = f"{clean_url}/search" if not clean_url.endswith("/search") else clean_url
    params = urllib.parse.urlencode({"q": query, "format": "json"})
    req_url = f"{target}?{params}"

    req = urllib.request.Request(
        req_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            results = []
            for item in data.get("results", [])[:limit]:
                snippet = item.get("content") or item.get("snippet") or ""
                results.append({"snippet": snippet.strip(), "url": item.get("url", "")})
            return results
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError) as e:
        print(
            f"Error querying SearXNG ({clean_url}): {e}.",
            file=sys.stderr,
        )
        return []


def _search_wikipedia(query: str, limit: int = 5) -> list[dict[str, str]]:
    clean_query = query.strip()
    encoded = urllib.parse.quote_plus(clean_query)
    url = f"https://en.wikipedia.org/w/api.php?action=opensearch&search={encoded}&limit={limit}&namespace=0&format=json"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, headers=headers)
    results = []
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            titles = data[1] if len(data) > 1 else []
            links = data[3] if len(data) > 3 else []
            for title, link in zip(titles[:limit], links[:limit]):
                title_enc = urllib.parse.quote(title.replace(" ", "_"))
                s_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{title_enc}"
                s_req = urllib.request.Request(s_url, headers=headers)
                try:
                    with urllib.request.urlopen(s_req, timeout=5) as s_resp:
                        s_data = json.loads(s_resp.read().decode("utf-8"))
                        snippet = s_data.get("extract", "")
                        results.append({"snippet": snippet.strip(), "url": link})
                except (OSError, RuntimeError, ValueError, TimeoutError, ImportError):
                    results.append({"snippet": title, "url": link})
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError) as e:
        print(
            f"Error querying Wikipedia: {e}.",
            file=sys.stderr,
        )
        return []
    return results


def _search_serper(
    query: str, limit: int = 5, api_key: str | None = None
) -> list[dict[str, str]]:
    if not api_key:
        print(
            "Error: Serper API key missing.",
            file=sys.stderr,
        )
        return []

    req = urllib.request.Request(
        "https://google.serper.dev/search",
        data=json.dumps({"q": query, "num": limit}).encode("utf-8"),
        headers={
            "X-API-KEY": api_key,
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            results = []
            for item in data.get("organic", [])[:limit]:
                results.append(
                    {
                        "snippet": item.get("snippet", "").strip(),
                        "url": item.get("link", ""),
                    }
                )
            return results
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError) as e:
        print(f"Error querying Serper: {e}.", file=sys.stderr)
        return []


def _search_tavily(
    query: str, limit: int = 5, api_key: str | None = None
) -> list[dict[str, str]]:
    if not api_key:
        print(
            "Error: Tavily API key missing.",
            file=sys.stderr,
        )
        return []

    req = urllib.request.Request(
        "https://api.tavily.com/search",
        data=json.dumps(
            {"api_key": api_key, "query": query, "max_results": limit}
        ).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            results = []
            for item in data.get("results", [])[:limit]:
                results.append(
                    {
                        "snippet": item.get("content", "").strip(),
                        "url": item.get("url", ""),
                    }
                )
            return results
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError) as e:
        print(f"Error querying Tavily: {e}.", file=sys.stderr)
        return []

    req = urllib.request.Request(
        "https://api.tavily.com/search",
        data=json.dumps(
            {"api_key": api_key, "query": query, "max_results": limit}
        ).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "Veraxi-Agent/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            results = []
            for item in data.get("results", [])[:limit]:
                results.append(
                    {
                        "snippet": item.get("content", "").strip(),
                        "url": item.get("url", ""),
                    }
                )
            return results
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError) as e:
        print(
            f"Error querying Tavily: {e}. Falling back to DuckDuckGo.", file=sys.stderr
        )
        return _search_duckduckgo(query, limit)


def _search_exa(
    query: str, limit: int = 5, api_key: str | None = None
) -> list[dict[str, str]]:
    """Query Exa semantic search API."""
    if not api_key:
        print("Error: Exa API key missing.", file=sys.stderr)
        return []
    req = urllib.request.Request(
        "https://api.exa.ai/search",
        data=json.dumps(
            {"query": query, "numResults": limit, "contents": {"text": {"maxCharacters": 800}}}
        ).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-api-key": api_key},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return [
                {
                    "snippet": (item.get("text") or "").strip()[:300],
                    "url": item.get("url", ""),
                }
                for item in data.get("results", [])[:limit]
                if item.get("url")
            ]
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError) as e:
        print(f"Error querying Exa: {e}.", file=sys.stderr)
        return []


def _search_brave(
    query: str, limit: int = 5, api_key: str | None = None
) -> list[dict[str, str]]:
    """Query Brave Search API."""
    if not api_key:
        print("Error: Brave API key missing.", file=sys.stderr)
        return []
    params = urllib.parse.urlencode({"q": query, "count": max(1, min(limit, 20))})
    req = urllib.request.Request(
        f"https://api.search.brave.com/res/v1/web/search?{params}",
        headers={"Accept": "application/json", "X-Subscription-Token": api_key},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            items = (data.get("web") or {}).get("results") or []
            return [
                {
                    "snippet": (item.get("description") or "").strip(),
                    "url": item.get("url", ""),
                }
                for item in items[:limit]
                if item.get("url")
            ]
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError) as e:
        print(f"Error querying Brave Search: {e}.", file=sys.stderr)
        return []


def web_search(
    query: str, limit: int = 5, provider: str | None = None
) -> list[dict[str, str]]:
    """Executes a web search with the active or requested search provider."""
    if not query or not query.strip():
        return []

    cfg = load_cli_config()
    chosen_provider = (
        (
            provider
            or cfg.get("web_provider")
            or os.environ.get("VERAXI_WEB_PROVIDER")
            or "duckduckgo"
        )
        .lower()
        .strip()
    )

    if chosen_provider == "auto":
        searxng_url = cfg.get("searxng_url") or os.environ.get("SEARXNG_URL")
        if searxng_url:
            res = _search_searxng(query, limit, base_url=searxng_url)
            if res:
                return res
        res = _search_duckduckgo(query, limit)
        return res if res else _search_wikipedia(query, limit)
    elif chosen_provider == "searxng":
        searxng_url = (
            cfg.get("searxng_url")
            or os.environ.get("SEARXNG_URL")
            or "http://localhost:8080"
        )
        return _search_searxng(query, limit, base_url=searxng_url)
    elif chosen_provider == "serper":
        serper_key = cfg.get("serper_api_key") or os.environ.get("SERPER_API_KEY")
        return _search_serper(query, limit, api_key=serper_key)
    elif chosen_provider == "tavily":
        tavily_key = cfg.get("tavily_api_key") or os.environ.get("TAVILY_API_KEY")
        return _search_tavily(query, limit, api_key=tavily_key)
    elif chosen_provider == "exa":
        exa_key = cfg.get("exa_api_key") or os.environ.get("EXA_API_KEY")
        return _search_exa(query, limit, api_key=exa_key)
    elif chosen_provider == "brave":
        brave_key = cfg.get("brave_api_key") or os.environ.get("BRAVE_API_KEY")
        return _search_brave(query, limit, api_key=brave_key)
    elif chosen_provider == "wikipedia":
        return _search_wikipedia(query, limit)
    else:
        return _search_duckduckgo(query, limit)


class _VisibleTextHTMLParser(HTMLParser):
    """Extracts visible text from HTML, skipping script/style content.

    Uses the stdlib HTML parser instead of regex tag filtering: the parser
    tokenizes tags properly, so closing tags with whitespace or attributes
    (e.g. ``</script >`` or ``</script\\n>``) still end the skipped region.
    """

    _SKIP_TAGS = frozenset({"script", "style"})
    _BLOCK_TAGS = frozenset({
        "address", "article", "aside", "blockquote", "br", "dd", "div",
        "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form",
        "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main",
        "nav", "ol", "p", "pre", "section", "table", "td", "th", "tr", "ul",
    })

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0 and tag in self._BLOCK_TAGS:
            self._chunks.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
        elif self._skip_depth == 0 and tag in self._BLOCK_TAGS:
            self._chunks.append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._chunks.append(data)

    def get_text(self) -> str:
        """Returns the collected visible text with normalized whitespace."""
        return re.sub(r"\s+", " ", "".join(self._chunks)).strip()


def _extract_visible_text(html: str) -> str:
    """Returns the visible text of an HTML document (no script/style)."""
    parser = _VisibleTextHTMLParser()
    parser.feed(html)
    parser.close()
    return parser.get_text()


def fetch_web_page(url: str, max_chars: int = 5000) -> str:
    """Fetches a webpage and extracts clean LLM-ready markdown or text."""
    if not url or not url.strip():
        return ""

    clean_url = url.strip()

    # 1. Try Jina Reader
    jina_url = f"https://r.jina.ai/{clean_url}"
    headers = {
        "Accept": "text/plain",
        "X-Return-Format": "text",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    }
    req = urllib.request.Request(jina_url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            text = resp.read().decode("utf-8", errors="replace").strip()
            if len(text) > 50:
                if len(text) > max_chars:
                    return text[:max_chars] + "\n\n... [truncated for context length]"
                return text
    except (OSError, RuntimeError, ValueError) as _exc:
        logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    # 2. Fallback to direct HTTP fetch with realistic browser headers
    headers_direct = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "DNT": "1",
    }
    req_direct = urllib.request.Request(clean_url, headers=headers_direct)
    try:
        with urllib.request.urlopen(req_direct, timeout=10) as resp:
            html = resp.read().decode("utf-8", errors="replace")
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError) as e:
        return f"Error fetching {clean_url}: {e}"

    # Extract visible text, skipping script and style content
    try:
        text = _extract_visible_text(html)
    except AssertionError as e:
        return f"Error parsing {clean_url}: {e}"

    if len(text) > max_chars:
        return text[:max_chars] + "\n\n... [truncated]"
    return text


def run_web_providers_list(as_json: bool = False) -> None:
    """Displays available web search providers and configuration status."""
    cfg = load_cli_config()
    active = (
        (
            cfg.get("web_provider")
            or os.environ.get("VERAXI_WEB_PROVIDER")
            or "duckduckgo"
        )
        .lower()
        .strip()
    )

    if as_json:
        providers_map: dict[str, dict[str, object]] = {}
        payload: dict[str, object] = {
            "active_provider": active,
            "providers": providers_map,
        }
        for name, meta in SUPPORTED_PROVIDERS.items():
            configured = True
            if meta.get("requires_key"):
                cfg_key = str(meta["config_key"])
                env_var = str(meta["env_var"])
                configured = bool(cfg.get(cfg_key) or os.environ.get(env_var))
            providers_map[name] = {
                "label": meta["label"],
                "description": meta["description"],
                "configured": configured,
                "active": name == active,
            }
        print(json.dumps(payload, indent=2))
        return

    cyan = "\033[36m"
    bold = "\033[1m"
    green = "\033[32m"
    yellow = "\033[33m"
    dim = "\033[2m"
    reset = "\033[0m"

    print(
        f"\n{bold}{cyan}╔════════════════════════════════════════════════════════════════════╗{reset}"
    )
    print(
        f"{bold}{cyan}║                 Veraxi Web Search Providers Catalog                ║{reset}"
    )
    print(
        f"{bold}{cyan}╚════════════════════════════════════════════════════════════════════╝{reset}"
    )
    print(f"  Active Search Provider: {bold}{green}{active}{reset}\n")

    for name, meta in SUPPORTED_PROVIDERS.items():
        is_active = name == active
        marker = f"{green}* {reset}" if is_active else "  "
        status = f"{green}[READY]{reset}"
        if meta.get("requires_key"):
            cfg_key = str(meta["config_key"])
            env_var = str(meta["env_var"])
            has_key = bool(cfg.get(cfg_key) or os.environ.get(env_var))
            status = (
                f"{green}[KEY SET]{reset}"
                if has_key
                else f"{yellow}[NO KEY CONFIGURED]{reset}"
            )
        elif name == "searxng":
            url = (
                cfg.get("searxng_url")
                or os.environ.get("SEARXNG_URL")
                or "http://localhost:8080"
            )
            status = f"{dim}({url}){reset}"

        print(f"{marker}{bold}{meta['label']:<15}{reset} {status}")
        print(f"    {dim}{meta['description']}{reset}")
        print()

    print(
        f"{dim}Tip: Switch provider with: vx web provider set <duckduckgo|searxng|serper|tavily>{reset}"
    )
    print(
        f"{dim}     Configure keys with:   vx config set <serper_api_key|tavily_api_key|searxng_url> <val>{reset}\n"
    )


def run_web_provider_set(provider_name: str | None = None) -> None:
    """Sets the active web search provider in persistent CLI config."""
    if not provider_name or provider_name.lower().strip() not in SUPPORTED_PROVIDERS:
        valid = ", ".join(SUPPORTED_PROVIDERS.keys())
        print(
            f"Error: Invalid provider '{provider_name}'. Supported providers: {valid}",
            file=sys.stderr,
        )
        sys.exit(1)

    clean_name = provider_name.lower().strip()
    if set_config_value("web_provider", clean_name):
        bold = "\033[1m"
        green = "\033[32m"
        reset = "\033[0m"
        print(
            f"{green}✓ Set default web search provider to:{reset} {bold}{clean_name}{reset}"
        )
    else:
        print("Failed to save web provider configuration.", file=sys.stderr)
        sys.exit(1)


def run_web(
    action: str,
    query_or_url: str | None = None,
    provider_name: str | None = None,
    provider: str | None = None,
    limit: int = 5,
    as_json: bool = False,
) -> None:
    """CLI handler for `vx web search`, `vx web fetch`, and `vx web provider`."""
    cyan = "\033[36m"
    bold = "\033[1m"
    green = "\033[32m"
    dim = "\033[2m"
    reset = "\033[0m"

    if action == "provider":
        if query_or_url == "set":
            run_web_provider_set(provider_name)
        else:
            run_web_providers_list(as_json=as_json)
        return

    if action == "search":
        if not query_or_url:
            print(
                "Error: Search query required. Usage: vx web search <query>",
                file=sys.stderr,
            )
            sys.exit(1)

        results = web_search(query_or_url, limit=limit, provider=provider)

        if as_json:
            print(json.dumps({"query": query_or_url, "results": results}, indent=2))
            return

        print(
            f"\n{bold}{cyan}Web Search Results for: {reset}{bold}{query_or_url}{reset}\n"
        )
        if not results:
            print(f"{dim}No results found.{reset}")
            return

        for i, item in enumerate(results, 1):
            url_str = f" ({item['url']})" if item.get("url") else ""
            print(f"{bold}{green}[{i}]{reset}{url_str}")
            print(f"    {item['snippet']}\n")

    elif action == "fetch":
        if not query_or_url:
            print("Error: URL required. Usage: vx web fetch <url>", file=sys.stderr)
            sys.exit(1)

        content = fetch_web_page(query_or_url)

        if as_json:
            print(json.dumps({"url": query_or_url, "content": content}, indent=2))
            return

        print(f"\n{bold}{cyan}Web Page Content: {reset}{bold}{query_or_url}{reset}\n")
        print(content)
        print()
    else:
        print(
            f"Unknown web action: {action}. Choose 'search', 'fetch', or 'provider'.",
            file=sys.stderr,
        )
        sys.exit(1)
