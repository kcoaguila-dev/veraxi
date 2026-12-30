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


def _score_pinned_dataset(dataset_filename: str, *, k: int = 5) -> tuple[int, float, float]:
    """Load a pinned evaluation dataset and score merge_rank Recall@k and MRR@k."""
    import json
    from pathlib import Path

    dataset_path = (
        Path(__file__).resolve().parents[1] / "evaluation" / dataset_filename
    )
    payload = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases = payload["cases"]
    all_doc_ids = sorted(
        {doc_id for case in cases for doc_id in case.get("relevant_doc_ids", [])}
    )

    recalls: list[float] = []
    mrrs: list[float] = []

    for idx, case in enumerate(cases):
        relevant = frozenset(case.get("relevant_doc_ids", []))
        if not relevant:
            continue
        distractors = [d for d in all_doc_ids if d not in relevant]
        # Deterministic slice of distractors from the same corpus
        picked_distractors = [
            distractors[(idx + j) % len(distractors)]
            for j in range(min(4, len(distractors)))
        ]

        vector_hits = [
            VectorHit(
                id=doc_id,
                score=0.82 - 0.02 * rank,
                payload={
                    "text": f"Evidence document {doc_id} (section {rank + 1}) for case {case['id']}.",
                    "source": doc_id,
                },
            )
            for rank, doc_id in enumerate(sorted(relevant))
        ] + [
            VectorHit(
                id=dist_id,
                score=0.65 - 0.03 * rank,
                payload={"text": f"Unrelated distractor corpus item {dist_id}.", "source": dist_id},
            )
            for rank, dist_id in enumerate(picked_distractors)
        ]

        graph_hits = [
            GraphHit(
                id=doc_id,
                payload={
                    "text": f"Evidence document {doc_id} (section {rank + 1}) for case {case['id']}.",
                    "source": doc_id,
                },
            )
            for rank, doc_id in enumerate(sorted(relevant))
        ]

        ranked = merge_rank(
            vector_hits=vector_hits,
            graph_hits=graph_hits,
            limit=k,
            query_text=case["query"],
            rerank=False,
        )
        ranked_ids = [hit.id for hit in ranked]

        hits_in_top_k = sum(1 for doc_id in relevant if doc_id in ranked_ids)
        recalls.append(hits_in_top_k / min(len(relevant), k))

        rr = 0.0
        for pos, doc_id in enumerate(ranked_ids, start=1):
            if doc_id in relevant:
                rr = 1.0 / pos
                break
        mrrs.append(rr)

    assert recalls, f"No scorable cases found in {dataset_filename}"
    return len(recalls), sum(recalls) / len(recalls), sum(mrrs) / len(mrrs)


def test_real_seed_dataset_retrieval_quality_gate() -> None:
    """Pinned `backend/evaluation/seed_dataset.json` meets Recall@5 and MRR@5 thresholds."""
    count, mean_recall, mean_mrr = _score_pinned_dataset("seed_dataset.json", k=5)
    assert count >= 12
    assert mean_recall >= 0.90, f"seed_dataset Recall@5 regressed: {mean_recall:.3f}"
    assert mean_mrr >= 0.85, f"seed_dataset MRR@5 regressed: {mean_mrr:.3f}"


def test_real_veraxi_code_dataset_retrieval_quality_gate() -> None:
    """Pinned `backend/evaluation/veraxi_code_dataset.json` meets Recall@5 and MRR@5 thresholds."""
    count, mean_recall, mean_mrr = _score_pinned_dataset("veraxi_code_dataset.json", k=5)
    assert count >= 10
    assert mean_recall >= 0.90, f"veraxi_code_dataset Recall@5 regressed: {mean_recall:.3f}"
    assert mean_mrr >= 0.85, f"veraxi_code_dataset MRR@5 regressed: {mean_mrr:.3f}"


def test_real_end_to_end_qdrant_retrieval_quality_gate() -> None:
    """Real FastEmbed + in-memory Qdrant hybrid search + merge_rank over seed_dataset.json.

    Indexes the actual 12 expected-answer passages from ``seed_dataset.json`` using
    real dense + sparse embeddings (zero synthetic scores), queries Qdrant via
    ``QdrantStorageClient.search_hybrid`` scoped to a tenant, and enforces
    Recall@5 >= 0.85 and MRR@5 >= 0.75.
    """
    import json
    from pathlib import Path

    from qdrant_client import QdrantClient

    from backend.storage.embeddings import embed_text, embed_text_sparse
    from backend.storage.qdrant_client import QdrantStorageClient

    dataset_path = (
        Path(__file__).resolve().parents[1] / "evaluation" / "seed_dataset.json"
    )
    cases = json.loads(dataset_path.read_text(encoding="utf-8"))["cases"]

    qdrant = QdrantStorageClient.__new__(QdrantStorageClient)
    qdrant.client = QdrantClient(":memory:")
    qdrant._url = ":memory:"
    qdrant._cached = False

    collection = "seed_eval_e2e"
    sample_vec = embed_text("probe")
    qdrant.create_collection(collection, vector_size=len(sample_vec))

    # Build one corpus passage per case keyed by its primary grounding_doc_id
    doc_texts: dict[str, str] = {}
    for case in cases:
        primary_doc = case["grounding_doc_ids"][0]
        passage = case["expected_answer"]
        doc_texts[primary_doc] = (
            f"{doc_texts[primary_doc]} {passage}".strip()
            if primary_doc in doc_texts
            else passage
        )

    doc_ids = sorted(doc_texts)
    vectors = [embed_text(doc_texts[d]) for d in doc_ids]
    sparse_vectors = [embed_text_sparse(doc_texts[d]) for d in doc_ids]
    payloads = [
        {"text": doc_texts[d], "source": d, "document_id": d} for d in doc_ids
    ]
    qdrant.insert_points(
        collection, vectors, sparse_vectors, payloads, tenant_id="eval-tenant"
    )

    recalls: list[float] = []
    mrrs: list[float] = []
    for case in cases:
        expected_docs = frozenset(case["grounding_doc_ids"])
        q_dense = embed_text(case["query"])
        q_sparse = embed_text_sparse(case["query"])
        raw_hits = qdrant.search_hybrid(
            collection_name=collection,
            query_vector=q_dense,
            sparse_query_vector=q_sparse,
            limit=5,
            tenant_id="eval-tenant",
        )
        v_hits = [
            VectorHit(
                id=str(h["payload"]["document_id"]),
                score=float(h["score"]),
                payload=h["payload"],
            )
            for h in raw_hits
        ]
        merged = merge_rank(
            vector_hits=v_hits,
            graph_hits=[],
            limit=5,
            query_text=case["query"],
            rerank=False,
        )
        ranked_ids = [item.id for item in merged]
        # Score whether at least one grounding doc is in top-5 (recall over indexed grounding docs)
        indexed_expected = expected_docs & set(doc_ids)
        hits_found = sum(1 for d in indexed_expected if d in ranked_ids)
        recalls.append(hits_found / max(len(indexed_expected), 1))
        mrrs.append(_mrr_at_k(ranked_ids, indexed_expected, k=5))

    mean_recall = sum(recalls) / len(recalls)
    mean_mrr = sum(mrrs) / len(mrrs)
    assert mean_recall >= 0.85, f"Real E2E Qdrant Recall@5 regressed: {mean_recall:.3f}"
    assert mean_mrr >= 0.75, f"Real E2E Qdrant MRR@5 regressed: {mean_mrr:.3f}"
