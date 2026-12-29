"""Tests for remote embedding batching, retries, and empty-input rejection."""

from __future__ import annotations

import math
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.ingestion.chunk_embed import _DenseEmbeddingAdapter


def _make_remote_adapter(mock_create) -> _DenseEmbeddingAdapter:
    adapter = _DenseEmbeddingAdapter.__new__(_DenseEmbeddingAdapter)
    adapter.model_name = "text-embedding-3-small"
    adapter.dimension = 4
    adapter.is_remote = True
    adapter.is_matryoshka = True
    adapter.client = SimpleNamespace(
        embeddings=SimpleNamespace(create=mock_create)
    )
    adapter.model = None
    return adapter


def test_remote_embed_passages_batches_by_batch_size() -> None:
    """1,000 inputs with batch_size=64 must make ceil(1000/64) = 16 API calls."""
    call_sizes: list[int] = []

    def fake_create(**kwargs):
        batch = kwargs["input"]
        call_sizes.append(len(batch))
        return SimpleNamespace(
            data=[SimpleNamespace(embedding=[0.1, 0.2, 0.3, 0.4]) for _ in batch]
        )

    adapter = _make_remote_adapter(fake_create)
    texts = [f"passage {i}" for i in range(1000)]
    vectors = adapter.embed_passages(texts, batch_size=64)

    assert len(vectors) == 1000
    assert len(call_sizes) == math.ceil(1000 / 64)
    assert all(size <= 64 for size in call_sizes)


def test_remote_embed_passages_retries_transient_timeout() -> None:
    """A transient timeout on the first call is retried and succeeds."""
    attempts = {"count": 0}

    def flaky_create(**kwargs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise TimeoutError("upstream embedding timeout")
        return SimpleNamespace(
            data=[SimpleNamespace(embedding=[1.0, 0.0, 0.0, 0.0]) for _ in kwargs["input"]]
        )

    adapter = _make_remote_adapter(flaky_create)
    vectors = adapter.embed_passages(["hello world"], batch_size=64)

    assert attempts["count"] == 2
    assert vectors == [[1.0, 0.0, 0.0, 0.0]]


def test_embed_query_rejects_empty_or_whitespace_input() -> None:
    """embed_query must raise ValueError instead of returning a zero vector."""
    adapter = _make_remote_adapter(MagicMock())

    with pytest.raises(ValueError, match="empty"):
        adapter.embed_query("")

    with pytest.raises(ValueError, match="empty"):
        adapter.embed_query("   \n\t  ")


def test_embed_text_and_embed_code_text_reject_empty_input() -> None:
    """Public embed_text/embed_code_text wrappers must not return zero vectors."""
    from backend.storage.embeddings import embed_code_text, embed_text

    with pytest.raises(ValueError, match="empty"):
        embed_text("")
    with pytest.raises(ValueError, match="empty"):
        embed_text("   ")
    with pytest.raises(ValueError, match="empty"):
        embed_code_text("")
    with pytest.raises(ValueError, match="empty"):
        embed_code_text("\n\t")
