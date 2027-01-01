"""Shared oversampled hybrid GraphRAG retrieval helper.

Centralizes candidate oversampling (``top_k * 3`` capped to ``RERANK_CANDIDATE_CAP``),
vector-seeded graph expansion, and RRF + cross-encoder fusion in ``merge_rank`` so
production MCP/fact-check/web-RAG callers and evaluation benchmarks share one path.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.config import get_config
from backend.mcp_server.tools.query_graph import (
    query_graph,
    seed_graph_hits_from_vectors,
)
from backend.mcp_server.tools.search_vectors import search_vectors
from backend.retrieval.merge_rank import GraphHit, MergedResult, VectorHit, merge_rank

DEFAULT_CANDIDATE_MULTIPLIER = 3
RERANK_CANDIDATE_CAP = 30


def compute_candidate_limit(limit: int, candidate_multiplier: int = DEFAULT_CANDIDATE_MULTIPLIER) -> int:
    """Return bounded oversampled candidate count for pre-rerank retrieval."""
    safe_limit = max(1, int(limit))
    safe_mult = max(1, int(candidate_multiplier))
    return min(max(safe_limit * safe_mult, safe_limit), RERANK_CANDIDATE_CAP)


def _coerce_vector_hit(hit: Any, idx: int) -> VectorHit:
    if isinstance(hit, VectorHit):
        return hit
    if isinstance(hit, dict):
        raw_payload = hit.get("payload")
        payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else hit
        return VectorHit(
            id=str(hit.get("id") or f"vec-{idx}"),
            score=float(hit.get("score") or 0.0),
            payload=payload,
        )
    return VectorHit(
        id=str(getattr(hit, "id", None) or f"vec-{idx}"),
        score=float(getattr(hit, "score", 0.0) or 0.0),
        payload=getattr(hit, "payload", {}) or {},
    )


def _coerce_graph_hit(hit: Any, idx: int) -> GraphHit:
    if isinstance(hit, GraphHit):
        return hit
    if isinstance(hit, dict):
        raw_payload = hit.get("payload")
        payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else hit
        return GraphHit(id=str(hit.get("id") or f"graph-{idx}"), payload=payload)
    return GraphHit(
        id=str(getattr(hit, "id", None) or f"graph-{idx}"),
        payload=getattr(hit, "payload", {}) or {},
    )


def hybrid_retrieve(
    query_text: str,
    *,
    entity_name: str = "",
    limit: int = 10,
    max_hops: int | None = None,
    tenant_id: str,
    source_scope: dict | None = None,
    rerank: bool | None = None,
    vector_weight: float = 1.0,
    graph_weight: float = 1.0,
    candidate_multiplier: int = DEFAULT_CANDIDATE_MULTIPLIER,
    search_vectors_fn: Callable[..., list[Any]] | None = None,
    query_graph_fn: Callable[..., list[Any]] | None = None,
    merge_rank_fn: Callable[..., list[MergedResult]] | None = None,
) -> list[MergedResult]:
    """Run oversampled vector search, graph expansion, and ``merge_rank`` fusion."""
    cfg = get_config()
    effective_hops = (
        max_hops if max_hops is not None else getattr(cfg, "default_max_hops", 2)
    )
    candidate_limit = compute_candidate_limit(limit, candidate_multiplier)

    sv_fn = search_vectors_fn or search_vectors
    qg_fn = query_graph_fn or query_graph
    mr_fn = merge_rank_fn or merge_rank

    sv_kwargs: dict[str, Any] = {
        "query_text": query_text,
        "limit": candidate_limit,
        "tenant_id": tenant_id,
    }
    if source_scope:
        sv_kwargs["source_scope"] = source_scope
    raw_v_hits = sv_fn(**sv_kwargs)
    v_hits = [_coerce_vector_hit(h, idx) for idx, h in enumerate(raw_v_hits)]

    clean_entity = (entity_name or "").strip()
    raw_g_hits: list[Any] = []
    if clean_entity and graph_weight > 0.0:
        qg_kwargs: dict[str, Any] = {
            "entity_name": clean_entity,
            "max_hops": effective_hops,
            "tenant_id": tenant_id,
        }
        if source_scope:
            qg_kwargs["source_scope"] = source_scope
        raw_g_hits = qg_fn(**qg_kwargs)

    if not raw_g_hits and graph_weight > 0.0:
        raw_g_hits = seed_graph_hits_from_vectors(
            v_hits=v_hits,
            query_text=query_text,
            max_hops=effective_hops,
            tenant_id=tenant_id,
            max_seeds=3,
            query_graph_fn=qg_fn,
            source_scope=source_scope,
        )

    g_hits = [_coerce_graph_hit(h, idx) for idx, h in enumerate(raw_g_hits)]

    return mr_fn(
        vector_hits=v_hits,
        graph_hits=g_hits,
        limit=limit,
        query_text=query_text,
        rerank=rerank,
        vector_weight=vector_weight,
        graph_weight=graph_weight,
    )
