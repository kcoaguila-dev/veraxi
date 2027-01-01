import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import sentry_sdk
from backend.config import get_config
from backend.ingestion.chunk_embed import embed_code_text, embed_text, embed_text_sparse
from backend.retrieval.merge_rank import VectorHit
from backend.storage.errors import QDRANT_ERRORS
from backend.storage.qdrant_client import QdrantStorageClient
from backend.storage.scope import scope_filter_values

logger = logging.getLogger(__name__)

_EMBED_EXECUTOR = ThreadPoolExecutor(
    max_workers=4, thread_name_prefix="veraxi-query-embed"
)


def _embed_dense_and_sparse(query_text: str, dense_fn: Any) -> Any:
    future_dense = _EMBED_EXECUTOR.submit(dense_fn, query_text)
    future_sparse = _EMBED_EXECUTOR.submit(embed_text_sparse, query_text)
    try:
        query_vector = future_dense.result()
    except Exception:
        future_sparse.cancel()
        raise
    sparse_query_vector = future_sparse.result()
    return query_vector, sparse_query_vector


def _search_collection(
    qdrant_client: QdrantStorageClient,
    collection_name: str,
    query_vector: Any,
    sparse_query_vector: Any,
    limit: int,
    tenant_id: str,
    source_scope: dict | None,
) -> list[VectorHit]:
    results = qdrant_client.search_hybrid(
        collection_name=collection_name,
        query_vector=query_vector,
        sparse_query_vector=sparse_query_vector,
        limit=limit,
        tenant_id=tenant_id,
        source_scope=source_scope,
    )
    return [
        VectorHit(id=hit["id"], score=hit["score"], payload=hit["payload"])
        for hit in results
    ]


def search_vectors(
    query_text: str,
    limit: int = 10,
    *, tenant_id: str,
    source_scope: dict | None = None,
) -> list[VectorHit]:
    """
    Search Qdrant vectors using Hybrid Search (Dense + Sparse).
    Embeds the query_text, performs a hybrid search, and returns VectorHit objects ready for merge_rank.
    ``source_scope`` (Code Mode) narrows the tenant search with a
    MatchAny payload filter on the ingestion payload keys
    (``source`` / ``document_id``) — see
    ``QdrantStorageClient.search_hybrid``.
    """
    config = get_config()
    qdrant_client = QdrantStorageClient.from_config(config)

    repo_keys, source_ids = scope_filter_values(source_scope)
    has_legacy_repos = isinstance(source_scope, dict) and bool(source_scope.get("repos"))
    has_repo_scope = bool(repo_keys) or has_legacy_repos
    code_model_enabled = bool(getattr(config, "code_embedding_model_name", ""))

    if code_model_enabled and has_repo_scope and not source_ids:
        q_vec, s_vec = _embed_dense_and_sparse(query_text, embed_code_text)
        return _search_collection(
            qdrant_client,
            config.code_qdrant_collection_name,
            q_vec,
            s_vec,
            limit,
            tenant_id,
            source_scope,
        )

    q_vec, s_vec = _embed_dense_and_sparse(query_text, embed_text)
    hits = _search_collection(
        qdrant_client,
        config.qdrant_collection_name,
        q_vec,
        s_vec,
        limit,
        tenant_id,
        source_scope,
    )

    if code_model_enabled and (has_repo_scope or not source_ids):
        try:
            code_vec = _EMBED_EXECUTOR.submit(embed_code_text, query_text).result()
            code_hits = _search_collection(
                qdrant_client,
                config.code_qdrant_collection_name,
                code_vec,
                s_vec,
                limit,
                tenant_id,
                source_scope,
            )
            hits.extend(code_hits)
            hits.sort(key=lambda h: h.score, reverse=True)
            hits = hits[:limit]
        except QDRANT_ERRORS + (RuntimeError, ValueError) as exc:
            sentry_sdk.capture_exception(exc)
            logger.debug("Optional code collection search skipped: %s", exc)

    return hits
