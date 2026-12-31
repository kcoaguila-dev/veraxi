"""Tool definitions and dispatch logic for the LangGraph agent."""

import asyncio
import logging
from typing import Any

from backend.mcp_server.dispatch.formatting import (  # noqa: F401
    RepoFileHit,
    _build_context_string,
    _execute_async_repo_tool,
    _extract_primary_query,
    _format_code_list_output,
    _format_code_read_output,
)
from backend.mcp_server.dispatch.office_artifact import (  # noqa: F401
    _build_office_artifact,
)
from backend.mcp_server.dispatch.tool_catalog import (  # noqa: F401
    _MCP_TOOL_CACHE,
    PLAN_MUTATING_TOOL_NAMES,
    _has_active_repo_context,
    _resolve_active_repo,
    _tool_name_of,
    get_tools,
)
from backend.mcp_server.tools.query_graph import query_graph  # noqa: F401
from backend.mcp_server.tools.search_vectors import search_vectors  # noqa: F401

logger = logging.getLogger(__name__)


def _execute_single_tool(
    tool_name: str, tool_input: dict, tenant_id: str, tool_settings: dict | None = None
) -> tuple[list[Any], list[Any]]:
    """Execute a built-in Python tool via the declarative handler table."""
    from backend.config import get_config
    from backend.mcp_server.dispatch.builtin_handlers import (
        BUILTIN_TOOL_HANDLERS,
        ToolDispatchContext,
    )
    from backend.storage.scope import has_selected_doc_sources

    settings = tool_settings or {}
    if tool_name in {"read_file", "write_file", "list_files", "run_shell", "open_app"}:

        class ClientToolHit:
            def __init__(self):
                self.id = "client_tool"
                self.payload = {"status": "Tool delegated to Android client"}
                self.sources = ["Android Client"]

        return [ClientToolHit()], []

    handler = BUILTIN_TOOL_HANDLERS.get(tool_name)
    if handler is None:
        return [], []

    ctx = ToolDispatchContext(
        tool_name=tool_name,
        tool_input=tool_input,
        tenant_id=tenant_id,
        tool_settings=tool_settings,
        settings=settings,
        config=get_config(),
        doc_tools_enabled=bool(settings.get("file_search_enabled", False))
        or has_selected_doc_sources(settings),
    )
    return handler(ctx)



SANDBOX_TOOL_NAMES = {
    "sandbox_exec", "sandbox_read_file", "sandbox_write_file", "sandbox_diff",
}

from backend.mcp_server.dispatch.lsp_tools import (  # noqa: E402
    LSP_TOOL_NAMES,
    execute_lsp_tool,
)
from backend.mcp_server.dispatch.mcp_external import (  # noqa: E402, F401
    McpErrorHit,
    McpHit,
    ToolConfirmationHit,
    _execute_mcp_tool,
    _tool_call_confirmed,
    _tool_requires_confirmation,
)
from backend.mcp_server.dispatch.sandbox_tools import (  # noqa: E402, F401
    PlanModeHit,
    SandboxApprovalHit,
    SandboxHit,
    _execute_sandbox_tool,
    _resolve_sandbox_manager,
    _sandbox_tool_definitions,
    set_sandbox_manager,
)


async def _dispatch_single_tool(
    tc: dict, tenant_id: str, tool_settings: dict
) -> tuple[list[Any], list[Any], list[Any]]:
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
        m_hits, _ = await _execute_mcp_tool(t_name, t_input, tool_settings, tenant_id)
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


async def execute_tools_internal(
    tool_calls: list[dict], tenant_id: str, tool_settings: dict
) -> tuple[str, list[Any]]:
    """Internal orchestration to execute tools and merge results.

    Returns a tuple of (context_str, merged_results).
    """
    from backend.config import get_config
    from backend.retrieval.merge_rank import MergedResult, merge_rank
    from backend.security.tool_egress_policy import TurnEgressTracker

    vector_hits = []
    graph_hits = []
    telemetry_hits = []

    tracker = TurnEgressTracker(hosted_mode=bool(get_config().auth_enabled))
    egress_approved = bool((tool_settings or {}).get("egress_approved", False))
    allowed_calls: list[dict] = []
    for tc in tool_calls:
        name = str(tc.get("name") or "")
        if not egress_approved and tracker.requires_approval(name):
            telemetry_hits.append(
                MergedResult(
                    id=f"egress_policy:{name}",
                    fused_score=1.0,
                    sources=["policy"],
                    payload={
                        "text": (
                            f"Tool '{name}' blocked by ADR-0013 egress policy: "
                            "explicit user approval required after combining "
                            "private and untrusted reads in hosted mode."
                        ),
                        "source": "tool_egress_policy",
                        "approval_required": True,
                        "tool_name": name,
                    },
                )
            )
            continue
        tracker.record(name)
        allowed_calls.append(tc)

    tool_results = await asyncio.gather(
        *[_dispatch_single_tool(tc, tenant_id, tool_settings) for tc in allowed_calls]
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
