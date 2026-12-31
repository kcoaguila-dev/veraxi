"""Zero-Docker MCP JSON-RPC 2.0 server over stdio backed by LocalGraphStore.

Exposes the lean 7-tool ``code`` profile directly to Claude Code, Cursor,
Windsurf, and Antigravity with zero Docker containers and zero cloud cost.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TextIO

from .local_graph_store import LocalGraphStore

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "veraxi-local-code-graph", "version": "1.0.0"}

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "code_overview",
        "description": "Return indexed file, symbol, edge, and SCIP counts for the local repository.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "code_symbol",
        "description": "Look up a function, class, or method definition by name in the local code graph.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Symbol name or partial qualified name"},
                "limit": {"type": "integer", "default": 20},
            },
            "required": ["name"],
        },
    },
    {
        "name": "code_impact",
        "description": "Trace transitive callers/importers (blast radius) of a symbol with resolution provenance.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "Target symbol name"},
                "max_depth": {"type": "integer", "default": 3},
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "code_search",
        "description": "Identifier-split BM25 full-text search across indexed source files.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "code_read_lines",
        "description": "Read a specific line range from a repository file (path-traversal safe).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "start_line": {"type": "integer", "default": 1},
                "end_line": {"type": "integer", "default": 80},
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "diff_blast_radius",
        "description": "Compute transitive blast radius for all symbols modified in the current git diff.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "base_ref": {"type": "string", "default": "HEAD"},
            },
        },
    },
    {
        "name": "code_reindex",
        "description": "Incrementally re-index modified repository files into .veraxi/graph.db.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class LocalMcpStdioServer:
    """Line-delimited JSON-RPC 2.0 MCP server over stdio."""

    def __init__(self, repo_root: Path | str) -> None:
        self.store = LocalGraphStore(repo_root)
        if self.store.overview()["file_count"] == 0:
            self.store.index_repo()

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> Any:
        if name == "code_overview":
            return self.store.overview()
        if name == "code_symbol":
            return self.store.symbol_lookup(
                str(args["name"]), limit=int(args.get("limit", 20))
            )
        if name == "code_impact":
            return self.store.impact_analysis(
                str(args["symbol"]), max_depth=int(args.get("max_depth", 3))
            )
        if name == "code_search":
            return self.store.search_code(
                str(args["query"]), limit=int(args.get("limit", 10))
            )
        if name == "code_read_lines":
            return self.store.read_lines(
                str(args["file_path"]),
                start_line=int(args.get("start_line", 1)),
                end_line=int(args.get("end_line", 80)),
            )
        if name == "diff_blast_radius":
            return self.store.diff_blast_radius(
                base_ref=str(args.get("base_ref", "HEAD"))
            )
        if name == "code_reindex":
            return self.store.index_repo()
        raise ValueError(f"Unknown tool: {name}")

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        if method == "notifications/initialized":
            return None
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                },
            }
        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": TOOL_DEFINITIONS},
            }
        if method == "tools/call":
            tool_name = params.get("name", "")
            tool_args = params.get("arguments") or {}
            try:
                result = self._dispatch_tool(tool_name, tool_args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {"type": "text", "text": json.dumps(result, indent=2)}
                        ]
                    },
                }
            except (OSError, RuntimeError, ValueError, TimeoutError, ImportError) as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "isError": True,
                        "content": [{"type": "text", "text": str(exc)}],
                    },
                }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve(
        self,
        stdin: TextIO = sys.stdin,
        stdout: TextIO = sys.stdout,
    ) -> int:
        for raw_line in stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as exc:
                err = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                stdout.write(json.dumps(err) + "\n")
                stdout.flush()
                continue
            resp = self.handle_request(req)
            if resp is not None:
                stdout.write(json.dumps(resp) + "\n")
                stdout.flush()
        return 0


def run_mcp_stdio(repo_path: str = ".") -> int:
    """Entry point for ``vx mcp serve``."""
    server = LocalMcpStdioServer(Path(repo_path))
    return server.serve()
