"""Concurrency tests for ONNX cross-encoder reranking in merge_rank."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from backend.retrieval.merge_rank import VectorHit, merge_rank


def test_cross_encoder_rerank_runs_concurrently_without_global_lock():
    """Two simultaneous rerank calls must overlap inside encoder.rerank()."""
    barrier = threading.Barrier(2, timeout=2.0)

    class _ConcurrentEncoder:
        def rerank(self, query: str, documents: list[str]):
            # If a process-global mutex serialized inference, this barrier would time out.
            barrier.wait()
            return [float(len(documents) - i) for i in range(len(documents))]

    hits = [
        VectorHit(id="a", score=0.9, payload={"text": "alpha document content here"}),
        VectorHit(id="b", score=0.8, payload={"text": "beta document content here"}),
    ]

    with (
        patch(
            "backend.retrieval.merge_rank._get_cross_encoder",
            return_value=_ConcurrentEncoder(),
        ),
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        f1 = pool.submit(merge_rank, hits, [], query_text="alpha", rerank=True)
        f2 = pool.submit(merge_rank, hits, [], query_text="beta", rerank=True)
        r1 = f1.result(timeout=3.0)
        r2 = f2.result(timeout=3.0)

    assert [r.id for r in r1] == ["a", "b"]
    assert [r.id for r in r2] == ["a", "b"]
