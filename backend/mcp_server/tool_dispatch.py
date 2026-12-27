"""Tool definitions and dispatch logic for the LangGraph agent."""

import asyncio
import logging
import os
import uuid
from typing import Any

from backend.mcp_server.dispatch.formatting import (  # noqa: F401
    RepoFileHit,
    _build_context_string,
    _execute_async_repo_tool,
    _extract_primary_query,
    _format_code_list_output,
    _format_code_read_output,
)
from backend.mcp_server.dispatch.office_artifact import _build_office_artifact
from backend.mcp_server.dispatch.tool_catalog import (  # noqa: F401
    PLAN_MUTATING_TOOL_NAMES,
    _MCP_TOOL_CACHE,
    _has_active_repo_context,
    _resolve_active_repo,
    _tool_name_of,
    get_tools,
)
from backend.mcp_server.tools.query_graph import query_graph
from backend.mcp_server.tools.search_vectors import search_vectors

logger = logging.getLogger(__name__)


def _execute_single_tool(
    tool_name: str, tool_input: dict, tenant_id: str, tool_settings: dict | None = None
) -> tuple[list[Any], list[Any]]:
    """Execute a built-in Python tool."""
    from backend.config import get_config

    config = get_config()
    settings = tool_settings or {}

    # 1. Native Android tools (executed locally on the phone, backend just acknowledges them)
    if tool_name in ["read_file", "write_file", "list_files", "run_shell", "open_app"]:

        class ClientToolHit:
            def __init__(self):
                self.id = "client_tool"
                self.payload = {"status": "Tool delegated to Android client"}
                self.sources = ["Android Client"]

        return [ClientToolHit()], []

    from backend.storage.scope import has_selected_doc_sources

    doc_tools_enabled = bool(settings.get("file_search_enabled", False)) or has_selected_doc_sources(settings)

    if tool_name == "search_vectors":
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
        return search_vectors(
            tool_input["query_text"],
            limit=limit,
            tenant_id=tenant_id,
            source_scope=settings.get("source_scope"),
        ), []

    elif tool_name == "query_graph":
        if not doc_tools_enabled:
            return [], []
        max_hops = int(tool_input.get("max_hops", config.default_max_hops))
        return [], query_graph(
            tool_input["entity_name"],
            max_hops=max_hops,
            tenant_id=tenant_id,
            source_scope=settings.get("source_scope"),
        )

    elif tool_name == "document_overview":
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

    elif tool_name in ("code_symbol", "code_impact", "code_overview"):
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

    elif tool_name == "vuln_report":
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

    elif tool_name == "corpus_briefing":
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

    elif tool_name == "dataset_discovery":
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

    elif tool_name == "web_search":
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
            from backend.mcp_server.tools.web_search import mcp_web_search

            results = mcp_web_search(tool_input["query"], tool_settings=tool_settings)

            class WebHit:
                def __init__(self, res):
                    self.id = str(uuid.uuid4())
                    self.payload = {
                        "text": res.get("content", ""),
                        "snippet": res.get("snippet", ""),
                        "title": res.get("title", ""),
                        "url": res.get("url", ""),
                    }
                    self.sources = [res.get("url", "web")]

            return [WebHit(r) for r in results], []

    elif tool_name == "ephemeral_web_rag":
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

    elif tool_name == "agentic_debate":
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

    elif tool_name == "run_python_code":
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
            except Exception:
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
            except Exception as e:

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

    elif tool_name == "create_office_artifact":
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

    elif tool_name == "get_current_time":
        import datetime

        class TimeHit:
            def __init__(self):
                self.id = "time"
                self.payload = {
                    "current_utc_time": datetime.datetime.now(datetime.UTC).isoformat()
                }
                self.sources = ["System Clock"]

        return [TimeHit()], []

    elif tool_name == "web_browser":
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

    elif tool_name == "fetch_url":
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
        except Exception as e:

            class UrlErrorHit:
                def __init__(self, err, url):
                    self.id = "url_err"
                    self.payload = {"error": str(err)}
                    self.sources = [url]

            return [UrlErrorHit(e, tool_input["url"])], []

    return [], []


SANDBOX_TOOL_NAMES = {
    "sandbox_exec", "sandbox_read_file", "sandbox_write_file", "sandbox_diff",
}

from backend.mcp_server.dispatch.lsp_tools import (
    LSP_TOOL_NAMES,
    execute_lsp_tool,
)
from backend.mcp_server.dispatch.mcp_external import (  # noqa: F401
    McpErrorHit,
    McpHit,
    ToolConfirmationHit,
    _execute_mcp_tool,
    _tool_call_confirmed,
    _tool_requires_confirmation,
)
from backend.mcp_server.dispatch.sandbox_tools import (  # noqa: F401
    PlanModeHit,
    SandboxApprovalHit,
    SandboxHit,
    _execute_sandbox_tool,
    _resolve_sandbox_manager,
    _sandbox_tool_definitions,
    set_sandbox_manager,
)



async def execute_tools_internal(
    tool_calls: list[dict], tenant_id: str, tool_settings: dict
) -> tuple[str, list[Any]]:
    """Internal orchestration to execute tools and merge results.

    Returns a tuple of (context_str, merged_results).
    """
    from backend.retrieval.merge_rank import merge_rank

    vector_hits = []
    graph_hits = []
    telemetry_hits = []

    async def _dispatch_single_tool(tc: dict) -> tuple[list[Any], list[Any], list[Any]]:
        t_name = tc.get("name", "")
        t_input = tc.get("args", {})
        logger.info(f"LangGraph Agent called tool: {t_name} with args: {t_input}")

        if _tool_requires_confirmation(t_name) and not _tool_call_confirmed(
            tc, tool_settings
        ):
            return [], [], [ToolConfirmationHit(t_name, t_input)]
        if t_name in SANDBOX_TOOL_NAMES:
            s_hits = await _execute_sandbox_tool(tc, tenant_id, tool_settings)
            return [], [], s_hits
        if t_name in LSP_TOOL_NAMES:
            import json as _json

            lsp_res = await execute_lsp_tool(t_name, t_input, tenant_id)
            return [], [], [McpHit(_json.dumps(lsp_res), "", "LSP")]
        if t_name.startswith("mcp__"):
            m_hits, _ = await _execute_mcp_tool(
                t_name, t_input, tool_settings, tenant_id
            )
            return [], [], m_hits
        if t_name in ("code_read_file", "code_list_files"):
            repo_hit = await _execute_async_repo_tool(
                t_name, t_input, tenant_id, tool_settings
            )
            return [], [], [repo_hit]
        if t_name.startswith("github_"):
            from backend.mcp_server.tools.github_tools import execute_github_tool

            effective_input = dict(t_input or {})
            if not effective_input.get("repo"):
                active_repo = _resolve_active_repo(effective_input, tool_settings)
                if active_repo and "/" in active_repo:
                    effective_input["repo"] = active_repo
            result_text = await execute_github_tool(t_name, effective_input, tenant_id)
            return [], [], [McpHit(result_text, "", "GitHub")]
        if t_name.startswith("api__"):
            from backend.services.openapi_importer import (
                execute_openapi_tool,
                openapi_requires_confirmation,
            )

            if await openapi_requires_confirmation(
                tenant_id, t_name
            ) and not _tool_call_confirmed(tc, tool_settings):
                return [], [], [ToolConfirmationHit(t_name, t_input)]
            result_text = await execute_openapi_tool(t_name, t_input, tenant_id)
            return [], [], [McpHit(result_text, "", "OpenAPI")]
        else:
            loop = asyncio.get_running_loop()
            v, g = await loop.run_in_executor(
                None,
                _execute_single_tool,
                t_name,
                t_input,
                tenant_id,
                tool_settings,
            )
            return v, g, []

    tool_results = await asyncio.gather(
        *[_dispatch_single_tool(tc) for tc in tool_calls]
    )
    for v, g, t in tool_results:
        vector_hits.extend(v)
        graph_hits.extend(g)
        telemetry_hits.extend(t)

    from backend.storage.scope import has_selected_doc_sources

    primary_query = _extract_primary_query(tool_calls)
    called_names = {tc.get("name", "") for tc in tool_calls}
    doc_tools_enabled = bool(
        (tool_settings or {}).get("file_search_enabled", False)
    ) or has_selected_doc_sources(tool_settings)
    if (
        vector_hits
        and not graph_hits
        and doc_tools_enabled
        and "document_overview" not in called_names
    ):
        from backend.config import get_config
        from backend.mcp_server.tools.query_graph import (
            query_graph,
            seed_graph_hits_from_vectors,
        )

        config = get_config()
        loop = asyncio.get_running_loop()
        seeded_graph = await loop.run_in_executor(
            None,
            seed_graph_hits_from_vectors,
            vector_hits,
            primary_query or "",
            config.default_max_hops,
            tenant_id,
            3,
            query_graph,
            (tool_settings or {}).get("source_scope"),
        )
        graph_hits.extend(seeded_graph)

    if "document_overview" in called_names and vector_hits and not graph_hits and not telemetry_hits:
        from backend.retrieval.merge_rank import MergedResult

        merged_docs = [
            MergedResult(
                id=h.id,
                payload=h.payload,
                fused_score=1.0,
                sources=["vector"],
            )
            for h in vector_hits
        ]
    else:
        merged_docs = merge_rank(vector_hits, graph_hits, query_text=primary_query)
    merged = telemetry_hits + merged_docs

    context_sections = []

    if telemetry_hits:
        telemetry_blocks = []
        for hit in telemetry_hits:
            sources = " and ".join(getattr(hit, "sources", ["External Tool"]))
            content = (
                hit.payload.get("content", str(hit.payload))
                if isinstance(hit.payload, dict)
                else str(hit.payload)
            )
            telemetry_blocks.append(f"[{sources}]:\n{content}")
        context_sections.append(
            "[EXTERNAL TELEMETRY & ACTIONS]:\n" + "\n\n".join(telemetry_blocks)
        )

    if merged_docs:
        narrative_str = _build_context_string(merged_docs)
        if narrative_str and narrative_str != "No results found.":
            context_sections.append(
                "[GROUNDED KNOWLEDGE GRAPH & VECTOR CONTEXT]:\n" + narrative_str
            )

    context_str = (
        "\n\n".join(context_sections) if context_sections else "No results found."
    )
    return context_str, merged
