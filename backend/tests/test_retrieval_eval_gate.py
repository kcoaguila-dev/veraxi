"""Deterministic CI retrieval quality gate (Recall@k, MRR@k).

Runs in CI with zero LLM-judge cost against a pinned fixture corpus to catch
ranking regressions in ``backend.retrieval.merge_rank.merge_rank``
(graph + vector RRF fusion, deduplication, and multi-signal boosting).
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.retrieval.merge_rank import GraphHit, VectorHit, merge_rank


@dataclass(frozen=True)
class _EvalCase:
    query: str
    vector_hits: list[VectorHit]
    graph_hits: list[GraphHit]
    relevant_ids: frozenset[str]


_EVAL_SUITE: tuple[_EvalCase, ...] = (
    _EvalCase(
        query="How does Veraxi enforce tenant isolation in Qdrant?",
        vector_hits=[
            VectorHit(
                id="doc-qdrant-tenant",
                score=0.88,
                payload={
                    "text": "QdrantStorageClient filters every query by tenant_id.",
                    "source": "docs/security.md",
                },
            ),
            VectorHit(
                id="doc-neo4j-rls",
                score=0.71,
                payload={
                    "text": "Neo4j Cypher queries bind $tenant_id as a parameter.",
                    "source": "docs/security.md",
                },
            ),
            VectorHit(
                id="doc-unrelated-ui",
                score=0.62,
                payload={
                    "text": "Flutter theme colors use Obsidian tokens.",
                    "source": "docs/ui.md",
                },
            ),
        ],
        graph_hits=[
            GraphHit(
                id="doc-qdrant-tenant",
                payload={
                    "text": "QdrantStorageClient filters every query by tenant_id.",
                    "source": "docs/security.md",
                },
            ),
            GraphHit(
                id="doc-supabase-rls",
                payload={
                    "text": "Supabase RLS policies restrict rows to auth.uid().",
                    "source": "docs/security.md",
                },
            ),
        ],
        relevant_ids=frozenset(
            {"doc-qdrant-tenant", "doc-neo4j-rls", "doc-supabase-rls"}
        ),
    ),
    _EvalCase(
        query="What happens when Neo4j write fails midway during ingestion?",
        vector_hits=[
            VectorHit(
                id="doc-rollback",
                score=0.84,
                payload={
                    "text": "Ingestion rolls back Neo4j nodes by qdrant_point_ids on failure.",
                    "source": "docs/ingestion.md",
                },
            ),
            VectorHit(
                id="doc-distractor-1",
                score=0.70,
                payload={
                    "text": "Docker Compose starts Redis and Qdrant.",
                    "source": "docs/ops.md",
                },
            ),
        ],
        graph_hits=[
            GraphHit(
                id="doc-rollback",
                payload={
                    "text": "Ingestion rolls back Neo4j nodes by qdrant_point_ids on failure.",
                    "source": "docs/ingestion.md",
                },
            ),
        ],
        relevant_ids=frozenset({"doc-rollback"}),
    ),
    _EvalCase(
        query="Where are artifact size limits defined?",
        vector_hits=[
            VectorHit(
                id="doc-artifact-limits",
                score=0.91,
                payload={
                    "text": "MAX_CODE_CHARS and MAX_TITLE_CHARS live in services/artifact_limits.py.",
                    "source": "docs/architecture.md",
                },
            ),
            VectorHit(
                id="doc-distractor-2",
                score=0.45,
                payload={
                    "text": "TTS cache stores synthesized audio clips.",
                    "source": "docs/tts.md",
                },
            ),
        ],
        graph_hits=[],
        relevant_ids=frozenset({"doc-artifact-limits"}),
    ),
)


def _recall_at_k(ranked_ids: list[str], relevant: frozenset[str], k: int) -> float:
    if not relevant:
        return 1.0
    return len(set(ranked_ids[:k]) & relevant) / len(relevant)


def _mrr_at_k(ranked_ids: list[str], relevant: frozenset[str], k: int) -> float:
    for idx, item_id in enumerate(ranked_ids[:k], start=1):
        if item_id in relevant:
            return 1.0 / idx
    return 0.0


def test_deterministic_retrieval_quality_gate() -> None:
    """Enforce minimum Recall@3 and MRR@5 on the pinned hybrid retrieval suite."""
    recalls: list[float] = []
    mrrs: list[float] = []

    for case in _EVAL_SUITE:
        merged = merge_rank(
            vector_hits=case.vector_hits,
            graph_hits=case.graph_hits,
            limit=5,
            query_text=case.query,
            rerank=False,
        )
        ranked_ids = [item.id for item in merged]
        assert len(ranked_ids) == len(set(ranked_ids))
        recalls.append(_recall_at_k(ranked_ids, case.relevant_ids, k=3))
        mrrs.append(_mrr_at_k(ranked_ids, case.relevant_ids, k=5))

    mean_recall_at_3 = sum(recalls) / len(recalls)
    mean_mrr_at_5 = sum(mrrs) / len(mrrs)

    assert mean_recall_at_3 >= 0.90, f"Recall@3 regressed: {mean_recall_at_3:.3f}"
    assert mean_mrr_at_5 >= 0.95, f"MRR@5 regressed: {mean_mrr_at_5:.3f}"
