"""Document Overview tool: deterministic whole-document structure & stratified sample."""

from __future__ import annotations

import logging
from typing import Any

import sentry_sdk

from backend.retrieval.document_overview import build_document_overview
from backend.retrieval.merge_rank import VectorHit
from backend.storage.scope import scope_filter_values

logger = logging.getLogger(__name__)

TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "document_overview",
        "description": (
            "Retrieve the full structure, front-matter/title/authors, section outline, "
            "stratified full-span excerpts, and key knowledge-graph entities for the "
            "selected Knowledge Hub document(s). ALWAYS call this first when the user "
            "asks to summarize, outline, or explain a whole book, PDF, or attached document."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "source_names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional document titles/IDs to inspect. Omit to inspect all "
                        "currently selected Knowledge Hub sources."
                    ),
                },
                "focus": {
                    "type": "string",
                    "description": (
                        "Optional part, chapter, or topic name (e.g. 'Cash Flow Shenanigans' "
                        "or 'Part Two') to drill down into chronologically."
                    ),
                },
            },
            "required": [],
        },
    }
]


def tool_schemas() -> list[dict[str, Any]]:
    """OpenAI-style function schemas for ``document_overview``."""
    return [
        {
            "type": "function",
            "function": {
                "name": d["name"],
                "description": d["description"],
                "parameters": d["parameters"],
            },
        }
        for d in TOOL_DEFS
    ]


def document_overview(
    source_names: list[str] | None = None,
    *,
    focus: str | None = None,
    tenant_id: str,
    source_scope: dict | None = None,
    qdrant_client: Any = None,
    neo4j_client: Any = None,
) -> tuple[dict[str, Any], list[VectorHit]]:
    """Fetch whole-document overview & stratified VectorHit evidence."""
    _repo_keys, scoped_ids = scope_filter_values(source_scope)
    target_ids = [str(s) for s in (source_names or []) if s] or scoped_ids
    if not target_ids:
        return {"tenant_id": tenant_id, "sources": []}, []

    try:
        return build_document_overview(
            tenant_id=tenant_id,
            source_ids=target_ids,
            qdrant_client=qdrant_client,
            neo4j_client=neo4j_client,
            focus=focus,
        )
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as exc:
        sentry_sdk.capture_exception(exc)
        logger.error("document_overview failed: %s", exc)
        return {"tenant_id": tenant_id, "sources": [], "error": str(exc)}, []
