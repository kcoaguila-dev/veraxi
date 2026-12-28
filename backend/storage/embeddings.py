"""Shared dense & sparse embedding adapters and query-time embedding helpers.

Lives in ``storage/`` so both ``retrieval/`` and ``ingestion/`` can embed
without creating a ``retrieval -> ingestion`` layer dependency.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

_CJK_RE = re.compile(r"([\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af])")
_IDENT_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def expand_code_identifiers(text: str) -> str:
    """Expand camelCase and snake_case identifiers into space-separated sub-tokens.

    Preserves the original identifier so exact and partial identifier queries
    both hit in Qdrant BM25 (e.g. ``buildVideoItem`` -> ``buildVideoItem build video item``).
    """
    if not text:
        return ""

    def _expand_match(m: re.Match[str]) -> str:
        raw = m.group(0)
        parts: list[str] = []
        for snake_part in raw.split("_"):
            if not snake_part:
                continue
            for camel_part in _CAMEL_SPLIT_RE.split(snake_part):
                if camel_part:
                    parts.append(camel_part.lower())
        if len(parts) <= 1:
            return raw
        return f"{raw} {' '.join(parts)}"

    return _IDENT_TOKEN_RE.sub(_expand_match, text)


def _pretokenize_cjk(text: str) -> str:
    """Pad CJK characters with whitespace to prevent BM25 dropping long CJK tokens."""
    if not text:
        return ""
    return _CJK_RE.sub(r" \1 ", text)


class _DenseEmbeddingAdapter:
    """Unified embedding adapter supporting FastEmbed (ONNX) and OpenAI-compatible API."""

    def __init__(
        self,
        config,
        model_name_override: str | None = None,
        dimension_override: int | None = None,
    ):
        self.config = config
        self.api_key = config.embedding_api_key
        self.base_url = config.embedding_base_url
        self.model_name = model_name_override or config.embedding_model_name
        self.dimension = dimension_override or config.embedding_dimension
        self.is_remote = bool(self.api_key or self.base_url)
        _matryoshka_prefixes = (
            "text-embedding-3",
            "nomic-embed",
            "jina-embeddings",
        )
        self.is_matryoshka = (
            self.is_remote
            and any(p in self.model_name for p in _matryoshka_prefixes)
        )

        self.client: Any = None
        self.model: Any = None
        if self.is_remote:
            from openai import OpenAI

            self.client = OpenAI(
                api_key=self.api_key or "local",
                base_url=self.base_url or None,
                timeout=30.0,
            )
        else:
            from fastembed import TextEmbedding

            self.model = TextEmbedding(
                model_name=self.model_name,
                threads=config.embedding_threads,
            )

    def _call_remote_embeddings(
        self, texts: list[str], max_retries: int = 3
    ) -> list[list[float]]:
        import time as _time

        create_kwargs: dict[str, Any] = {"model": self.model_name, "input": texts}
        if self.is_matryoshka and self.dimension:
            create_kwargs["dimensions"] = self.dimension

        last_exc: Exception | None = None
        for attempt in range(max_retries):
            try:
                res = self.client.embeddings.create(**create_kwargs)
                return [item.embedding for item in res.data]
            except (TimeoutError, ConnectionError, OSError) as exc:
                last_exc = exc
                if attempt + 1 < max_retries:
                    _time.sleep(min(0.2 * (2**attempt), 2.0))
        assert last_exc is not None
        raise last_exc

    def embed_passages(
        self, texts: list[str], batch_size: int = 64
    ) -> list[list[float]]:
        if not texts:
            return []
        if self.is_remote and self.client:
            effective_batch = max(1, batch_size)
            vectors: list[list[float]] = []
            for start in range(0, len(texts), effective_batch):
                batch = texts[start : start + effective_batch]
                vectors.extend(self._call_remote_embeddings(batch))
            return vectors
        raw = list(self.model.passage_embed(texts, batch_size=batch_size))
        return [r.tolist() if hasattr(r, "tolist") else list(r) for r in raw]

    def embed_query(self, text: str) -> list[float]:
        if not text or not text.strip():
            raise ValueError("Cannot embed empty text")
        if self.is_remote and self.client:
            return self._call_remote_embeddings([text])[0]
        raw = next(iter(self.model.query_embed([text])))
        return raw.tolist() if hasattr(raw, "tolist") else list(raw)

    def encode(
        self,
        texts: str | list[str],
        batch_size: int = 64,
        normalize_embeddings: bool = True,
    ) -> Any:
        import numpy as np

        if isinstance(texts, str):
            vec = self.embed_query(texts)
            arr = np.array(vec, dtype=np.float32)
            if normalize_embeddings:
                norm = np.linalg.norm(arr)
                if norm > 0:
                    arr = arr / norm
            return arr

        if not texts:
            return np.empty((0, self.dimension), dtype=np.float32)

        vectors = self.embed_passages(texts, batch_size=batch_size)
        arr = np.array(vectors, dtype=np.float32)
        if normalize_embeddings and len(arr) > 0:
            norms = np.linalg.norm(arr, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            arr = arr / norms
        return arr


@lru_cache(maxsize=1)
def get_embedding_model() -> _DenseEmbeddingAdapter:
    """Load model once and cache it."""
    from backend.config import get_config

    config = get_config()
    return _DenseEmbeddingAdapter(config)


@lru_cache(maxsize=1)
def get_code_embedding_model() -> _DenseEmbeddingAdapter:
    """Load optional code-tuned embedding model (falls back to standard model)."""
    from backend.config import get_config

    config = get_config()
    if config.code_embedding_model_name:
        return _DenseEmbeddingAdapter(
            config,
            model_name_override=config.code_embedding_model_name,
            dimension_override=config.code_embedding_dimension,
        )
    return get_embedding_model()


@lru_cache(maxsize=1)
def get_sparse_embedding_model():
    """Load sparse model once and cache it."""
    from fastembed import SparseTextEmbedding

    from backend.config import get_config

    config = get_config()
    model_name = config.sparse_embedding_model_name
    if model_name == "Qdrant/bm25":
        return SparseTextEmbedding(model_name=model_name, disable_stemmer=True)
    return SparseTextEmbedding(model_name=model_name)


def embed_text(text: str) -> list[float]:
    """Embed text using local fastembed ONNX or remote model."""
    if not text:
        from backend.config import get_config

        return [0.0] * get_config().embedding_dimension

    model = get_embedding_model()
    return model.embed_query(text)


def embed_code_text(text: str) -> list[float]:
    """Embed code text using configured code-tuned dense model (or standard fallback)."""
    from backend.config import get_config

    cfg = get_config()
    if not text:
        dim = (
            cfg.code_embedding_dimension
            if cfg.code_embedding_model_name
            else cfg.embedding_dimension
        )
        return [0.0] * dim
    return get_code_embedding_model().embed_query(text)


def embed_text_sparse(text: str) -> dict:
    """Embed text using local fastembed sparse model (BM25 or SPLADE)."""
    if not text:
        return {"indices": [], "values": []}

    from backend.config import get_config

    config = get_config()
    prepared_text = (
        _pretokenize_cjk(expand_code_identifiers(text))
        if config.sparse_embedding_model_name == "Qdrant/bm25"
        else text
    )

    model = get_sparse_embedding_model()
    embeddings = list(model.query_embed([prepared_text]))
    if embeddings and len(embeddings) > 0:
        return {
            "indices": embeddings[0].indices.tolist(),
            "values": embeddings[0].values.tolist(),
        }
    return {"indices": [], "values": []}
