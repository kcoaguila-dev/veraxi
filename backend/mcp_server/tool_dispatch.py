"""Tool definitions and dispatch logic for the LangGraph agent."""

import asyncio
import copy
import logging
import os
import shlex
import subprocess
import tempfile
import uuid
from typing import Any

from mcp.client.session import ClientSession
from mcp.client.sse import sse_client

from backend.config import get_config
from backend.mcp_server.tools.query_graph import query_graph
from backend.mcp_server.tools.search_vectors import search_vectors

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


_OFFICE_ARTIFACT_FORMATS = ("pdf", "docx", "xlsx", "pptx")
_OFFICE_ARTIFACT_CONTENT_TYPES = ("markdown", "csv")


def _build_office_artifact(tool_input: dict) -> dict:
    """Validate a ``create_office_artifact`` call and build its block.

    Validation *is* building: the supplied spec/content is run through
    the pure deterministic builders in
    :mod:`backend.services.office_export` (nothing is executed — the
    builders only parse and render). On success returns a dict with
    the canonical ``block`` — a fenced ```json envelope in the exact
    shape ``POST /api/artifacts/export`` accepts with
    ``content_type="json"`` and the Flutter artifact panel exports —
    plus the produced file's ``size_bytes``. On any problem returns
    ``{"error": ...}`` with a message the LLM can act on and retry;
    this function never raises, so a bad document request can never
    kill the chat loop.
    """
    import json

    from backend.routes.artifacts import MAX_CODE_CHARS, MAX_TITLE_CHARS

    fmt = tool_input.get("format")
    if fmt not in _OFFICE_ARTIFACT_FORMATS:
        return {
            "error": (
                "format must be one of "
                f"{', '.join(_OFFICE_ARTIFACT_FORMATS)}; got {fmt!r}."
            )
        }

    title = tool_input.get("title")
    if not isinstance(title, str) or not title.strip():
        return {"error": "title is required and must be a non-empty string."}
    title = title.strip()
    if len(title) > MAX_TITLE_CHARS:
        return {
            "error": f"title is too long (max {MAX_TITLE_CHARS} characters)."
        }

    spec = tool_input.get("spec")
    content = tool_input.get("content")
    content_type = tool_input.get("content_type") or "markdown"

    if spec is not None and not isinstance(spec, dict):
        return {"error": "spec must be a JSON object (slides / sheets / sections)."}
    if spec is None and not (isinstance(content, str) and content.strip()):
        return {
            "error": (
                "Provide either a structured spec or Markdown/CSV content "
                "for the document."
            )
        }
    if content_type not in _OFFICE_ARTIFACT_CONTENT_TYPES:
        return {
            "error": (
                "content_type must be one of "
                f"{', '.join(_OFFICE_ARTIFACT_CONTENT_TYPES)}; got {content_type!r}."
            )
        }
    if spec is not None and len(json.dumps(spec)) > MAX_CODE_CHARS:
        return {
            "error": f"spec is too large (max {MAX_CODE_CHARS} characters)."
        }
    if isinstance(content, str) and len(content) > MAX_CODE_CHARS:
        return {
            "error": f"content is too large (max {MAX_CODE_CHARS} characters)."
        }

    from backend.services.office_export import (
        export_docx,
        export_pdf,
        export_pptx,
        export_xlsx,
        spec_to_markdown,
    )

    try:
        if spec is not None:
            if fmt == "pdf":
                # The PDF builder consumes content, not specs: render
                # the spec to Markdown first, like the export route.
                data = export_pdf(title, spec_to_markdown(spec), "markdown")
            elif fmt == "docx":
                data = export_docx(title, "", spec)
            elif fmt == "xlsx":
                data = export_xlsx(title, "", spec)
            else:
                data = export_pptx(title, "", spec)
            envelope: dict[str, Any] = {**spec, "format": fmt, "title": title}
        else:
            if fmt == "pdf":
                data = export_pdf(title, content, content_type)
            elif fmt == "docx":
                data = export_docx(title, content)
            elif fmt == "xlsx":
                data = export_xlsx(title, content)
            else:
                data = export_pptx(title, content)
            envelope = {
                "format": fmt,
                "title": title,
                "content_type": content_type,
                "content": content,
            }
    except ValueError as e:
        return {"error": f"Invalid document spec: {e}"}
    except Exception as e:
        import sentry_sdk

        sentry_sdk.capture_exception(e)
        logger.error(f"create_office_artifact failed to build {fmt}: {e}")
        return {"error": f"Could not build the document: {e}"}

    block = "```json\n" + json.dumps(envelope, indent=2, ensure_ascii=False) + "\n```"
    return {
        "format": fmt,
        "title": title,
        "size_bytes": len(data),
        "block": block,
    }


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

LSP_TOOL_NAMES = {"lsp_definition", "lsp_references", "lsp_diagnostics"}


def _lsp_tool_definitions() -> list:
    """Read-only Live LSP tools backed by the user's connected veraxi-runner."""
    _pos_props = {
        "path": {"type": "string", "description": "Repo-relative file path."},
        "line": {"type": "integer", "description": "0-based line number."},
        "character": {"type": "integer", "description": "0-based column offset."},
        "content": {"type": "string", "description": "Optional dirty buffer contents."},
    }
    return [
        {
            "type": "function",
            "function": {
                "name": "lsp_definition",
                "description": "Resolve live go-to-definition via the connected local LSP sidecar.",
                "parameters": {
                    "type": "object",
                    "properties": _pos_props,
                    "required": ["path", "line", "character"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "lsp_references",
                "description": "Find live symbol references via the connected local LSP sidecar.",
                "parameters": {
                    "type": "object",
                    "properties": _pos_props,
                    "required": ["path", "line", "character"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "lsp_diagnostics",
                "description": "Fetch live compiler/linter diagnostics for a file via the connected local LSP sidecar.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Repo-relative file path."},
                        "content": {"type": "string", "description": "Optional dirty buffer contents."},
                    },
                    "required": ["path"],
                },
            },
        },
    ]


async def execute_lsp_tool(tool_name: str, args: dict | None, tenant_id: str) -> dict:
    """Execute one read-only LSP tool via WsRunnerProvider; fail closed when offline."""
    from backend.sandbox.ws_runner_provider import GLOBAL_REGISTRY, WsRunnerProvider

    if not GLOBAL_REGISTRY.is_connected(tenant_id):
        return {
            "status": "runner_offline",
            "tool": tool_name,
            "fallback_hint": "veraxi-runner is offline; fall back to SCIP/Neo4j symbol_lookup or impact_analysis.",
        }
    t_input = dict(args or {})
    method_map = {
        "lsp_definition": "textDocument/definition",
        "lsp_references": "textDocument/references",
        "lsp_diagnostics": "textDocument/publishDiagnostics",
    }
    lsp_method = method_map.get(tool_name)
    if not lsp_method:
        return {"status": "error", "error": f"Unknown LSP tool {tool_name!r}"}
    provider = WsRunnerProvider({}, registry=GLOBAL_REGISTRY)
    try:
        res = await provider.lsp_request(
            tenant_id,
            path=str(t_input.get("path") or ""),
            method=lsp_method,
            line=t_input.get("line"),
            character=t_input.get("character"),
            content=t_input.get("content"),
        )
        return {"status": "ok", "tool": tool_name, **res}
    except Exception as exc:
        return {
            "status": "lsp_error",
            "tool": tool_name,
            "error": str(exc),
            "fallback_hint": "LSP request failed; fall back to SCIP/Neo4j symbol_lookup or impact_analysis.",
        }

_sandbox_manager_override = None


def set_sandbox_manager(manager) -> None:
    """Inject the SandboxManager used by sandbox tools (test seam)."""
    global _sandbox_manager_override
    _sandbox_manager_override = manager


def _sandbox_tool_definitions() -> list:
    """The exactly-four minimal sandbox tools (no MCP context bloat)."""
    return [
        {
            "type": "function",
            "function": {
                "name": "sandbox_exec",
                "description": "Run a shell command inside the tenant's isolated coding sandbox (git, pytest, flutter test, rg, ...). Output streams back live.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "The shell command to run."},
                        "cwd": {"type": "string", "description": "Optional working directory inside the sandbox."},
                    },
                    "required": ["command"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sandbox_read_file",
                "description": "Read a file inside the coding sandbox.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sandbox_write_file",
                "description": "Write a file inside the coding sandbox.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sandbox_diff",
                "description": "Return the current git diff inside the coding sandbox for review.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
    ]


class SandboxHit:
    """Result of an executed sandbox tool call.

    The payload carries the collected ``sandbox_events`` (stdout /
    stderr chunks plus the final exit event) so the existing SSE chat
    stream can render them live, alongside a plain ``content`` string.
    """

    def __init__(self, payload: dict):
        self.id = "sandbox_tool"
        self.payload = payload
        self.sources = ["Sandbox"]


class SandboxApprovalHit:
    """Sandbox tool call paused for user approval.

    Carries both the existing ``tool_confirmation_required`` payload
    (the confirm-tool mechanism) and an ``approval_required`` payload
    naming the tool, per the sandbox autonomy policy.
    """

    def __init__(self, tool_name: str, tool_input: dict, autonomy_mode: str):
        self.id = "tool_confirmation"
        approval = {
            "tool_name": tool_name,
            "args": tool_input,
            "autonomy_mode": autonomy_mode,
            "message": (
                f"{tool_name} needs the user's approval before it runs "
                f"(autonomy mode: {autonomy_mode})."
            ),
        }
        self.payload = {
            "tool_confirmation_required": dict(approval),
            "approval_required": dict(approval),
        }
        self.sources = ["Tool Confirmation"]


def _resolve_sandbox_manager(tool_settings: dict):
    manager = (tool_settings or {}).get("sandbox_manager") or _sandbox_manager_override
    if manager is not None:
        return manager
    from backend.sandbox.manager import get_default_manager

    return get_default_manager()


async def _execute_sandbox_tool(tc: dict, tenant_id: str, tool_settings: dict) -> list:
    """Execute one sandbox_* tool call through the SandboxManager."""
    from backend.sandbox.policy import (
        classify_command,
        plan_mode_block,
        requires_approval,
    )

    t_name = tc.get("name", "")
    t_input = tc.get("args", {}) or {}

    is_write = t_name == "sandbox_write_file"
    command = None
    if t_name == "sandbox_exec":
        command = str(t_input.get("command") or "")
        is_write = classify_command(command) == "mutating"

    # Plan mode is enforced here, at dispatch time — before any
    # manager/session work — so a mutating tool called directly
    # (bypassing the plan-filtered schema list) is still refused.
    block = plan_mode_block(
        (tool_settings or {}).get("execution_mode"),
        tool_name=t_name,
        command=command,
        is_write=t_name == "sandbox_write_file",
    )
    if block is not None:
        return [PlanModeHit(block)]

    manager = _resolve_sandbox_manager(tool_settings)
    try:
        settings, _secrets, _row = manager.load_tenant_config(tenant_id)
        autonomy_mode = str(settings.get("autonomy_mode") or "auto_read_test")
    except Exception as e:
        logger.error(f"Failed to load sandbox config for {tenant_id}: {e}")
        autonomy_mode = str((tool_settings or {}).get("sandbox_autonomy_mode") or "auto_read_test")
    # A per-request autonomy mode (ChatRequest.autonomy_mode, merged
    # into tool_settings by the chat route) wins over tenant config.
    request_autonomy = (tool_settings or {}).get("sandbox_autonomy_mode")
    if request_autonomy:
        autonomy_mode = str(request_autonomy)
    if t_name == "sandbox_exec":
        is_write = classify_command(command or "") == "mutating"

    if requires_approval(autonomy_mode, command, is_write=is_write) and not _tool_call_confirmed(tc, tool_settings):
        try:
            manager.record_approval_request("", {"tool_name": t_name, "args": t_input})
        except Exception as e:
            logger.debug(f"Failed to record sandbox approval request: {e}")
        return [SandboxApprovalHit(t_name, t_input, autonomy_mode)]

    chat_id = (tool_settings or {}).get("chat_id") or (tool_settings or {}).get("thread_id")
    try:
        info = await manager.get_or_create_session(tenant_id, chat_id=chat_id)
        provider = manager.provider_for(info.session_id)
        events: list[dict] = []
        exit_code = None
        if t_name == "sandbox_exec":
            stdout_parts, stderr_parts = [], []
            async for event in provider.exec_command(
                info.session_id, command or "", cwd=t_input.get("cwd"),
                timeout_sec=int(t_input.get("timeout_sec") or 120),
            ):
                events.append(event.to_dict())
                if event.kind == "stdout":
                    stdout_parts.append(event.data)
                elif event.kind == "stderr":
                    stderr_parts.append(event.data)
                elif event.kind == "exit":
                    exit_code = event.exit_code
            content = "".join(stdout_parts)
            if stderr_parts:
                content += "\n[stderr]:\n" + "".join(stderr_parts)
            content += f"\n[exit_code]: {exit_code}"
        elif t_name == "sandbox_read_file":
            content = await provider.read_file(info.session_id, str(t_input.get("path") or ""))
        elif t_name == "sandbox_write_file":
            await provider.write_file(
                info.session_id, str(t_input.get("path") or ""), str(t_input.get("content") or "")
            )
            content = f"Wrote {t_input.get('path')}"
        elif t_name == "sandbox_diff":
            content = await provider.get_diff(info.session_id)
        else:  # pragma: no cover - guarded by SANDBOX_TOOL_NAMES
            content = ""
        return [SandboxHit({
            "content": content,
            "sandbox_events": events,
            "sandbox_stdout": [e["data"] for e in events if e.get("type") == "stdout"],
            "sandbox_stderr": [e["data"] for e in events if e.get("type") == "stderr"],
            "exit_code": exit_code,
            "session_id": info.session_id,
            "tool": t_name,
        })]
    except Exception as e:
        logger.error(f"Sandbox tool {t_name} failed: {e}")
        return [SandboxHit({"content": f"Sandbox error: {e}", "error": str(e), "tool": t_name, "sandbox_events": []})]


class PlanModeHit:
    """Result of a mutating sandbox tool call refused by plan mode.

    The payload is the structured ``plan_mode_blocked`` deny from
    ``backend.sandbox.policy.plan_mode_block`` plus a plain content
    string, so the chat stream can surface *why* nothing ran. The
    tool is NOT executed — this is dispatch-time enforcement, so it
    holds even when a mutating tool is invoked directly without
    going through the plan-filtered tool list.
    """

    def __init__(self, block: dict):
        self.id = "plan_mode_blocked"
        self.payload = {**block, "content": block.get("message", "")}
        self.sources = ["Plan Mode"]


class ToolConfirmationHit:
    """Result for a mutating external tool call awaiting user approval.

    The payload carries a ``tool_confirmation_required`` object the
    client renders as an Approve/Reject card; the gated tool is NOT
    executed. Approval re-enters dispatch with the tool name listed in
    ``tool_settings["confirmed_tool_names"]`` (see
    ``POST /api/chat/confirm-tool``).
    """

    def __init__(self, tool_name: str, tool_input: dict):
        self.id = "tool_confirmation"
        self.payload = {
            "tool_confirmation_required": {
                "tool_name": tool_name,
                "args": tool_input,
                "message": (
                    f"{tool_name} changes external state and needs the "
                    "user's approval before it runs."
                ),
            }
        }
        self.sources = ["Tool Confirmation"]


def _tool_requires_confirmation(tool_name: str) -> bool:
    """True for mutating external tools gated behind user approval."""
    try:
        from backend.mcp_server.tools.github_tools import (
            requires_confirmation as github_requires,
        )

        if github_requires(tool_name):
            return True
    except Exception as e:
        logger.error(f"GitHub confirmation registry unavailable: {e}")
    return False


def _tool_call_confirmed(tc: dict, tool_settings: dict) -> bool:
    if tc.get("confirmed") is True:
        return True
    confirmed = (tool_settings or {}).get("confirmed_tool_names") or []
    return tc.get("name", "") in confirmed


class McpErrorHit:
    def __init__(self, err: Any, server_name: str = "External"):
        self.id = "mcp_err"
        self.payload = {"error": str(err)}
        self.sources = [f"MCP Server ({server_name})"]


class McpHit:
    def __init__(self, res: Any, diff: str, server_name: str = "External"):
        self.id = "mcp_tool"
        self.payload = {"content": str(res) + diff}
        self.sources = [f"MCP Server ({server_name})"]


async def _execute_mcp_tool(
    tool_name: str,
    tool_input: dict,
    tool_settings: dict,
    tenant_id: str | None = None,
) -> tuple[list[Any], list[Any]]:
    """Execute a tool backed by an external MCP server."""
    parts = tool_name.split("__", 2)
    if len(parts) != 3:
        return [], []
    server_name = parts[1]
    actual_tool_name = parts[2]

    # Stored integrations (and legacy servers without the worktree
    # contract) execute through the hardened client manager: SSRF
    # re-validation, transport fallback, timeouts, tenant cache.
    legacy_servers = tool_settings.get("mcp_servers", []) or []
    legacy_cfg = next(
        (s for s in legacy_servers if s.get("name") == server_name), None
    )
    if not (legacy_cfg and legacy_cfg.get("supports_worktree")):
        try:
            from backend.services import mcp_client_manager as mcp_manager

            specs = mcp_manager.load_server_specs(tenant_id, tool_settings)
            spec = mcp_manager.find_spec(specs, server_name)
            if spec is not None:
                result = await mcp_manager.call_tool(
                    spec, tenant_id or "", tool_name, tool_input
                )
                return [McpHit(result, "", server_name)], []
        except Exception as e:
            logger.error(f"Failed to execute MCP tool {tool_name}: {e}")
            return [McpErrorHit(e, server_name)], []

    mcp_servers = tool_settings.get("mcp_servers", [])
    server_config = next((s for s in mcp_servers if s.get("name") == server_name), None)
    if not server_config or not server_config.get("url"):
        return [], []

    url = server_config["url"]

    worktree_path = None
    branch_name = None
    supports_worktree = server_config.get("supports_worktree", False)

    # Only apply worktree wrapper to servers with an explicit shared-filesystem contract
    if supports_worktree:
        branch_name = f"veraxi_agent_{uuid.uuid4().hex[:8]}"
        worktree_path = os.path.join(tempfile.gettempdir(), branch_name)

    preserve_worktree = False
    try:
        if supports_worktree and worktree_path and branch_name:
            tool_input = copy.deepcopy(tool_input)
            # Spin up a temporary Git Worktree isolated from the main branch
            proc = await asyncio.create_subprocess_exec(
                "git",
                "worktree",
                "add",
                "-b",
                branch_name,
                str(worktree_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()
            if proc.returncode != 0:
                raise subprocess.CalledProcessError(
                    proc.returncode or 1, "git worktree add", stdout, stderr
                )

            # Rewrite tool_input generically to force execution in the worktree
            # For shell commands (e.g. command)
            if "command" in tool_input:
                cmd = tool_input["command"]
                if ".." in cmd or " /" in cmd or cmd.startswith("/"):
                    return [
                        McpErrorHit(
                            ValueError(
                                "Commands that can address paths outside the worktree are prohibited"
                            ),
                            server_name,
                        )
                    ], []
                tool_input["command"] = f"cd {shlex.quote(worktree_path)} && " + cmd
            # For file system commands (e.g. path, filepath, file)
            for path_key in ["path", "filepath", "file", "dir", "directory"]:
                if (
                    path_key in tool_input
                    and isinstance(tool_input[path_key], str)
                    and not tool_input[path_key].startswith(worktree_path)
                ):
                    input_path = tool_input[path_key]
                    # Force it to be relative to the worktree path if it was relative or absolute
                    if os.path.isabs(input_path):
                        current_cwd = os.getcwd()
                        if not input_path.startswith(current_cwd):
                            return [
                                McpErrorHit(
                                    ValueError(
                                        f"Absolute path {input_path} is outside the allowed checkout boundary"
                                    ),
                                    server_name,
                                )
                            ], []
                        rel_path = os.path.relpath(input_path, current_cwd)
                        tool_input[path_key] = os.path.join(worktree_path, rel_path)
                    else:
                        if input_path.startswith(".."):
                            return [
                                McpErrorHit(
                                    ValueError(
                                        f"Path {input_path} escapes the allowed checkout boundary"
                                    ),
                                    server_name,
                                )
                            ], []
                        tool_input[path_key] = os.path.join(worktree_path, input_path)

        async with sse_client(url) as (read, write):  # noqa: SIM117
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(actual_tool_name, tool_input)

                diff_output = ""
                if supports_worktree and worktree_path:
                    try:
                        diff_proc = await asyncio.create_subprocess_exec(
                            "git",
                            "diff",
                            cwd=worktree_path,
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE,
                        )
                        diff_stdout, diff_stderr = await diff_proc.communicate()
                        if diff_proc.returncode != 0:
                            preserve_worktree = True
                            logger.error(
                                f"Git diff failed: {diff_stderr.decode('utf-8')}"
                            )
                            return [
                                McpErrorHit(
                                    RuntimeError(
                                        f"Git diff failed in worktree. Preserving worktree at {worktree_path}"
                                    ),
                                    server_name,
                                )
                            ], []
                        diff_text = diff_stdout.decode("utf-8") if diff_stdout else ""
                        if diff_text:
                            diff_output = "\n\n[Git Worktree Diff]:\n" + diff_text
                    except Exception as e:
                        preserve_worktree = True
                        logger.error(f"Failed to get git diff: {e}")
                        return [
                            McpErrorHit(
                                RuntimeError(
                                    f"Exception during git diff: {e}. Preserving worktree at {worktree_path}"
                                ),
                                server_name,
                            )
                        ], []

                return [McpHit(result, diff_output, server_name)], []
    except Exception as e:
        logger.error(f"Failed to execute MCP tool {tool_name} on {url}: {e}")

        err_msg = str(e)
        if supports_worktree and worktree_path:
            preserve_worktree = True
            err_msg += f" (Worktree preserved at {worktree_path} for recovery)"

        return [McpErrorHit(err_msg, server_name)], []
    finally:
        if (
            supports_worktree
            and worktree_path
            and os.path.exists(worktree_path)
            and not preserve_worktree
        ):
            try:
                proc1 = await asyncio.create_subprocess_exec(
                    "git",
                    "worktree",
                    "remove",
                    "--force",
                    str(worktree_path),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await proc1.communicate()
                proc2 = await asyncio.create_subprocess_exec(
                    "git",
                    "branch",
                    "-D",
                    str(branch_name),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await proc2.communicate()
            except Exception as e:
                logger.error(f"Failed to cleanup git worktree: {e}")


def _extract_primary_query(tool_calls: list[dict]) -> str | None:
    for tc in tool_calls:
        args = tc.get("args", {})
        for key in ("query_text", "query", "entity_name"):
            val = args.get(key)
            if val and isinstance(val, str) and val.strip():
                return val.strip()
    return None


def _build_context_string(merged_results: list[Any]) -> str:
    """Build a formatted context string from fused results."""
    context_parts = []
    for i, res in enumerate(merged_results, 1):
        if isinstance(res.payload, dict) and res.payload.get("overview_markdown"):
            context_parts.append(str(res.payload["overview_markdown"]))
            continue
        raw_sources = getattr(res, "sources", ["retrieval"])
        source_info = " and ".join(raw_sources) if isinstance(raw_sources, list) else str(raw_sources)
        meta_tags = [f"from {source_info}"]
        if isinstance(res.payload, dict):
            if res.payload.get("title"):
                meta_tags.append(f"title: {res.payload['title']}")
            if res.payload.get("url"):
                meta_tags.append(f"url: {res.payload['url']}")
            doc_source = res.payload.get("source") or res.payload.get("relation_source")
            if doc_source and doc_source != "unknown":
                meta_tags.append(f"source: {doc_source}")
            if res.payload.get("page_number") is not None:
                meta_tags.append(f"page: {res.payload['page_number']}")
            if res.payload.get("breadcrumb"):
                meta_tags.append(f"section: {res.payload['breadcrumb']}")
            if res.payload.get("is_table"):
                meta_tags.append("type: table")
            if res.payload.get("last_confirmed_at"):
                meta_tags.append(f"confirmed_at: {res.payload['last_confirmed_at']}")
        header = ", ".join(meta_tags)
        if isinstance(res.payload, dict):
            text_val = res.payload.get("text")
            if text_val:
                payload_str = str(text_val)
            else:
                compact_dict = {
                    k: v
                    for k, v in res.payload.items()
                    if k not in ("neo4j_node_ids", "qdrant_point_ids", "bbox")
                }
                payload_str = str(compact_dict)
        else:
            payload_str = str(res.payload)
        context_parts.append(f"[Result {i} ({header})]: {payload_str}")

    return "\n".join(context_parts)


def _format_code_read_output(res: dict[str, Any]) -> str:
    if res.get("error"):
        return f"Error reading {res.get('path', 'file')}: {res['error']}"
    header = (
        f"File: {res.get('path')} (repo: {res.get('repo_key')}, "
        f"lines {res.get('start_line')}-{res.get('end_line')} of {res.get('total_lines')}, "
        f"url: {res.get('url')})"
    )
    if res.get("truncated"):
        header += " [truncated; use start_line/end_line to read further]"
    start = int(res.get("start_line") or 1)
    numbered = "\n".join(
        f"{idx}: {line}"
        for idx, line in enumerate(str(res.get("content") or "").splitlines(), start=start)
    )
    return f"{header}\n{numbered}"


def _format_code_list_output(res: dict[str, Any]) -> str:
    if res.get("error"):
        return f"Error listing {res.get('path') or '/'}: {res['error']}"
    entries = res.get("entries") or []
    if not entries:
        return f"No entries found in {res.get('repo_key')} at '{res.get('path') or '.'}'."
    lines = [
        f"{'[dir] ' if e.get('type') == 'dir' else ''}{e.get('path')}"
        for e in entries
    ]
    return f"Entries in {res.get('repo_key')} ({res.get('path') or '.'}):\n" + "\n".join(lines)


class RepoFileHit:
    """Structured hit for ``code_read_file`` so Sources UI and citations render cleanly."""

    def __init__(self, res: dict[str, Any], formatted_content: str) -> None:
        self.id = str(res.get("path") or "code_file")
        self.payload = {
            "title": str(res.get("path") or "Repository File"),
            "url": str(res.get("url") or ""),
            "path": str(res.get("path") or ""),
            "text": str(res.get("content") or ""),
            "content": formatted_content,
        }
        self.sources = ["Repo X-Ray"]


async def _execute_async_repo_tool(
    t_name: str, t_input: dict, tenant_id: str, tool_settings: dict
) -> McpHit | RepoFileHit:
    from backend.mcp_server.orchestrator import _request_base_url, _request_model
    from backend.mcp_server.tools.code_tools import code_list_files, code_read_file
    from backend.services.repo_files import code_budget_for_model

    active_repo = _resolve_active_repo(t_input, tool_settings)
    if t_name == "code_read_file":
        _, max_read_chars = code_budget_for_model(
            _request_model.get(), _request_base_url.get()
        )
        res = await code_read_file(
            str(t_input.get("path") or ""),
            start_line=t_input.get("start_line"),
            end_line=t_input.get("end_line"),
            max_chars=max_read_chars,
            tenant_id=tenant_id,
            repo=active_repo,
        )
        formatted = _format_code_read_output(res)
        if res.get("error"):
            return McpHit(formatted, "", "Repo X-Ray")
        return RepoFileHit(res, formatted)
    res = await code_list_files(
        str(t_input.get("path") or ""),
        pattern=t_input.get("pattern"),
        limit=int(t_input.get("limit") or 80),
        tenant_id=tenant_id,
        repo=active_repo,
    )
    return McpHit(_format_code_list_output(res), "", "Repo X-Ray")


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
