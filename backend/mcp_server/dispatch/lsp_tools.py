"""Read-only Live LSP tool definitions and runner sidecar execution."""

from __future__ import annotations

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
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as exc:
        return {
            "status": "lsp_error",
            "tool": tool_name,
            "error": str(exc),
            "fallback_hint": "LSP request failed; fall back to SCIP/Neo4j symbol_lookup or impact_analysis.",
        }
