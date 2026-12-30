"""Built-in Python tool handlers dispatched from ``tool_dispatch._execute_single_tool``."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.mcp_server.dispatch.office_artifact import _build_office_artifact
from backend.mcp_server.dispatch.tool_catalog import (
    _has_active_repo_context,
    _resolve_active_repo,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolDispatchContext:
    """Normalized execution context passed to each built-in tool handler."""

    tool_name: str
    tool_input: dict[str, Any]
    tenant_id: str
    tool_settings: dict[str, Any] | None
    settings: dict[str, Any]
    config: Any
    doc_tools_enabled: bool


ToolHandler = Callable[[ToolDispatchContext], tuple[list[Any], list[Any]]]


def _handle_search_vectors(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    import backend.mcp_server.tool_dispatch as td

    tool_input, tenant_id, settings, config, doc_tools_enabled = (
        ctx.tool_input, ctx.tenant_id, ctx.settings, ctx.config, ctx.doc_tools_enabled
    )
    if not doc_tools_enabled:

        class ErrorHit:
            def __init__(self):
                self.id = "tool_err"
                self.payload = {
                    "error": "Tool search_vectors is currently disabled by the user."
                }
                self.sources = ["System Error"]

        return [ErrorHit()], []
    limit = int(tool_input.get("limit", config.default_search_limit))
    return td.search_vectors(
        tool_input["query_text"],
        limit=limit,
        tenant_id=tenant_id,
        source_scope=settings.get("source_scope"),
    ), []



def _handle_query_graph(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    import backend.mcp_server.tool_dispatch as td

    tool_input, tenant_id, settings, config, doc_tools_enabled = (
        ctx.tool_input, ctx.tenant_id, ctx.settings, ctx.config, ctx.doc_tools_enabled
    )
    if not doc_tools_enabled:
        return [], []
    max_hops = int(tool_input.get("max_hops", config.default_max_hops))
    return [], td.query_graph(
        tool_input["entity_name"],
        max_hops=max_hops,
        tenant_id=tenant_id,
        source_scope=settings.get("source_scope"),
    )



def _handle_document_overview(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    tool_input, tenant_id, settings, doc_tools_enabled = (
        ctx.tool_input, ctx.tenant_id, ctx.settings, ctx.doc_tools_enabled
    )
    if not doc_tools_enabled:
        return [], []

    from backend.mcp_server.tools.document_overview import (
        document_overview as _document_overview,
    )
    from backend.retrieval.document_overview import format_overview_markdown

    source_names = tool_input.get("source_names")
    focus = tool_input.get("focus")
    overview_dict, hits = _document_overview(
        source_names=source_names if isinstance(source_names, list) else None,
        focus=str(focus) if isinstance(focus, str) and focus.strip() else None,
        tenant_id=tenant_id,
        source_scope=settings.get("source_scope"),
    )
    markdown_digest = format_overview_markdown(overview_dict)
    if hits and isinstance(hits[0].payload, dict):
        hits[0].payload["overview_markdown"] = markdown_digest
    return hits, []



def _handle_code_graph_query(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    tool_name, tool_input, tenant_id, settings = (
        ctx.tool_name, ctx.tool_input, ctx.tenant_id, ctx.settings
    )
    if not settings.get("file_search_enabled", False) and not _has_active_repo_context(settings):
        return [], []

    class CodeHit:
        def __init__(self, res: dict) -> None:
            self.id = "code_graph"
            self.payload = res
            self.sources = ["Repo X-Ray"]

    from backend.mcp_server.tools.code_tools import (
        code_impact,
        code_overview,
        code_symbol,
    )

    active_repo = _resolve_active_repo(tool_input, settings)
    repo_kwargs = {"repo": active_repo} if active_repo else {}
    if tool_name == "code_symbol":
        result = code_symbol(
            tool_input["name"], tenant_id=tenant_id, **repo_kwargs
        )
    elif tool_name == "code_impact":
        result = code_impact(
            tool_input["symbol"],
            tenant_id=tenant_id,
            max_depth=int(tool_input.get("max_depth", 3)),
            **repo_kwargs,
        )
    else:
        result = code_overview(
            tenant_id=tenant_id,
            path_prefix=tool_input.get("path_prefix"),
            **repo_kwargs,
        )
    return [CodeHit(result)], []



def _handle_vuln_report(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    tool_input, tenant_id, settings = (
        ctx.tool_input, ctx.tenant_id, ctx.settings
    )
    if not settings.get("file_search_enabled", False) and not _has_active_repo_context(settings):
        return [], []

    class VulnHit:
        def __init__(self, res: dict) -> None:
            self.id = "vuln_intel"
            self.payload = res
            self.sources = ["Vuln Intel"]

    from backend.mcp_server.tools.vuln_tools import (
        vuln_report as _vuln_report,
    )

    kwargs: dict[str, Any] = {
        "tenant_id": tenant_id,
        "dependencies": tool_input.get("dependencies"),
        "repo_path": tool_input.get("repo_path"),
    }
    if tool_input.get("include_reachability"):
        kwargs["include_reachability"] = True
    result = _vuln_report(**kwargs)
    return [VulnHit(result)], []



def _handle_corpus_briefing(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    tool_input, tenant_id, doc_tools_enabled = (
        ctx.tool_input, ctx.tenant_id, ctx.doc_tools_enabled
    )
    if not doc_tools_enabled:
        return [], []

    class CorpusHit:
        def __init__(self, res: dict) -> None:
            self.id = "corpus_briefing"
            self.payload = res
            self.sources = ["Corpus Briefing"]

    from backend.mcp_server.tools.corpus_tools import (
        corpus_briefing as _corpus_briefing,
    )

    result = _corpus_briefing(
        tenant_id=tenant_id,
        include_markdown=bool(tool_input.get("include_markdown", False)),
    )
    return [CorpusHit(result)], []



def _handle_dataset_discovery(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    tool_input, tenant_id, doc_tools_enabled = (
        ctx.tool_input, ctx.tenant_id, ctx.doc_tools_enabled
    )
    if not doc_tools_enabled:
        return [], []

    class DbtHit:
        def __init__(self, res: dict) -> None:
            self.id = "dataset_discovery"
            self.payload = res
            self.sources = ["Data Lineage"]

    from backend.mcp_server.tools.dbt_tools import (
        dataset_discovery as _dataset_discovery,
    )

    result = _dataset_discovery(
        tool_input["query"], tenant_id=tenant_id
    )
    return [DbtHit(result)], []



def _handle_web_search(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    tool_input, tenant_id, tool_settings, settings = (
        ctx.tool_input, ctx.tenant_id, ctx.tool_settings, ctx.settings
    )
    web_search = settings.get("web_search", {})
    if not web_search.get("enabled", False):

        class WebSearchErrorHit:
            def __init__(self):
                self.id = "tool_err"
                self.payload = {
                    "error": "Tool web_search is currently disabled by the user."
                }
                self.sources = ["System Error"]

        return [WebSearchErrorHit()], []

    if web_search.get("high_accuracy", False):
        from backend.mcp_server.tools.ephemeral_web_rag import (
            mcp_ephemeral_web_rag,
        )

        dr_results = mcp_ephemeral_web_rag(
            tool_input["query"], tenant_id=tenant_id, tool_settings=tool_settings
        )

        class DeepHit:
            def __init__(self, res):
                self.id = res.get("id", str(uuid.uuid4()))
                self.payload = {
                    "text": res.get("text", ""),
                    "title": "Verified Entity Context",
                    "url": res.get("sources", [""])[0]
                    if res.get("sources")
                    else "",
                }
                self.sources = res.get("sources", [""])

        hits = dr_results.get("results", [])
        return [DeepHit(r) for r in hits], []
    else:
        from backend.mcp_server.tools.web_search import mcp_web_search_outcome

        outcome = mcp_web_search_outcome(
            tool_input["query"], tool_settings=tool_settings
        )

        class WebHit:
            def __init__(self, res):
                self.id = str(uuid.uuid4())
                self.payload = {
                    "text": res.get("content", ""),
                    "snippet": res.get("snippet", ""),
                    "title": res.get("title", ""),
                    "url": res.get("url", ""),
                }
                if res.get("retrieval_status"):
                    self.payload["retrieval_status"] = res["retrieval_status"]
                    self.payload["error_code"] = res.get("error_code")
                    self.payload["provider"] = res.get("provider")
                self.sources = [res.get("url", "web")]

        if outcome.results:
            return [WebHit(r) for r in outcome.results], []
        if outcome.status in ("missing_key", "degraded", "failed"):
            detail = (
                f"Web search unavailable (missing_key): provider '{outcome.provider}' "
                "requires an API key in Settings."
                if outcome.status == "missing_key"
                else f"Web search {outcome.status} ({outcome.error_code}) for provider '{outcome.provider}'."
            )
            return [
                WebHit(
                    {
                        "content": detail,
                        "snippet": detail,
                        "title": f"Web search {outcome.status}",
                        "url": "",
                        "retrieval_status": outcome.status,
                        "error_code": outcome.error_code,
                        "provider": outcome.provider,
                    }
                )
            ], []
        return [], []



def _handle_ephemeral_web_rag(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    tool_name, tool_input, tenant_id, tool_settings, settings = (
        ctx.tool_name, ctx.tool_input, ctx.tenant_id, ctx.tool_settings, ctx.settings
    )
    web_search = settings.get("web_search", {})
    if not web_search.get("enabled", False):

        class DRErrorHit:
            def __init__(self):
                self.id = "tool_err"
                self.payload = {
                    "error": f"Tool {tool_name} is currently disabled by the user."
                }
                self.sources = ["System Error"]

        return [DRErrorHit()], []

    from backend.mcp_server.tools.ephemeral_web_rag import mcp_ephemeral_web_rag

    dr_results = mcp_ephemeral_web_rag(
        tool_input["query"], tenant_id=tenant_id, tool_settings=tool_settings
    )

    class DeepResHit:
        def __init__(self, res):
            self.id = res.get("id", str(uuid.uuid4()))
            self.payload = {
                "text": res.get("text", ""),
                "title": "Verified Entity Context",
                "url": res.get("sources", [""])[0] if res.get("sources") else "",
            }
            self.sources = res.get("sources", [""])

    hits = dr_results.get("results", [])
    return [DeepResHit(r) for r in hits], []



def _handle_agentic_debate(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    tool_input, tenant_id, tool_settings, settings = (
        ctx.tool_input, ctx.tenant_id, ctx.tool_settings, ctx.settings
    )
    web_search = settings.get("web_search", {})
    if not web_search.get("enabled", False):

        class DebateErrorHit:
            def __init__(self):
                self.id = "tool_err"
                self.payload = {
                    "error": "Tool agentic_debate is currently disabled by the user."
                }
                self.sources = ["System Error"]

        return [DebateErrorHit()], []

    from backend.mcp_server.orchestrator_multi_agent import mcp_agentic_debate

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            debate_results = pool.submit(
                asyncio.run,
                mcp_agentic_debate(
                    tool_input["query"],
                    tenant_id=tenant_id,
                    tool_settings=tool_settings,
                ),
            ).result()
    else:
        debate_results = asyncio.run(
            mcp_agentic_debate(
                tool_input["query"],
                tenant_id=tenant_id,
                tool_settings=tool_settings,
            )
        )

    class DebateHit:
        def __init__(self, res):
            self.id = res.get("id", str(uuid.uuid4()))
            self.payload = {
                "text": res.get("text", ""),
                "title": "Agentic Debate Verified Answer",
                "url": "",
            }
            self.sources = res.get("sources", [""])

    hits = debate_results.get("results", [])
    return [DebateHit(r) for r in hits], []



def _handle_run_python_code(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    tool_input, config = ctx.tool_input, ctx.config
    from backend.mcp_server.tools.run_code import execute_python_code

    code_to_run = tool_input.get("code", "")
    data = None
    source_label = "Python Sandbox"

    if getattr(config, "code_interpreter_url", None):
        try:
            import requests  # type: ignore[import-untyped]

            ci_headers: dict[str, str] = {}
            ci_secret = (
                getattr(config, "code_interpreter_secret", "")
                or os.environ.get("CODE_INTERPRETER_SECRET", "")
            )
            if ci_secret:
                ci_headers["Authorization"] = f"Bearer {ci_secret}"
            resp = requests.post(
                config.code_interpreter_url,
                json={"code": code_to_run},
                headers=ci_headers,
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
            source_label = "Python Sandbox (Remote)"
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError):
            # Fallback to zero-trust local execution
            data = None

    if data is None:
        if getattr(config, "is_enterprise", False):
            class CodeUnavailableHit:
                def __init__(self) -> None:
                    self.id = "code_err"
                    self.payload = {
                        "error": "Isolated code interpreter is unavailable in enterprise mode."
                    }
                    self.sources = ["Python Sandbox Error"]

            return [CodeUnavailableHit()], []
        try:
            data = execute_python_code(code_to_run)
            source_label = "Python Sandbox (Zero-Trust)"
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:

            class CodeErrorHit:
                def __init__(self, err: Exception) -> None:
                    self.id = "code_err"
                    self.payload = {"error": str(err)}
                    self.sources = ["Python Sandbox Error"]

            return [CodeErrorHit(e)], []

    class CodeExecHit:
        def __init__(self, res: dict[str, Any], src: str) -> None:
            self.id = "code_exec"
            self.payload = {
                "stdout": res.get("stdout", ""),
                "stderr": res.get("stderr", ""),
                "exit_code": res.get("exit_code"),
            }
            self.sources = [src]

    return [CodeExecHit(data, source_label)], []



def _handle_create_office_artifact(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    tool_input = ctx.tool_input
    result = _build_office_artifact(tool_input)

    if "error" in result:

        class OfficeErrorHit:
            def __init__(self, msg: str) -> None:
                self.id = "office_err"
                self.payload = {"error": msg}
                self.sources = ["Office Artifact Error"]

        return [OfficeErrorHit(result["error"])], []

    block = result["block"]

    class OfficeHit:
        def __init__(self, res: dict[str, Any]) -> None:
            self.id = "office_artifact"
            self.payload = {
                "kind": "office_artifact",
                "format": res["format"],
                "title": res["title"],
                "artifact_block": block,
                "text": (
                    f"Created and validated a {res['format']} document "
                    f"titled '{res['title']}' ({res['size_bytes']} bytes "
                    "when exported). Include the following block in your "
                    "reply EXACTLY as-is — do not edit, reformat, or add "
                    "anything inside it — with only a brief sentence "
                    f"around it:\n\n{block}"
                ),
            }
            self.sources = ["Office Artifact"]

    return [OfficeHit(result)], []



def _handle_get_current_time(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    import datetime

    class TimeHit:
        def __init__(self):
            self.id = "time"
            self.payload = {
                "current_utc_time": datetime.datetime.now(datetime.UTC).isoformat()
            }
            self.sources = ["System Clock"]

    return [TimeHit()], []



def _handle_web_browser(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    tool_input = ctx.tool_input
    from backend.config import get_config
    from backend.mcp_server.orchestrator import (
        _request_api_key,
        _request_base_url,
        _request_model,
    )
    from backend.mcp_server.tools.web_browser import (
        build_browser_llm,
        mcp_web_browser,
    )

    config = get_config()
    effective_model = _request_model.get() or config.llm_model_name
    effective_api_key = _request_api_key.get() or config.llm_api_key
    effective_base_url = _request_base_url.get() or None
    # browser-use 1.0 rejects LangChain chat models, so the browser tool
    # gets a native browser_use.llm model built from the same settings
    # _create_chat_llm would route through LiteLLM.
    llm = build_browser_llm(effective_model, effective_api_key, effective_base_url)

    # We need to run the async web browser tool here but this method is called within a threadpool by loop.run_in_executor
    # So we can safely use asyncio.run
    result = asyncio.run(mcp_web_browser(tool_input["task"], llm))

    class BrowserHit:
        def __init__(self, res):
            self.id = "browser_action"
            self.payload = res
            self.sources = ["Browser"]

    return [BrowserHit(result)], []



def _handle_fetch_url(ctx: ToolDispatchContext) -> tuple[list[Any], list[Any]]:
    tool_input = ctx.tool_input
    import requests  # type: ignore[import-untyped]

    try:
        resp = requests.get(tool_input["url"], timeout=10)
        resp.raise_for_status()

        class UrlHit:
            def __init__(self, text, url):
                self.id = "url"
                self.payload = {"content": text[:2000]}  # Truncate to save tokens
                self.sources = [url]

        return [UrlHit(resp.text, tool_input["url"])], []
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:

        class UrlErrorHit:
            def __init__(self, err, url):
                self.id = "url_err"
                self.payload = {"error": str(err)}
                self.sources = [url]

        return [UrlErrorHit(e, tool_input["url"])], []



BUILTIN_TOOL_HANDLERS: dict[str, ToolHandler] = {
    "search_vectors": _handle_search_vectors,
    "query_graph": _handle_query_graph,
    "document_overview": _handle_document_overview,
    "code_symbol": _handle_code_graph_query,
    "code_impact": _handle_code_graph_query,
    "code_overview": _handle_code_graph_query,
    "vuln_report": _handle_vuln_report,
    "corpus_briefing": _handle_corpus_briefing,
    "dataset_discovery": _handle_dataset_discovery,
    "web_search": _handle_web_search,
    "ephemeral_web_rag": _handle_ephemeral_web_rag,
    "agentic_debate": _handle_agentic_debate,
    "run_python_code": _handle_run_python_code,
    "create_office_artifact": _handle_create_office_artifact,
    "get_current_time": _handle_get_current_time,
    "web_browser": _handle_web_browser,
    "fetch_url": _handle_fetch_url,
}
