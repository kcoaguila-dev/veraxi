import dataclasses
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor

import redis

from backend.config import get_config
from backend.ingestion.entity_resolution import normalize_name
from backend.mcp_server.tools.ingest_document import mcp_ingest_document
from backend.mcp_server.tools.query_graph import query_graph
from backend.mcp_server.tools.query_optimizer import (
    inject_temporal_context,
    optimize_search_query,
)
from backend.mcp_server.tools.scrapers.robots_gate import RobotsGate
from backend.mcp_server.tools.search_providers import get_search_provider
from backend.mcp_server.tools.search_vectors import search_vectors
from backend.retrieval.merge_rank import merge_rank
from backend.retrieval.provenance import build_provenance
from backend.storage.neo4j_client import Neo4jStorageClient
from backend.storage.qdrant_client import QdrantStorageClient

logger = logging.getLogger(__name__)


_QUERY_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "did", "do", "does",
    "for", "from", "had", "has", "have", "how", "in", "is", "it", "of", "on",
    "or", "that", "the", "to", "was", "were", "what", "when", "where",
    "which", "who", "why", "with",
}


def _score_ephemeral_graph_row(row: dict, norm_q: str, query_tokens: set[str]) -> int:
    candidate_name = row.get("name", "")
    if not candidate_name:
        return 0
    surface_forms = [candidate_name, *(row.get("aliases") or [])]
    acro = row.get("acronym_key")
    if acro:
        surface_forms.append(str(acro))
    best_score = 0
    for sf in surface_forms:
        norm_sf = normalize_name(str(sf))
        if not norm_sf:
            continue
        if norm_sf in norm_q:
            best_score = max(best_score, 10 + len(norm_sf.split()))
        sf_tokens = {
            t for t in norm_sf.split() if len(t) >= 2 and t not in _QUERY_STOP_WORDS
        }
        overlap = len(query_tokens.intersection(sf_tokens))
        if overlap > 0:
            best_score = max(best_score, overlap)
    return best_score


def _fallback_ephemeral_graph_hits(query: str, ephemeral_tenant_id: str, config) -> list:
    neo4j_client = Neo4jStorageClient.from_config(config)
    g_hits: list = []
    try:
        rows = neo4j_client.execute_read(
            """
            MATCH (n)
            WHERE n.tenant_id = $tenant_id AND n.name IS NOT NULL AND NOT n:Chunk
            RETURN DISTINCT n.name AS name,
                            coalesce(n.aliases, []) AS aliases,
                            n.acronym_key AS acronym_key
            """,
            {"tenant_id": ephemeral_tenant_id},
        )
        norm_q = normalize_name(query)
        query_tokens = {
            t for t in norm_q.split() if len(t) >= 2 and t not in _QUERY_STOP_WORDS
        }
        scored = [
            (score, row.get("name", ""))
            for row in rows
            if (score := _score_ephemeral_graph_row(row, norm_q, query_tokens)) > 0
        ]
        scored.sort(key=lambda item: item[0], reverse=True)
        for _, ent in scored[:3]:
            g_hits.extend(
                query_graph(
                    entity_name=ent,
                    max_hops=config.default_max_hops,
                    tenant_id=ephemeral_tenant_id,
                )
            )
    finally:
        neo4j_client.close()
    return g_hits


def mcp_ephemeral_web_rag(
    query: str,
    tenant_id: str,
    max_results: int = 3,
    urls: list[str] | None = None,
    tool_settings: dict | None = None,
) -> dict:
    """
    Performs ephemeral web RAG by searching the web, dynamically ingesting the top
    results into an ephemeral sandboxed Hybrid RAG database, and returning the mathematically
    ranked RRF results using `merge_rank`.
    """
    tool_settings = tool_settings or {}
    web_settings = tool_settings.get("web_search") or {}

    logger.info(
        f"Ephemeral Web RAG triggered for query: '{query}' on original tenant: {tenant_id}"
    )

    # 1. Generate Ephemeral Namespace
    ephemeral_tenant_id = f"ephemeral_res_{uuid.uuid4().hex[:8]}"
    logger.info(f"Created ephemeral namespace: {ephemeral_tenant_id}")

    # 2. Search the web (if urls not provided)
    if not urls:
        optimized_q = optimize_search_query(query)
        search_q = inject_temporal_context(optimized_q if optimized_q else query)
        provider = get_search_provider(web_settings)
        outcome = provider.search_outcome(
            search_q, language="en", max_results=max_results, web_settings=web_settings
        )

        if outcome.status in {"missing_key", "degraded", "failed"}:
            detail = f"Web search {outcome.status} ({outcome.error_code or outcome.provider})."
            logger.warning(
                "Ephemeral web RAG search %s (%s): %s",
                outcome.status,
                outcome.provider,
                detail,
            )
            return {
                "error": detail,
                "status": outcome.status,
                "provider": outcome.provider,
                "error_code": outcome.error_code,
                "query": query,
                "results": [],
            }

        raw_results = outcome.results
        if not raw_results:
            logger.warning(f"No results found for query: {query}")
            return {
                "error": "No search results found.",
                "status": outcome.status,
                "provider": outcome.provider,
                "query": query,
                "results": [],
            }

        urls = [res.get("url") for res in raw_results if res.get("url")]

    if not urls:
        return {
            "error": "No valid URLs found to ingest.",
            "query": query,
            "results": [],
        }

    logger.info(
        f"Deep Research found {len(urls)} URLs. Ingesting concurrently into {ephemeral_tenant_id}..."
    )

    config = get_config()

    # Clone schema to ephemeral tenant
    if not config.redis_url.startswith("memory://"):
        try:
            r = redis.Redis.from_url(config.redis_url)
            schema_data = r.get(f"tenant:{tenant_id}:schema")
            if schema_data is not None:
                r.set(f"tenant:{ephemeral_tenant_id}:schema", schema_data)  # type: ignore[arg-type]
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
            logger.warning(f"Could not clone schema for ephemeral tenant: {e}")

    ingestion_results: list[dict] = []

    try:
        # 3. Concurrently Ingest URLs with RobotsGate pacing
        def _ingest_url(url: str):
            logger.info(f"Ingesting URL: {url}")
            if not RobotsGate.check_and_wait(url, timeout=3.0):
                logger.warning(f"Deep Research skipped disallowed URL: {url}")
                return {
                    "status": "skipped",
                    "error": "Disallowed by robots.txt",
                    "url": url,
                }

            return mcp_ingest_document(
                tenant_id=ephemeral_tenant_id,
                url=url,
                fast_extraction=True,  # Force fast extraction for speed during on-the-fly search
                language="en",
                wait_for_completion=True,
            )

        with ThreadPoolExecutor(max_workers=max_results) as executor:
            ingestion_results.extend(executor.map(_ingest_url, urls))

        logger.info(
            f"Deep Research ingestion complete in {ephemeral_tenant_id}. Running merge_rank..."
        )

        # 4. Perform Hybrid RAG Retrieval (merge_rank)

        # Perform standard vector search
        v_hits = search_vectors(
            query_text=query,
            limit=config.default_search_limit,
            tenant_id=ephemeral_tenant_id,
        )

        # Retrieve graph context: try exact query first, then fall back to entity anchors matching query tokens
        g_hits = query_graph(
            entity_name=query,
            max_hops=config.default_max_hops,
            tenant_id=ephemeral_tenant_id,
        )
        if not g_hits:
            try:
                g_hits = _fallback_ephemeral_graph_hits(
                    query, ephemeral_tenant_id, config
                )
            except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
                logger.warning(
                    f"Error resolving entity anchors for ephemeral graph query: {e}"
                )

        # Fuse results using Reciprocal Rank Fusion
        results = merge_rank(
            v_hits,
            g_hits,
            limit=config.default_search_limit,
            query_text=query,
        )

        dict_results = [dataclasses.asdict(r) for r in results]
        for dict_result in dict_results:
            dict_result["provenance"] = build_provenance(dict_result)

        return {
            "query": query,
            "urls_ingested": urls,
            "ingestion_statuses": [
                res.get("status") or res.get("error") for res in ingestion_results
            ],
            "results": dict_results,
        }

    finally:
        # 5. Aggressive Cleanup (Zero Data Pollution)
        logger.info(
            f"Deep Research complete. Wiping ephemeral tenant: {ephemeral_tenant_id}"
        )

        try:
            # Delete Neo4j nodes
            neo4j_client = Neo4jStorageClient.from_config(config)
            neo4j_client.execute_write(
                "MATCH (n) WHERE n.tenant_id = $tenant_id DETACH DELETE n",
                {"tenant_id": ephemeral_tenant_id},
            )
            neo4j_client.close()

            # Delete Qdrant vectors
            qdrant_client = QdrantStorageClient.from_config(config)
            qdrant_client.delete_tenant(
                config.qdrant_collection_name, ephemeral_tenant_id
            )

            # Delete Redis schema
            r.delete(f"tenant:{ephemeral_tenant_id}:schema")

            logger.info(f"Successfully wiped ephemeral tenant: {ephemeral_tenant_id}")
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
            logger.error(f"Failed to wipe ephemeral tenant {ephemeral_tenant_id}: {e}")
            import sentry_sdk

            sentry_sdk.capture_exception(e)
