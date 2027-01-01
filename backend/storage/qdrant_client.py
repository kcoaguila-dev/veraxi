"""Pooled Qdrant vector storage client with BYOD URL validation and hybrid search."""

import logging
import threading
import uuid
from collections import OrderedDict
from typing import Any

from backend import context as byod_context
from backend.security.ssrf import validate_byod_qdrant_url
from backend.storage.errors import QDRANT_ERRORS
from backend.storage.scope import scope_filter_values
from qdrant_client import QdrantClient
from qdrant_client.http.exceptions import ApiException, ResponseHandlingException
from qdrant_client.models import (
    Distance,
    Modifier,
    PointStruct,
    SparseVector,
    SparseVectorParams,
    VectorParams,
)

logger = logging.getLogger(__name__)

_MAX_CACHE_SIZE = 32
_CACHE_LOCK = threading.Lock()
_PINNED_CLIENTS: dict[tuple[str, str | None], Any] = {}
_CLIENT_CACHE: OrderedDict[tuple[str, str | None], Any] = OrderedDict()
_INITIALIZED_COLLECTIONS: set[tuple[str, str, int]] = set()


def _is_test_mock(obj: Any) -> bool:
    """Detect unittest.mock objects without importing unittest.mock in production."""
    return type(obj).__module__.startswith("unittest.mock") or hasattr(
        obj, "_mock_return_value"
    )


def _cache_put_client(
    cache_key: tuple[str, str | None], client: Any, *, pinned: bool = False
) -> None:
    """Insert into bounded LRU client cache (or pinned hosted map)."""
    evicted_clients: list[Any] = []
    with _CACHE_LOCK:
        if pinned:
            _PINNED_CLIENTS[cache_key] = client
            return
        _CLIENT_CACHE[cache_key] = client
        _CLIENT_CACHE.move_to_end(cache_key)
        while len(_CLIENT_CACHE) > _MAX_CACHE_SIZE:
            _, evicted = _CLIENT_CACHE.popitem(last=False)
            evicted_clients.append(evicted)

    for evicted in evicted_clients:
        try:
            evicted.close()
        except (OSError, RuntimeError) as err:
            logger.debug("Failed closing evicted Qdrant client: %s", err)


def close_all_qdrant_clients() -> None:
    """Explicitly close all cached Qdrant clients (e.g. during app shutdown)."""
    with _CACHE_LOCK:
        clients = list(_PINNED_CLIENTS.values()) + list(_CLIENT_CACHE.values())
        _PINNED_CLIENTS.clear()
        _CLIENT_CACHE.clear()
        _INITIALIZED_COLLECTIONS.clear()

    for client in clients:
        try:
            client.close()
        except (OSError, RuntimeError) as err:
            logger.debug("Failed closing cached Qdrant client: %s", err)


class QdrantStorageClient:
    """Thread-safe Qdrant client supporting pooled hosted and per-request BYOD instances."""

    def __init__(self, url: str | None = None, api_key: str | None = None):
        if url is None:
            from backend.config import get_config

            cfg = get_config()
            request_url = byod_context.request_qdrant_url.get()
            request_key = byod_context.request_qdrant_key.get()
            if request_url:
                allow_private = not bool(getattr(cfg, "is_enterprise", False))
                request_url = validate_byod_qdrant_url(
                    request_url, allow_private=allow_private
                )
                url = request_url
                if api_key is None:
                    # Never fall back to hosted Qdrant API key for a BYOD URL.
                    api_key = request_key
            else:
                url = cfg.qdrant_url
                if api_key is None:
                    api_key = cfg.qdrant_api_key
            self.collection_name = getattr(cfg, "qdrant_collection_name", "veraxi_vectors")
        else:
            self.collection_name = "veraxi_vectors"

        if not isinstance(url, str) or _is_test_mock(url):
            url = ":memory:"

        self._url = url

        is_mock = _is_test_mock(QdrantClient)
        is_memory_or_path = url == ":memory:" or url.startswith(("file://", "./", "/"))
        self._is_local = is_memory_or_path
        cache_key = (url, api_key)

        cached_client = None
        if not is_mock and not is_memory_or_path:
            with _CACHE_LOCK:
                if cache_key in _PINNED_CLIENTS:
                    cached_client = _PINNED_CLIENTS[cache_key]
                elif cache_key in _CLIENT_CACHE:
                    cached_client = _CLIENT_CACHE[cache_key]
                    _CLIENT_CACHE.move_to_end(cache_key)

        if cached_client is not None:
            self.client = cached_client
            self._is_pooled = True
        else:
            if url == ":memory:":
                self.client = QdrantClient(":memory:")
            elif url.startswith("file://"):
                self.client = QdrantClient(path=url[len("file://") :])
            elif url.startswith(("./", "/")):
                self.client = QdrantClient(path=url)
            elif api_key:
                self.client = QdrantClient(
                    url=url, api_key=api_key, check_compatibility=False
                )
            else:
                self.client = QdrantClient(url=url, check_compatibility=False)

            if not is_mock and not is_memory_or_path:
                _cache_put_client(cache_key, self.client)
                self._is_pooled = True
            else:
                self._is_pooled = False

    @classmethod
    def from_config(cls, config: Any) -> "QdrantStorageClient":
        """Build a client from BYOD request context if present, else from ``config``."""
        # Check if BYOD context variables are set (from request headers)
        request_url = byod_context.request_qdrant_url.get()
        request_key = byod_context.request_qdrant_key.get()

        if request_url:
            allow_private = not bool(getattr(config, "is_enterprise", False))
            request_url = validate_byod_qdrant_url(
                request_url, allow_private=allow_private
            )
            # Never fall back to hosted Qdrant API key for a BYOD URL.
            return cls(url=request_url, api_key=request_key)

        return cls(url=config.qdrant_url, api_key=config.qdrant_api_key)

    def close(self, force: bool = False) -> None:
        """Close the underlying Qdrant client unless it is pooled and ``force`` is ``False``."""
        if force or not getattr(self, "_is_pooled", False):
            try:
                self.client.close()
            except (OSError, RuntimeError) as err:
                logger.debug("Failed closing Qdrant client: %s", err)

    @staticmethod
    def _resolve_distance_enum(distance_metric: str) -> Distance:
        return {
            "EUCLID": Distance.EUCLID,
            "DOT": Distance.DOT,
            "MANHATTAN": Distance.MANHATTAN,
        }.get(distance_metric.upper(), Distance.COSINE)

    def _maybe_recreate_collection(
        self, collection_name: str, vector_size: int, force_recreate: bool
    ) -> None:
        try:
            collection_info = self.client.get_collection(collection_name)
            existing_size = None
            if hasattr(collection_info.config.params, "vectors"):
                v_params = collection_info.config.params.vectors
                if hasattr(v_params, "size"):
                    existing_size = v_params.size
                elif isinstance(v_params, dict) and "" in v_params:
                    existing_size = getattr(v_params[""], "size", None)

            recreate_needed = not collection_info.config.params.sparse_vectors or (
                existing_size is not None and existing_size != vector_size
            )
            if recreate_needed:
                points_count = getattr(collection_info, "points_count", 0) or 0
                if points_count > 0 and not force_recreate:
                    err_msg = (
                        f"Refusing to delete existing collection '{collection_name}' with {points_count} points. "
                        f"Existing vector dimension is {existing_size}, but requested dimension is {vector_size}. "
                        "Match EMBEDDING_DIMENSION / EMBEDDING_MODEL_NAME in your configuration, or explicitly set force_recreate=True."
                    )
                    logger.error(err_msg)
                    raise ValueError(err_msg)

                logger.warning(
                    "Recreating collection '%s' (existing dimension %s -> new dimension %s)",
                    collection_name,
                    existing_size,
                    vector_size,
                )
                self.client.delete_collection(collection_name)
        except ValueError as ve:
            if "Refusing to delete" in str(ve):
                raise
        except QDRANT_ERRORS as e:
            import sentry_sdk

            sentry_sdk.capture_exception(e)

    def create_collection(
        self,
        collection_name: str,
        vector_size: int | None = None,
        distance_metric: str = "Cosine",
        force_recreate: bool = False,
    ) -> None:
        """Create a collection if it doesn't already exist."""
        if vector_size is None:
            from backend.config import get_config

            vector_size = get_config().embedding_dimension

        init_key = (self._url, collection_name, vector_size)
        if (
            getattr(self, "_is_pooled", False)
            and init_key in _INITIALIZED_COLLECTIONS
            and self.client.collection_exists(collection_name)
        ):
            return

        # Safely map the string to the official Qdrant Enum
        d_enum = self._resolve_distance_enum(distance_metric)
        self._maybe_recreate_collection(collection_name, vector_size, force_recreate)

        from backend.config import get_config

        cfg = get_config()

        quantization_config = None
        if getattr(cfg, "qdrant_quantization_enabled", True):
            from qdrant_client.models import (
                ScalarQuantization,
                ScalarQuantizationConfig,
                ScalarType,
            )

            quantization_config = ScalarQuantization(
                scalar=ScalarQuantizationConfig(
                    type=ScalarType.INT8,
                    quantile=0.99,
                    always_ram=True,
                )
            )

        if not self.client.collection_exists(collection_name):
            self.client.create_collection(
                collection_name=collection_name,
                vectors_config=VectorParams(size=vector_size, distance=d_enum),
                sparse_vectors_config={
                    "text-sparse": SparseVectorParams(modifier=Modifier.IDF)
                },
                quantization_config=quantization_config,
            )

        from qdrant_client.http import models

        if not getattr(self, "_is_local", False):
            for field in [
                "tenant_id",
                "file_hash",
                "document_id",
                "source",
                "source_type",
            ]:
                try:
                    self.client.create_payload_index(
                        collection_name=collection_name,
                        field_name=field,
                        field_schema=models.PayloadSchemaType.KEYWORD,
                    )
                except (ApiException, ResponseHandlingException, OSError, RuntimeError, ValueError) as err:
                    logger.debug("Payload index creation skipped for %s: %s", field, err)

        if getattr(self, "_is_pooled", False):
            _INITIALIZED_COLLECTIONS.add(init_key)

    def insert_points(
        self,
        collection_name: str,
        vectors: list[list[float]],
        sparse_vectors: list[dict] | None = None,
        payloads: list[dict[str, Any]] | None = None,
        *,
        tenant_id: str,
    ) -> list[str]:
        """Insert vectors and payloads, returning their generated UUIDs."""
        if payloads is None:
            payloads = [{} for _ in vectors]
        if sparse_vectors is None:
            sparse_vectors = [{"indices": [], "values": []} for _ in vectors]

        from backend.config import get_config

        try:
            default_embedding_model = get_config().embedding_model_name
        except (ImportError, RuntimeError, ValueError, OSError):
            default_embedding_model = ""
        for payload in payloads:
            payload["tenant_id"] = tenant_id
            if default_embedding_model:
                payload.setdefault("embedding_model", default_embedding_model)

        points = []
        point_ids = []
        for vector, sparse, payload in zip(vectors, sparse_vectors, payloads):
            # Check for explicit ID in payload, or generate deterministic UUIDv5 from tenant + source + text
            explicit_id = payload.get("point_id") or payload.get("id")
            if explicit_id:
                point_id = str(explicit_id)
            else:
                source_key = payload.get("source") or payload.get("document_id") or ""
                text_content = payload.get("text", "")
                unique_key = f"{tenant_id}:{source_key}:{text_content}"
                point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, unique_key))
            point_ids.append(point_id)

            # Combine dense and sparse into a dictionary for Qdrant
            qdrant_vector: dict[str, list[float] | SparseVector] = {
                "": vector,
                "text-sparse": SparseVector(
                    indices=sparse["indices"], values=sparse["values"]
                ),
            }

            points.append(
                PointStruct(id=point_id, vector=qdrant_vector, payload=payload)  # type: ignore[arg-type]
            )

        # Batch upsert in chunks of 100 to stay well under Qdrant's 32MB HTTP request limit
        batch_size = 100
        for i in range(0, len(points), batch_size):
            batch = points[i : i + batch_size]
            self.client.upsert(collection_name=collection_name, points=batch)
        return point_ids

    def get_points(
        self, collection_name: str, point_ids: list[str]
    ) -> list[dict[str, Any]]:
        """Get points by their IDs."""
        if not point_ids:
            return []
        batch_size = 100
        points = []
        for i in range(0, len(point_ids), batch_size):
            batch_ids = point_ids[i : i + batch_size]
            retrieved = self.client.retrieve(
                collection_name=collection_name,
                ids=batch_ids,
                with_payload=True,
                with_vectors=True,
            )
            points.extend(retrieved)
        return [{"id": p.id, "payload": p.payload, "vector": p.vector} for p in points]

    def batch_set_payloads(
        self, collection_name: str, payload_by_point_id: dict[str, dict[str, Any]]
    ) -> None:
        """Batch updates payloads across multiple points, grouping identical payloads."""
        if not payload_by_point_id:
            return

        import json

        grouped: dict[str, list[str]] = {}
        payload_map: dict[str, dict[str, Any]] = {}
        for pt_id, payload in payload_by_point_id.items():
            key = json.dumps(payload, sort_keys=True)
            grouped.setdefault(key, []).append(pt_id)
            payload_map[key] = payload

        batch_size = 100
        for key, pids in grouped.items():
            payload = payload_map[key]
            for i in range(0, len(pids), batch_size):
                chunk_pids = pids[i : i + batch_size]
                self.client.set_payload(
                    collection_name=collection_name,
                    payload=payload,
                    points=chunk_pids,
                )

    def search_hybrid(
        self,
        collection_name: str,
        query_vector: list[float],
        sparse_query_vector: dict,
        limit: int = 10,
        *,
        tenant_id: str,
        source_scope: dict | None = None,
        include_public_intel: bool = False,
    ) -> list[dict[str, Any]]:
        """Search for similar vectors using Hybrid Search (Dense + Sparse with RRF).

        Strictly scoped to ``tenant_id`` by default. Pass
        ``include_public_intel=True`` (or call ``search_public_intel``) when
        public ``vuln_intel`` / ``mitre_attack`` corpus records should also be
        searched.
        """
        from qdrant_client.http import models

        if include_public_intel:
            query_filter = models.Filter(
                should=[
                    models.FieldCondition(
                        key="tenant_id", match=models.MatchValue(value=tenant_id)
                    ),
                    models.Filter(
                        must=[
                            models.FieldCondition(
                                key="tenant_id", match=models.MatchValue(value="public")
                            ),
                            models.FieldCondition(
                                key="source_type",
                                match=models.MatchAny(
                                    any=["vuln_intel", "mitre_attack"]
                                ),
                            ),
                        ]
                    ),
                ]
            )
        else:
            query_filter = models.Filter(
                must=[
                    models.FieldCondition(
                        key="tenant_id", match=models.MatchValue(value=tenant_id)
                    )
                ]
            )

        # Code Mode source scoping: when the caller scopes the search
        # to source(s), the tenant filter is kept AND narrowed with a
        # MatchAny payload filter. The filter keys must match what
        # ingestion actually writes (see ingestion/__main__.py):
        # document points carry `source` (the id GET /api/admin/sources
        # returns for a doc) and `document_id` — there is no `source_id`
        # payload key, and filtering on one silently matched nothing.
        # Repo scoping is NOT applied here: code ingestion writes
        # Neo4j only (no Qdrant code points exist to stamp or match a
        # `repo_key` on), so repo scope is enforced by the graph layer
        # (mcp_server/tools/query_graph.py) and must not narrow — let
        # alone empty — the tenant's document results.
        # Public shared intel is not source-scoped, so a scoped search
        # deliberately searches only the tenant's own scoped points.
        _repo_keys, source_ids = scope_filter_values(source_scope)
        if source_ids:
            scope_conditions: list[models.Condition] = [
                models.FieldCondition(
                    key="source", match=models.MatchAny(any=source_ids)
                ),
                models.FieldCondition(
                    key="document_id", match=models.MatchAny(any=source_ids)
                ),
            ]
            query_filter = models.Filter(
                must=[
                    models.FieldCondition(
                        key="tenant_id", match=models.MatchValue(value=tenant_id)
                    ),
                    models.Filter(should=scope_conditions),
                ]
            )

        from backend.config import get_config
        from qdrant_client.http.exceptions import UnexpectedResponse

        cfg = get_config()
        prefetch_mult = getattr(cfg, "qdrant_prefetch_multiplier", 2)
        oversampling = getattr(cfg, "qdrant_rescore_oversampling", 2.0)
        prefetch_limit = max(limit * prefetch_mult, 20)

        search_params = None
        if not getattr(self, "_is_local", False) and getattr(
            cfg, "qdrant_quantization_enabled", True
        ):
            search_params = models.SearchParams(
                quantization=models.QuantizationSearchParams(
                    rescore=True,
                    oversampling=oversampling,
                )
            )

        try:
            results = self.client.query_points(
                collection_name=collection_name,
                prefetch=[
                    models.Prefetch(
                        query=models.SparseVector(
                            indices=sparse_query_vector["indices"],
                            values=sparse_query_vector["values"],
                        ),
                        using="text-sparse",
                        filter=query_filter,
                        limit=prefetch_limit,
                    ),
                    models.Prefetch(
                        query=query_vector,
                        using="",
                        filter=query_filter,
                        params=search_params,
                        limit=prefetch_limit,
                    ),
                ],
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                search_params=search_params,
                limit=limit,
                with_payload=True,
            ).points
        except UnexpectedResponse as e:
            if "Not found: Collection" in str(e):
                return []
            if "Vector dimension error" in str(e):
                err_msg = (
                    f"Vector dimension mismatch in collection '{collection_name}': {e}. "
                    "The query vector dimension does not match the collection's indexed vector dimension. "
                    "Check EMBEDDING_MODEL_NAME and INGESTION_PROFILE."
                )
                logger.error(err_msg)
                raise RuntimeError(err_msg) from e
            raise

        # Convert to same output format
        out = []
        for p in results:
            out.append({"id": p.id, "score": p.score, "payload": p.payload})
        return out

    def delete_points(self, collection_name: str, point_ids: list[str]) -> None:
        """Delete points by their IDs."""
        from qdrant_client.http import models

        self.client.delete(
            collection_name=collection_name,
            points_selector=models.PointIdsList(points=point_ids),  # type: ignore[arg-type]
        )

    def has_file_hash(
        self, collection_name: str, file_hash: str, *, tenant_id: str
    ) -> bool:
        """Check if any points with the given file_hash already exist for this tenant."""
        from qdrant_client.http import models

        try:
            count = self.client.count(
                collection_name=collection_name,
                count_filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="tenant_id", match=models.MatchValue(value=tenant_id)
                        ),
                        models.FieldCondition(
                            key="file_hash", match=models.MatchValue(value=file_hash)
                        ),
                    ]
                ),
                exact=False,
            ).count
            return count > 0
        except QDRANT_ERRORS:
            return False

    def tenant_owns_source(
        self,
        collection_name: str,
        tenant_id: str,
        source_candidates: list[str],
    ) -> bool:
        """Return True if this tenant has at least one ingested point matching any candidate source."""
        from qdrant_client.http import models

        clean = [str(s) for s in source_candidates if s]
        if not clean:
            return False

        try:
            count = self.client.count(
                collection_name=collection_name,
                count_filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="tenant_id", match=models.MatchValue(value=tenant_id)
                        ),
                        models.Filter(
                            should=[
                                models.FieldCondition(
                                    key="source", match=models.MatchAny(any=clean)
                                ),
                                models.FieldCondition(
                                    key="document_id", match=models.MatchAny(any=clean)
                                ),
                            ]
                        ),
                    ]
                ),
                exact=False,
            ).count
            return count > 0
        except QDRANT_ERRORS:
            return False

    def delete_by_document(
        self, collection_name: str, document_id: str, *, tenant_id: str
    ) -> int:
        """Delete all points belonging to a specific document_id for a tenant."""
        from qdrant_client.http import models

        try:
            count_before = self.client.count(
                collection_name=collection_name,
                count_filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="tenant_id", match=models.MatchValue(value=tenant_id)
                        ),
                        models.FieldCondition(
                            key="document_id",
                            match=models.MatchValue(value=document_id),
                        ),
                    ]
                ),
                exact=True,
            ).count

            self.client.delete(
                collection_name=collection_name,
                points_selector=models.FilterSelector(
                    filter=models.Filter(
                        must=[
                            models.FieldCondition(
                                key="tenant_id",
                                match=models.MatchValue(value=tenant_id),
                            ),
                            models.FieldCondition(
                                key="document_id",
                                match=models.MatchValue(value=document_id),
                            ),
                        ]
                    )
                ),
            )
            return count_before
        except QDRANT_ERRORS:
            return 0

    def delete_tenant(self, collection_name: str, tenant_id: str) -> None:
        """Delete all points belonging to a specific tenant."""
        from qdrant_client.http import models

        self.client.delete(
            collection_name=collection_name,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="tenant_id", match=models.MatchValue(value=tenant_id)
                        )
                    ]
                )
            ),
        )

    def scroll_source_chunks(
        self,
        collection_name: str,
        tenant_id: str,
        source_ids: list[str],
        limit: int = 10000,
    ) -> list[dict[str, Any]]:
        """Scroll chunks for specific ``source_ids`` within a tenant without vectors."""
        from qdrant_client.http import models

        clean_ids = [str(s) for s in source_ids if s]
        if not clean_ids:
            return []

        scroll_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="tenant_id", match=models.MatchValue(value=tenant_id)
                ),
                models.Filter(
                    should=[
                        models.FieldCondition(
                            key="source", match=models.MatchAny(any=clean_ids)
                        ),
                        models.FieldCondition(
                            key="document_id", match=models.MatchAny(any=clean_ids)
                        ),
                    ]
                ),
            ]
        )
        payload_selector = models.PayloadSelectorInclude(
            include=[
                "text",
                "source",
                "document_id",
                "chunk_index",
                "page_number",
                "breadcrumb",
                "is_table",
            ]
        )

        chunks: list[dict[str, Any]] = []
        offset = None
        while len(chunks) < limit:
            batch_limit = min(500, limit - len(chunks))
            records, next_offset = self.client.scroll(
                collection_name=collection_name,
                scroll_filter=scroll_filter,
                limit=batch_limit,
                offset=offset,
                with_payload=payload_selector,
                with_vectors=False,
            )
            for point in records:
                chunks.append(
                    {
                        "id": str(point.id),
                        "payload": dict(getattr(point, "payload", None) or {}),
                    }
                )
            if next_offset is None or not records:
                break
            offset = next_offset
        return chunks

    def count(self, collection_name: str, *, tenant_id: str) -> int:
        """Count the number of vectors for a given tenant."""
        from qdrant_client.http import models

        count_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="tenant_id", match=models.MatchValue(value=tenant_id)
                )
            ]
        )
        return self.client.count(
            collection_name=collection_name, count_filter=count_filter, exact=True
        ).count
