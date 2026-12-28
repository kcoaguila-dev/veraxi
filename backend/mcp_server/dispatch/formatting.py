"""Context assembly and async repository tool formatting helpers."""

from __future__ import annotations

from typing import Any

from backend.mcp_server.dispatch.mcp_external import McpHit
from backend.mcp_server.dispatch.tool_catalog import _resolve_active_repo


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


