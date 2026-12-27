"""Tool schema registration and active-repository scoping for LangGraph agents."""

from __future__ import annotations

import logging
from typing import Any

from backend.config import get_config
from backend.mcp_server.dispatch.lsp_tools import _lsp_tool_definitions
from backend.mcp_server.dispatch.sandbox_tools import _sandbox_tool_definitions

logger = logging.getLogger(__name__)

_MCP_TOOL_CACHE: dict[str, Any] = {}  # Cache tool schemas to avoid frequent handshakes
PLAN_MUTATING_TOOL_NAMES = {"sandbox_exec", "sandbox_write_file"}


def _has_active_repo_context(tool_settings: dict | None) -> bool:
    """True when Code Mode or an active repository scope is set."""
    if not isinstance(tool_settings, dict):
        return False
    if str(tool_settings.get("workspace_mode") or "").lower() == "code":
        return True
    from backend.services.repo_context import resolve_active_repo_key

    return resolve_active_repo_key(tool_settings) is not None


def _resolve_active_repo(
    tool_input: dict | None, tool_settings: dict | None
) -> str | None:
    """Return explicit ``repo`` arg or fall back to the active workspace repo."""
    if isinstance(tool_input, dict):
        explicit = tool_input.get("repo")
        if isinstance(explicit, str) and explicit.strip():
            return explicit.strip()
    from backend.services.repo_context import resolve_active_repo_key

    return resolve_active_repo_key(tool_settings)


def _tool_name_of(tool: Any) -> str | None:
    if isinstance(tool, dict):
        fn = tool.get("function")
        if isinstance(fn, dict) and isinstance(fn.get("name"), str):
            return fn["name"]
        if isinstance(tool.get("name"), str):
            return tool["name"]
    return getattr(tool, "name", None)


async def get_tools(
    tool_settings: dict | None = None,
    tenant_id: str | None = None,
    execution_mode: str | None = None,
) -> list:
    """Return a list of tool definitions to bind to the LLM.

    In plan mode (``execution_mode="plan"``, or
    ``tool_settings["execution_mode"]``) the mutating sandbox tools
    (``sandbox_exec``, ``sandbox_write_file``) are removed from the
    offered schemas entirely; dispatch-time enforcement in
    ``_execute_sandbox_tool`` still blocks them if called directly.
    """
    effective_execution_mode = (
        execution_mode or (tool_settings or {}).get("execution_mode") or "act"
    )
    config = get_config()

    # Default to disabled if settings are missing
    file_search_enabled = False
    web_search_enabled = False
    run_code_enabled = False

    if tool_settings:
        file_search_enabled = tool_settings.get("file_search_enabled", False)
        if "web_search" in tool_settings and "enabled" in tool_settings["web_search"]:
            web_search_enabled = tool_settings["web_search"]["enabled"]

        run_code_enabled = tool_settings.get("run_code_enabled", False)

    from backend.storage.scope import has_selected_doc_sources

    doc_tools_enabled = bool(file_search_enabled) or has_selected_doc_sources(tool_settings)

    all_tools = []

    if web_search_enabled:
        all_tools.extend(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "web_browser",
                        "description": "Navigate the web to answer the user's question or perform an action.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "task": {
                                    "type": "string",
                                    "description": "The goal or task for the browser to achieve.",
                                }
                            },
                            "required": ["task"],
                        },
                    },
                },
            ]
        )

    # Inject native Android tools passed from the frontend
    if tool_settings and "agent_tools" in tool_settings:
        all_tools.extend(tool_settings["agent_tools"])

    if doc_tools_enabled:
        all_tools.extend(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "search_vectors",
                        "description": (
                            "Search for semantically similar text chunks in the vector database. "
                            "Cite retrieved evidence inline as markdown links with document title and page number."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "query_text": {
                                    "type": "string",
                                    "description": "The text to search for.",
                                },
                                "limit": {
                                    "type": "integer",
                                    "description": f"Maximum number of results to return (default {config.default_search_limit}).",
                                },
                            },
                            "required": ["query_text"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "query_graph",
                        "description": (
                            "Query the knowledge graph starting from a specific entity. "
                            "Cite referenced entities using inline markdown links when sources are available."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "entity_name": {
                                    "type": "string",
                                    "description": "The name of the entity to start the traversal from.",
                                },
                                "max_hops": {
                                    "type": "integer",
                                    "description": f"Maximum number of relationship hops (default {config.default_max_hops}).",
                                },
                            },
                            "required": ["entity_name"],
                        },
                    },
                },
            ]
        )
        # Repo X-Ray code-graph tools read the same tenant graph as
        # query_graph, so they share its file_search gate.
        from backend.mcp_server.tools.corpus_tools import (
            tool_schemas as _corpus_tool_schemas,
        )
        from backend.mcp_server.tools.dbt_tools import (
            tool_schemas as _dbt_tool_schemas,
        )
        from backend.mcp_server.tools.document_overview import (
            tool_schemas as _document_overview_schemas,
        )

        all_tools.extend(_document_overview_schemas())
        all_tools.extend(_corpus_tool_schemas())
        all_tools.extend(_dbt_tool_schemas())

    if file_search_enabled or _has_active_repo_context(tool_settings):
        from backend.mcp_server.tools.code_tools import (
            repo_file_tool_schemas as _repo_file_tool_schemas,
        )
        from backend.mcp_server.tools.code_tools import (
            tool_schemas as _code_tool_schemas,
        )
        from backend.mcp_server.tools.vuln_tools import (
            tool_schemas as _vuln_tool_schemas,
        )

        all_tools.extend(_code_tool_schemas())
        all_tools.extend(_repo_file_tool_schemas())
        all_tools.extend(_vuln_tool_schemas())

    if web_search_enabled:
        all_tools.append(
            {
                "type": "function",
                "function": {
                    "name": "web_search",
                    "description": "Search the internet for real-time information, news, and external knowledge. Use this for general queries.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "The search query.",
                            }
                        },
                        "required": ["query"],
                    },
                },
            }
        )
        all_tools.append(
            {
                "type": "function",
                "function": {
                    "name": "ephemeral_web_rag",
                    "description": "Crawl live web URLs, dynamically ingest them into an ephemeral sandboxed knowledge graph and vector space, and return fused RRF facts.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "The specific topic or claim to research on the web.",
                            }
                        },
                        "required": ["query"],
                    },
                },
            }
        )
        all_tools.append(
            {
                "type": "function",
                "function": {
                    "name": "agentic_debate",
                    "description": "Run a multi-agent debate (STORM-like) to research, draft, and aggressively fact-check a claim using multiple AI personas. Use this for the highest possible precision fact checking.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "The specific claim to fact check.",
                            }
                        },
                        "required": ["query"],
                    },
                },
            }
        )

    # create_office_artifact is always available in Chat Mode, and opt-in
    # (via artifacts_enabled) in Code Mode to avoid ~450 tokens of
    # office-export schema bloat on every repository turn.
    if not _has_active_repo_context(tool_settings) or (tool_settings or {}).get("artifacts_enabled"):
        all_tools.append(
            {
                "type": "function",
                "function": {
                    "name": "create_office_artifact",
                    "description": (
                        "Create a downloadable Office/PDF document (report, "
                        "spreadsheet, or slide deck) from a structured spec or "
                        "Markdown/CSV content. The document is validated "
                        "server-side; the tool returns a fenced ```json block "
                        "that you must include verbatim in your reply — it "
                        "becomes the downloadable file card. Use this whenever "
                        "the user asks for a document, spreadsheet, budget, "
                        "slide deck, or PDF file. For spreadsheets, cell strings "
                        "starting with '=' are stored as live Excel formulas "
                        "(e.g. '=SUM(B2:B5)'). Provide spec OR content, not both."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "format": {
                                "type": "string",
                                "enum": ["pdf", "docx", "xlsx", "pptx"],
                                "description": "The file format to produce.",
                            },
                            "title": {
                                "type": "string",
                                "description": "The document title.",
                            },
                            "spec": {
                                "type": "object",
                                "description": (
                                    "Structured spec. pptx: {\"slides\": [{\"title\": str, "
                                    "\"subtitle\": str (optional), \"bullets\": [str] (optional), "
                                    "\"table\": {\"headers\": [str], \"rows\": [[...]]} (optional), "
                                    "\"notes\": str (optional), \"theme\": \"dark\"|\"light\" (optional), "
                                    "\"accent_color\": \"#RRGGBB\" (optional)}]}. "
                                    "xlsx: {\"sheets\": [{\"name\": str, \"headers\": [str], "
                                    "\"rows\": [[...]]}]}. docx: {\"sections\": [{\"heading\": str, "
                                    "\"level\": 1-3, \"paragraphs\": [str], \"bullets\": [str], "
                                    "\"table\": {\"headers\": [...], \"rows\": [[...]]}}]}. "
                                    "pdf accepts any of these shapes."
                                ),
                            },
                            "content": {
                                "type": "string",
                                "description": (
                                    "Document body instead of a spec: Markdown "
                                    "(headings, lists, tables; for pptx, separate "
                                    "slides with '---' lines) or CSV when "
                                    "content_type is 'csv'. Best for prose documents."
                                ),
                            },
                            "content_type": {
                                "type": "string",
                                "enum": ["markdown", "csv"],
                                "description": "How to parse content (default markdown).",
                            },
                        },
                        "required": ["format", "title"],
                    },
                },
            }
        )

    if run_code_enabled:
        all_tools.append(
            {
                "type": "function",
                "function": {
                    "name": "run_python_code",
                    "description": "Execute Python code in a secure sandbox and return the stdout and stderr.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "code": {
                                "type": "string",
                                "description": "The Python code to execute.",
                            }
                        },
                        "required": ["code"],
                    },
                },
            }
        )

    if tool_settings and tool_settings.get("sandbox_enabled"):
        all_tools.extend(_sandbox_tool_definitions())

    if tenant_id and (file_search_enabled or _has_active_repo_context(tool_settings)):
        from backend.sandbox.ws_runner_provider import GLOBAL_REGISTRY

        if GLOBAL_REGISTRY.is_connected(tenant_id):
            all_tools.extend(_lsp_tool_definitions())

    # External MCP tools come from the hardened client manager: stored
    # tenant integrations first (no skills_enabled gate), legacy
    # tool_settings servers as fallback (legacy gate preserved inside
    # the manager). Schemas are tenant-cached and capped.
    try:
        from backend.services.mcp_client_manager import get_external_tools

        all_tools.extend(await get_external_tools(tenant_id, tool_settings))
    except Exception as e:
        logger.error(f"Failed to fetch external MCP tools: {e}")

    # Curated GitHub connector tools (only when the tenant has an
    # active GitHub integration; the registrar no-ops otherwise).
    try:
        from backend.mcp_server.tools.github_tools import get_github_tools

        all_tools.extend(await get_github_tools(tenant_id, tool_settings))
    except Exception as e:
        logger.error(f"Failed to fetch GitHub connector tools: {e}")

    # Imported OpenAPI actions (only when the tenant has enabled
    # OpenAPI integrations; the registrar no-ops otherwise).
    try:
        from backend.services.openapi_importer import get_openapi_tools

        all_tools.extend(await get_openapi_tools(tenant_id, tool_settings))
    except Exception as e:
        logger.error(f"Failed to fetch OpenAPI action tools: {e}")

    if str(effective_execution_mode).strip().lower() == "plan":
        all_tools = [
            t for t in all_tools if _tool_name_of(t) not in PLAN_MUTATING_TOOL_NAMES
        ]

    return all_tools


from backend.mcp_server.dispatch.office_artifact import (  # noqa: F401
    _OFFICE_ARTIFACT_CONTENT_TYPES,
    _OFFICE_ARTIFACT_FORMATS,
    _build_office_artifact,
)

