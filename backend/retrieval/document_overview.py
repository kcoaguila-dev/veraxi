"""Deterministic whole-document overview retrieval (structural + stratified + graph).

Solves global summarization / book-overview queries where standard top-k vector
similarity search returns fragmented body chunks. Uses metadata already written
during ingestion (``chunk_index``, ``page_number``, ``breadcrumb``, ``source``,
and Neo4j ``qdrant_point_ids``) with zero extra LLM calls.
"""

from __future__ import annotations

import logging
from typing import Any

import sentry_sdk

from backend.config import get_config
from backend.retrieval.merge_rank import VectorHit
from backend.storage.neo4j_client import Neo4jStorageClient
from backend.storage.qdrant_client import QdrantStorageClient

logger = logging.getLogger(__name__)


def _chunk_sort_key(chunk: dict[str, Any]) -> tuple[int, int, str]:
    payload = chunk.get("payload") or {}
    chunk_index = payload.get("chunk_index")
    page_number = payload.get("page_number")
    idx_val = int(chunk_index) if isinstance(chunk_index, (int, float)) else 10**9
    page_val = int(page_number) if isinstance(page_number, (int, float)) else 10**9
    return (idx_val, page_val, str(chunk.get("id") or ""))


def _extract_outline(chunks: list[dict[str, Any]], max_sections: int = 40) -> list[dict[str, Any]]:
    """Build an ordered section outline from ``breadcrumb`` metadata."""
    sections: dict[str, dict[str, Any]] = {}
    ordered_keys: list[str] = []

    for chunk in chunks:
        payload = chunk.get("payload") or {}
        breadcrumb = str(payload.get("breadcrumb") or "").strip()
        if not breadcrumb:
            continue
        page = payload.get("page_number")
        page_int = int(page) if isinstance(page, (int, float)) else None
        if breadcrumb not in sections:
            sections[breadcrumb] = {
                "section": breadcrumb,
                "first_page": page_int,
                "last_page": page_int,
                "chunk_count": 1,
            }
            ordered_keys.append(breadcrumb)
        else:
            entry = sections[breadcrumb]
            entry["chunk_count"] += 1
            if page_int is not None:
                if entry["first_page"] is None or page_int < entry["first_page"]:
                    entry["first_page"] = page_int
                if entry["last_page"] is None or page_int > entry["last_page"]:
                    entry["last_page"] = page_int

    return [sections[k] for k in ordered_keys[:max_sections]]


def _select_stratified_chunks(
    sorted_chunks: list[dict[str, Any]],
    front_count: int = 4,
    sample_count: int = 8,
) -> list[dict[str, Any]]:
    """Select front-matter chunks plus evenly spaced chunks across the full span."""
    total = len(sorted_chunks)
    if total == 0:
        return []
    if total <= front_count + sample_count:
        return list(sorted_chunks)

    selected_indices: list[int] = list(range(min(front_count, total)))
    seen = set(selected_indices)

    remaining_start = min(front_count, total)
    remaining_span = total - remaining_start
    if sample_count > 0 and remaining_span > 0:
        step = remaining_span / sample_count
        for i in range(sample_count):
            pos = min(total - 1, int(remaining_start + (i + 0.5) * step))
            if pos not in seen:
                selected_indices.append(pos)
                seen.add(pos)

    return [sorted_chunks[i] for i in sorted(selected_indices)]


def _page_range(chunks: list[dict[str, Any]]) -> list[int] | None:
    pages = [
        int(p)
        for c in chunks
        if isinstance((p := (c.get("payload") or {}).get("page_number")), (int, float))
    ]
    if not pages:
        return None
    return [min(pages), max(pages)]


def _summarize_single_source(
    source_name: str,
    chunks: list[dict[str, Any]],
    *,
    tenant_id: str,
    neo4j_client: Any,
    front_count: int,
    sample_count: int,
    max_chars_per_chunk: int,
) -> tuple[dict[str, Any], list[VectorHit]]:
    sorted_chunks = sorted(chunks, key=_chunk_sort_key)
    outline = _extract_outline(sorted_chunks)
    sampled = _select_stratified_chunks(
        sorted_chunks, front_count=front_count, sample_count=sample_count
    )
    point_ids = [str(c.get("id") or "") for c in sampled if c.get("id")]

    top_entities: list[dict[str, Any]] = []
    if neo4j_client is not None:
        try:
            top_entities = neo4j_client.get_source_top_entities(
                tenant_id=tenant_id,
                source_ids=[source_name],
                point_ids=point_ids,
                limit=15,
            )
        except Exception as exc:
            sentry_sdk.capture_exception(exc)
            logger.warning("Failed fetching top entities for %s: %s", source_name, exc)

    sampled_records: list[dict[str, Any]] = []
    hits: list[VectorHit] = []
    for chunk in sampled:
        payload = dict(chunk.get("payload") or {})
        raw_text = str(payload.get("text") or "")
        excerpt = raw_text[:max_chars_per_chunk]
        if len(raw_text) > max_chars_per_chunk:
            excerpt += "..."
        sampled_records.append(
            {
                "chunk_index": payload.get("chunk_index"),
                "page_number": payload.get("page_number"),
                "breadcrumb": payload.get("breadcrumb"),
                "text": excerpt,
            }
        )
        hit_payload = dict(payload)
        hit_payload["text"] = excerpt
        hits.append(
            VectorHit(
                id=str(chunk.get("id") or f"overview-{len(hits)}"),
                score=1.0,
                payload=hit_payload,
            )
        )

    summary = {
        "source": source_name,
        "total_chunks": len(sorted_chunks),
        "page_range": _page_range(sorted_chunks),
        "outline": outline,
        "top_entities": top_entities,
        "sampled_chunks": sampled_records,
    }
    return summary, hits


def build_document_overview(
    tenant_id: str,
    source_ids: list[str],
    *,
    qdrant_client: Any = None,
    neo4j_client: Any = None,
    collection_name: str | None = None,
    front_count: int = 4,
    sample_count: int = 8,
    max_chars_per_chunk: int = 900,
) -> tuple[dict[str, Any], list[VectorHit]]:
    """Build deterministic structural + stratified overview for ``source_ids``."""
    clean_ids = [str(s).strip() for s in (source_ids or []) if s and str(s).strip()]
    if not clean_ids:
        return {"tenant_id": tenant_id, "sources": []}, []

    cfg = get_config()
    eff_collection = collection_name or cfg.qdrant_collection_name
    eff_qdrant = qdrant_client or QdrantStorageClient.from_config(cfg)
    eff_neo4j = neo4j_client or Neo4jStorageClient.from_config(cfg)
    should_close_neo4j = neo4j_client is None

    try:
        all_chunks = eff_qdrant.scroll_source_chunks(
            eff_collection, tenant_id, clean_ids
        )
        by_source: dict[str, list[dict[str, Any]]] = {}
        for chunk in all_chunks:
            payload = chunk.get("payload") or {}
            src = str(payload.get("source") or payload.get("document_id") or clean_ids[0])
            by_source.setdefault(src, []).append(chunk)

        summaries: list[dict[str, Any]] = []
        all_hits: list[VectorHit] = []
        for src_name, src_chunks in by_source.items():
            summary, hits = _summarize_single_source(
                src_name,
                src_chunks,
                tenant_id=tenant_id,
                neo4j_client=eff_neo4j,
                front_count=front_count,
                sample_count=sample_count,
                max_chars_per_chunk=max_chars_per_chunk,
            )
            summaries.append(summary)
            all_hits.extend(hits)

        return {"tenant_id": tenant_id, "sources": summaries}, all_hits
    finally:
        if should_close_neo4j and hasattr(eff_neo4j, "close"):
            try:
                eff_neo4j.close()
            except Exception as exc:
                logger.debug("Failed closing Neo4j client after overview: %s", exc)
