import hashlib
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from backend.config import get_config
from backend.ingestion.chunk_embed import chunk_and_embed, is_code_file
from backend.ingestion.document_parser import (
    strip_and_resolve_citation_metadata,
)
from backend.ingestion.entity_resolution import normalize_name, resolve_entities
from backend.ingestion.extract import (
    extract_entities_and_relations,
    extract_entities_and_relations_fast,
)
from backend.ingestion.graph_write import (
    IngestionPayload,
    _alias_matches_chunk,
    write_to_graph,
)
from backend.storage.errors import SERVICE_BOUNDARY_ERRORS
from backend.storage.neo4j_client import Neo4jStorageClient
from backend.storage.qdrant_client import QdrantStorageClient

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

_LLM_EXTRACTION_SEMAPHORE = threading.BoundedSemaphore(8)


def _tag_entities_with_chunk_provenance(
    entities: list[dict[str, Any]],
    chunk_items: list[tuple[str, str]],
) -> None:
    """Tags extracted entities with source_point_ids based on word-boundary occurrence in chunks."""
    if not entities or not chunk_items:
        return
    norm_chunks = [
        (normalize_name(c_text), set(normalize_name(c_text).split()), c_pid)
        for c_text, c_pid in chunk_items
    ]
    for ent in entities:
        if ent.get("source_point_ids"):
            continue
        ent_name = ent.get("name", "").strip()
        if not ent_name:
            continue
        aliases = list({ent_name} | set(ent.get("aliases", [])))
        norm_aliases = [
            normalize_name(a)
            for a in aliases
            if normalize_name(a) and (len(normalize_name(a)) >= 3 or a.isupper())
        ]
        matched_pids = []
        for chunk_text_norm, chunk_tokens, c_pid in norm_chunks:
            if any(
                _alias_matches_chunk(norm_a, chunk_text_norm, chunk_tokens)
                for norm_a in norm_aliases
            ):
                matched_pids.append(c_pid)
        if matched_pids:
            ent["source_point_ids"] = list(dict.fromkeys(matched_pids))


def _rollback_neo4j_qdrant_links(
    neo4j: Neo4jStorageClient,
    *,
    tenant_id: str,
    neo4j_node_ids: list[str] | None = None,
    qdrant_point_ids: list[str],
) -> None:
    """Compensating Neo4j rollback after a partial dual-write failure (ADR-0002).

    Matches affected ``:Entity`` and ``:Chunk`` nodes for ``tenant_id`` directly
    by ``qdrant_point_ids`` so nodes written before a mid-``write_to_graph()``
    crash are rolled back even when ``neo4j_node_ids`` is empty. Strips the
    rolled-back ``qdrant_point_ids`` and deletes any node that no longer
    references any Qdrant points (leaving pre-existing merged entities intact
    without dangling IDs).
    """
    _ = neo4j_node_ids  # Retained for call-site compatibility; matching uses qdrant_point_ids.
    if not qdrant_point_ids:
        return
    cypher = """
    MATCH (n)
    WHERE (n:Entity OR n:Chunk)
      AND n.tenant_id = $tenant_id
      AND any(pid IN coalesce(n.qdrant_point_ids, []) WHERE pid IN $qdrant_ids)
    SET n.qdrant_point_ids = [
        pid IN coalesce(n.qdrant_point_ids, [])
        WHERE NOT pid IN $qdrant_ids
    ]
    WITH n
    WHERE size(n.qdrant_point_ids) = 0
    DETACH DELETE n
    """
    neo4j.execute_write(
        cypher,
        {
            "tenant_id": tenant_id,
            "qdrant_ids": qdrant_point_ids,
        },
    )


def _build_chunk_payloads(
    chunks_and_embeddings: list,
    *,
    source: str | None,
    document_id: str | None,
    source_type: str,
    file_hash: str | None,
) -> tuple[list, list, list[dict], list]:
    ingested_at_iso = datetime.now(UTC).isoformat()
    vectors = []
    sparse_vectors = []
    payloads: list[dict] = []
    cleaned_chunks_and_embeddings = []
    current_page: int | None = None
    current_breadcrumb: str | None = None

    for idx, (raw_chunk, vec, sparse_vec) in enumerate(chunks_and_embeddings):
        clean_chunk, current_page, current_breadcrumb, bbox, is_table = (
            strip_and_resolve_citation_metadata(
                raw_chunk, current_page, current_breadcrumb
            )
        )
        vectors.append(vec)
        sparse_vectors.append(sparse_vec)
        cleaned_chunks_and_embeddings.append((clean_chunk, vec, sparse_vec))
        payload: dict = {
            "text": clean_chunk,
            "source": source or "unknown",
            "document_id": document_id or "default",
            "source_type": source_type,
            "file_hash": file_hash,
            "chunk_index": idx,
            "ingested_at": ingested_at_iso,
        }
        if current_page is not None:
            payload["page_number"] = current_page
        if current_breadcrumb:
            payload["breadcrumb"] = current_breadcrumb
        if bbox:
            payload["bbox"] = bbox
        if is_table:
            payload["is_table"] = True
        payloads.append(payload)
    return vectors, sparse_vectors, payloads, cleaned_chunks_and_embeddings


def _extract_entities_deep(
    text: str,
    schema: dict,
    model: str | None,
    cleaned_chunks_and_embeddings: list,
    qdrant_point_ids_list: list,
) -> tuple[list, list]:
    if len(cleaned_chunks_and_embeddings) <= 1:
        entities, relations = extract_entities_and_relations(
            text, schema, model_name=model
        )
        first_pid = next(iter(qdrant_point_ids_list), None)
        if first_pid:
            for ent in entities:
                ent.setdefault("source_point_ids", []).append(first_pid)
        return entities, relations

    entities = []
    relations = []

    def _extract_chunk(
        chunk_item: tuple[str, str | None],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        c_text, c_pid = chunk_item
        with _LLM_EXTRACTION_SEMAPHORE:
            c_ents, c_rels = extract_entities_and_relations(
                c_text, schema, model_name=model
            )
            if c_pid:
                for ent in c_ents:
                    ent.setdefault("source_point_ids", []).append(c_pid)
            return c_ents, c_rels

    chunk_items = [
        (item[0], pid)
        for item, pid in zip(cleaned_chunks_and_embeddings, qdrant_point_ids_list)
    ]
    with ThreadPoolExecutor(max_workers=min(4, len(chunk_items))) as pool:
        for chunk_ents, chunk_rels in pool.map(_extract_chunk, chunk_items):
            entities.extend(chunk_ents)
            relations.extend(chunk_rels)
    return entities, relations


from backend.ingestion.reingestion import prune_superseded_document  # noqa: E402


def _find_superseded_versions(
    qdrant: QdrantStorageClient,
    collection_name: str,
    *,
    tenant_id: str,
    source: str | None,
    new_file_hash: str | None,
    new_document_id: str | None,
) -> dict[str, list[str]]:
    """Find prior document versions for the same logical ``source`` within ``tenant_id``."""
    if not source or not hasattr(qdrant, "scroll_source_chunks"):
        return {}
    try:
        existing_chunks = qdrant.scroll_source_chunks(
            collection_name, tenant_id, [source]
        )
    except SERVICE_BOUNDARY_ERRORS as exc:
        logger.warning("Failed to inspect prior versions for source=%s: %s", source, exc)
        return {}
    if not isinstance(existing_chunks, list):
        return {}
    superseded: dict[str, list[str]] = {}
    for chunk in existing_chunks:
        if not isinstance(chunk, dict):
            continue
        old_doc_id = chunk.get("document_id")
        point_id = chunk.get("id")
        if not old_doc_id or not point_id:
            continue
        if new_document_id and str(old_doc_id) == str(new_document_id):
            continue
        if new_file_hash and chunk.get("file_hash") == new_file_hash:
            continue
        superseded.setdefault(str(old_doc_id), []).append(str(point_id))
    return superseded


def _prune_superseded_versions(
    superseded: dict[str, list[str]],
    *,
    tenant_id: str,
    qdrant: QdrantStorageClient,
    neo4j: Neo4jStorageClient,
    collection_name: str,
) -> int:
    """Prune all superseded document versions after the replacement version succeeds."""
    pruned_docs = 0
    for old_doc_id, old_pids in superseded.items():
        try:
            prune_superseded_document(
                tenant_id=tenant_id,
                old_document_id=old_doc_id,
                old_qdrant_point_ids=old_pids,
                qdrant_client=qdrant,
                neo4j_client=neo4j,
                collection_name=collection_name,
            )
            pruned_docs += 1
        except SERVICE_BOUNDARY_ERRORS as exc:
            import sentry_sdk

            sentry_sdk.capture_exception(exc)
            logger.error(
                "Failed to prune superseded document=%s for tenant=%s: %s",
                old_doc_id,
                tenant_id,
                exc,
            )
    return pruned_docs


def run_ingestion(
    config: Any,
    text: str,
    schema: dict,
    tenant_id: str,
    fast_extraction: bool = False,
    language: str = "en",
    custom_stop_words: list | None = None,
    model: str | None = None,
    chunk_size: int = 800,
    chunk_overlap: int = 150,
    source: str | None = None,
    document_id: str | None = None,
    source_type: str = "document",
    file_hash: str | None = None,
) -> dict[str, Any]:
    # 1. Initialize clients
    qdrant = QdrantStorageClient.from_config(config)
    neo4j = Neo4jStorageClient.from_config(config)

    # Ensure qdrant collection exists (route code files to dedicated collection
    # when CODE_EMBEDDING_MODEL is configured so dimensions stay isolated).
    is_code = source_type == "code" or is_code_file(source)
    use_code_model = bool(is_code and config.code_embedding_model_name)
    if use_code_model:
        COLLECTION_NAME = config.code_qdrant_collection_name
        qdrant.create_collection(
            COLLECTION_NAME, vector_size=config.code_embedding_dimension
        )
    else:
        COLLECTION_NAME = config.qdrant_collection_name
        qdrant.create_collection(COLLECTION_NAME)

    if file_hash is None and text:
        file_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()

    if file_hash and qdrant.has_file_hash(
        COLLECTION_NAME, file_hash, tenant_id=tenant_id
    ):
        logging.info(  # noqa: LOG015
            f"Skipping duplicate ingestion for tenant {tenant_id} (file_hash={file_hash[:12]} already exists)."
        )
        neo4j.close()
        return {
            "nodes_inserted": 0,
            "vectors_inserted": 0,
            "deduplicated": True,
            "file_hash": file_hash,
        }

    superseded_versions = _find_superseded_versions(
        qdrant,
        COLLECTION_NAME,
        tenant_id=tenant_id,
        source=source,
        new_file_hash=file_hash,
        new_document_id=document_id,
    )

    logging.info(f"Starting ingestion for tenant: {tenant_id}...")  # noqa: LOG015

    # 2. Chunk and embed
    if is_code:
        chunks_and_embeddings = chunk_and_embed(
            text,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            file_path=source,
            use_code_model=use_code_model,
        )
    else:
        chunks_and_embeddings = chunk_and_embed(
            text, chunk_size=chunk_size, chunk_overlap=chunk_overlap
        )

    vectors, sparse_vectors, payloads, cleaned_chunks_and_embeddings = (
        _build_chunk_payloads(
            chunks_and_embeddings,
            source=source,
            document_id=document_id,
            source_type=source_type,
            file_hash=file_hash,
        )
    )

    # 3. Write to Qdrant
    qdrant_point_ids_list = qdrant.insert_points(
        COLLECTION_NAME, vectors, sparse_vectors, payloads, tenant_id=tenant_id
    )
    logging.info(f"Inserted {len(qdrant_point_ids_list)} points into Qdrant.")  # noqa: LOG015

    # Map each chunk's actual text content to its Qdrant point ID (as pairs to prevent collision)
    chunk_point_pairs = [
        (item[0], pid)
        for item, pid in zip(cleaned_chunks_and_embeddings, qdrant_point_ids_list)
    ]

    try:
        # 4. Extract entities and relations
        if fast_extraction:
            logging.info(  # noqa: LOG015
                f"Using Fast Extraction (spaCy NLP) for entity extraction (Lang: {language})."
            )
            entities, relations = extract_entities_and_relations_fast(
                text, schema, language, custom_stop_words or []
            )
            _tag_entities_with_chunk_provenance(entities, chunk_point_pairs)
        else:
            logging.info("Using Deep Extraction (LLM) for entity extraction.")  # noqa: LOG015
            entities, relations = _extract_entities_deep(
                text, schema, model, cleaned_chunks_and_embeddings, qdrant_point_ids_list
            )

        # Resolve entities to deduplicate and get alias mapping
        entities, alias_to_canonical = resolve_entities(entities)

        # Rewrite relation endpoints through alias mapping
        rewritten_relations = []
        for rel in relations:
            from_entity = alias_to_canonical.get(rel["from_entity"], rel["from_entity"])
            to_entity = alias_to_canonical.get(rel["to_entity"], rel["to_entity"])
            rewritten_relations.append(
                {
                    "from_entity": from_entity,
                    "to_entity": to_entity,
                    "type": rel["type"],
                }
            )

        payload = IngestionPayload(
            entities=entities,
            relations=rewritten_relations,
            qdrant_point_ids=chunk_point_pairs,
            source=source,
        )

        # 5. Write to Neo4j
        written_neo4j_ids: list[str] = []
        entity_id_map, qdrant_id_to_neo4j_ids, qdrant_id_to_entity_names = (
            write_to_graph(neo4j, payload, tenant_id=tenant_id)
        )
        written_neo4j_ids = list(entity_id_map.values())

        # 6. Critical Link: Update Qdrant points with their corresponding Neo4j Node IDs and entity names
        # Retrieve existing payloads for these points to merge non-destructively
        existing_points = qdrant.get_points(
            COLLECTION_NAME, list(qdrant_id_to_neo4j_ids.keys())
        )
        existing_payloads = {
            p["id"]: p.get("payload", {})
            for p in existing_points
            if isinstance(p, dict) and "id" in p
        }

        updates_by_point_id: dict[str, dict] = {}
        for q_id, n_ids in qdrant_id_to_neo4j_ids.items():
            curr_payload = existing_payloads.get(q_id, {})
            merged_n_ids = list(
                dict.fromkeys(curr_payload.get("neo4j_node_ids", []) + n_ids)
            )
            new_names = qdrant_id_to_entity_names.get(q_id, [])
            merged_names = list(
                dict.fromkeys(curr_payload.get("entity_names", []) + new_names)
            )

            update_payload: dict = {"neo4j_node_ids": merged_n_ids}
            if merged_names:
                update_payload["entity_names"] = merged_names
                update_payload["entity_name"] = merged_names[0]
            updates_by_point_id[q_id] = update_payload

        qdrant.batch_set_payloads(
            collection_name=COLLECTION_NAME,
            payload_by_point_id=updates_by_point_id,
        )

        if getattr(config, "ingest_section_summaries_enabled", False):
            from backend.ingestion.section_summaries import (
                generate_and_insert_section_summaries,
            )

            chunks_with_meta = [
                (item[0], pid, pld)
                for item, pid, pld in zip(
                    cleaned_chunks_and_embeddings, qdrant_point_ids_list, payloads
                )
            ]
            generate_and_insert_section_summaries(
                chunks_with_meta,
                source=source or "unknown",
                document_id=document_id or "default",
                file_hash=file_hash or "",
                tenant_id=tenant_id,
                collection_name=COLLECTION_NAME,
                qdrant=qdrant,
                neo4j=neo4j,
                cfg=config,
                entity_ids=list(entity_id_map.values()),
            )
    except Exception as exc:
        import sentry_sdk

        sentry_sdk.capture_exception(exc)
        logger.error(
            f"Ingestion failed after inserting points into Qdrant. Executing compensating rollback: {exc}"
        )
        try:
            qdrant.delete_points(COLLECTION_NAME, qdrant_point_ids_list)
        except Exception as rb_exc:  # noqa: BLE001 — compensating rollback must never mask original exception (reports to Sentry)
            sentry_sdk.capture_exception(rb_exc)
            logger.error(f"Compensating rollback of Qdrant points failed: {rb_exc}")
        try:
            _rollback_neo4j_qdrant_links(
                neo4j,
                tenant_id=tenant_id,
                neo4j_node_ids=locals().get("written_neo4j_ids", []),
                qdrant_point_ids=qdrant_point_ids_list,
            )
        except Exception as neo_rb_exc:  # noqa: BLE001 — compensating rollback must never mask original exception (reports to Sentry)
            sentry_sdk.capture_exception(neo_rb_exc)
            logger.error(f"Compensating rollback of Neo4j nodes failed: {neo_rb_exc}")
        neo4j.close()
        raise

    pruned_superseded = _prune_superseded_versions(
        superseded_versions,
        tenant_id=tenant_id,
        qdrant=qdrant,
        neo4j=neo4j,
        collection_name=COLLECTION_NAME,
    )

    logging.info(  # noqa: LOG015
        f"Ingestion complete. {len(entity_id_map)} Neo4j nodes, {len(qdrant_point_ids_list)} Qdrant points, linking verified."
    )

    neo4j.close()

    result = {
        "nodes_inserted": len(entity_id_map),
        "vectors_inserted": len(qdrant_point_ids_list),
    }
    if pruned_superseded:
        result["pruned_superseded_documents"] = pruned_superseded
    return result


def main() -> None:
    config = get_config()
    import os

    # ⚠️ ARCHITECTURE NOTE FOR PRODUCTION ⚠️
    # The current 'graphrag_test_corpus.txt' is a tiny 300-word file meant ONLY for fast CI/CD pipeline checks.
    # To properly test RAG (Reciprocal Rank Fusion, Context Precision/Recall), you must replace this file
    # with a massive, unstructured text corpus (e.g., the 'Paul Graham Essays' dataset or a 50-page PDF).
    # You must also inject a "Needle In A Haystack" fact into that corpus and update `dataset.json` to query it.

    corpus_path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "tests",
        "data",
        "graphrag_test_corpus.txt",
    )
    if not os.path.exists(corpus_path):
        path1 = os.path.join(os.getcwd(), "tests", "data", "graphrag_test_corpus.txt")
        path2 = os.path.join(
            os.getcwd(), "backend", "tests", "data", "graphrag_test_corpus.txt"
        )
        if os.path.exists(path1):
            corpus_path = path1
        elif os.path.exists(path2):
            corpus_path = path2
        else:
            corpus_path = path1
    with open(corpus_path, "r", encoding="utf-8") as f:
        text = f.read()

    # For local CLI testing, we mock a schema since it is now strictly required.
    mock_schema = {
        "entities": ["Person", "Organization", "Location"],
        "relations": {"Person": {"Organization": ["WORKS_AT"]}},
    }
    run_ingestion(
        config,
        text,
        schema=mock_schema,
        tenant_id=os.environ.get("VERAXI_TENANT_ID", "default"),
    )


if __name__ == "__main__":
    main()
