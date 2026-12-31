import logging
from dataclasses import dataclass
from typing import Any

from backend.storage.neo4j_client import Neo4jStorageClient

logger = logging.getLogger(__name__)


@dataclass
class IngestionPayload:
    entities: list[dict[str, Any]]
    relations: list[dict[str, str]]
    qdrant_point_ids: dict[str, str] | list[tuple[str, str]]
    source: str | None = None


from backend.ingestion.entity_resolution import (  # noqa: E402
    acronym_candidates,
    canonicalize_entities,
    is_extractable_entity,
    normalize_name,
)


def _alias_matches_chunk(
    norm_alias: str, chunk_text_norm: str, chunk_tokens: set[str]
) -> bool:
    """Checks if a normalized alias appears as a whole token or exact phrase within a chunk."""
    if not norm_alias or not chunk_text_norm:
        return False
    if " " in norm_alias:
        return f" {norm_alias} " in f" {chunk_text_norm} "
    return norm_alias in chunk_tokens


def _create_unlinked_chunks(
    neo4j_client: Neo4jStorageClient,
    unlinked_point_ids: list[str],
    tenant_id: str,
) -> dict[str, str]:
    chunk_nodes: dict[str, str] = {}
    for i, qdrant_id in enumerate(unlinked_point_ids):
        node_id = neo4j_client.upsert_entity(
            label="Chunk",
            tenant_id=tenant_id,
            name=f"UnlinkedChunk_{qdrant_id[:8]}",
            aliases=[],
            properties={},
            qdrant_point_ids=[qdrant_id],
        )
        chunk_nodes[qdrant_id] = node_id
    return chunk_nodes


def _match_entity_to_chunks(
    entity: dict[str, Any],
    norm_chunks: list[tuple[str, set[str], str]],
    all_point_ids: set[str],
) -> list[str]:
    """Matches an entity to corresponding chunk point IDs using extraction provenance, aliases, and acronyms."""
    name = entity.get("name", "")
    matched: list[str] = []

    # 1. Direct provenance from chunk-level extraction
    source_pids = entity.get("source_point_ids") or []
    valid_source_pids = [pid for pid in source_pids if pid in all_point_ids]
    if valid_source_pids:
        # Provenance lock: when exact chunk provenance exists, return immediately
        # to prevent runaway multi-chunk false attribution across entire books.
        return list(dict.fromkeys(valid_source_pids))

    # 2. Exact word boundary / phrase matching on normalized aliases
    aliases = list({name} | set(entity.get("aliases", [])))
    norm_aliases = [
        normalize_name(a)
        for a in aliases
        if normalize_name(a) and (len(normalize_name(a)) >= 3 or a.isupper())
    ]

    for chunk_text_norm, chunk_tokens, point_id in norm_chunks:
        if point_id not in matched and any(
            _alias_matches_chunk(norm_a, chunk_text_norm, chunk_tokens)
            for norm_a in norm_aliases
        ):
            matched.append(point_id)

    # 3. Content-token and acronym matching fallback
    if not matched:
        norm_n = normalize_name(name)
        name_tokens = {w for w in norm_n.split() if len(w) >= 3}
        acrs = {a.lower() for a in acronym_candidates(norm_n)}
        match_candidates = name_tokens | acrs
        if match_candidates:
            for chunk_text_norm, chunk_tokens, point_id in norm_chunks:
                if match_candidates & chunk_tokens:
                    matched.append(point_id)

    # 4. Fallback only for single-chunk documents; multi-chunk documents avoid false attribution
    if not matched:
        if len(all_point_ids) == 1:
            matched.append(next(iter(all_point_ids)))
        elif len(all_point_ids) > 1:
            logger.debug(
                "Entity '%s' could not be resolved to a specific chunk in multi-chunk document; leaving unlinked to preserve citation precision.",
                name,
            )

    return list(dict.fromkeys(matched))


def write_to_graph(
    neo4j_client: Neo4jStorageClient,
    payload: IngestionPayload,
    tenant_id: str,
) -> tuple[dict[str, str], dict[str, list[str]], dict[str, list[str]]]:
    """
    Write entities and relations to Neo4j, linking to Qdrant point IDs.
    Returns a tuple of (entity_name_to_node_id, qdrant_id_to_neo4j_ids, qdrant_id_to_entity_names).
    """
    entity_name_to_node_id: dict[str, str] = {}
    qdrant_id_to_neo4j_ids: dict[str, list[str]] = {}
    qdrant_id_to_entity_names: dict[str, list[str]] = {}

    if not payload.qdrant_point_ids:
        raise ValueError("Must provide at least one qdrant_point_id to link nodes.")

    if isinstance(payload.qdrant_point_ids, dict):
        chunk_items = list(payload.qdrant_point_ids.items())
        all_point_ids = set(payload.qdrant_point_ids.values())
    else:
        chunk_items = list(payload.qdrant_point_ids)
        all_point_ids = {pid for _, pid in chunk_items}

    linked_qdrant_ids = set()

    # Pre-normalize chunk texts and tokens once to avoid quadratic repeated regexes across all entities
    norm_chunks = [
        (
            normalize_name(chunk_text),
            set(normalize_name(chunk_text).split()),
            point_id,
        )
        for chunk_text, point_id in chunk_items
    ]

    # WP3 pre-filter: noisy extracted entities (bare percentages,
    # currency fragments, stop-phrases, OCR fragments) never reach
    # Neo4j, and surname-only variants are canonicalized into their
    # full-name entity first. Relations naming a filtered entity are
    # dropped with it (their endpoint lookup below simply misses).
    # Chunk nodes are unaffected: every Qdrant point still gets its
    # Neo4j Chunk node via the unlinked-chunk pass below.
    clean_entities = canonicalize_entities(
        [e for e in payload.entities if is_extractable_entity(e.get("name", ""))]
    )
    for entity in clean_entities:
        name = entity["name"]
        aliases = list({name} | set(entity.get("aliases", [])))
        matched_point_ids = _match_entity_to_chunks(entity, norm_chunks, all_point_ids)
        linked_qdrant_ids.update(matched_point_ids)

        node_id = neo4j_client.upsert_entity(
            label=entity["type"],
            tenant_id=tenant_id,
            name=name,
            aliases=aliases,
            properties=entity.get("properties", {}),
            qdrant_point_ids=matched_point_ids,
        )

        entity_name_to_node_id[name] = node_id

        for pid in matched_point_ids:
            if pid not in qdrant_id_to_neo4j_ids:
                qdrant_id_to_neo4j_ids[pid] = []
            qdrant_id_to_neo4j_ids[pid].append(node_id)
            if pid not in qdrant_id_to_entity_names:
                qdrant_id_to_entity_names[pid] = []
            if name not in qdrant_id_to_entity_names[pid]:
                qdrant_id_to_entity_names[pid].append(name)

    # Ensure every Qdrant point is stored in Neo4j (critical link requirement)
    unlinked = list(all_point_ids - linked_qdrant_ids)
    if unlinked:
        unlinked_nodes = _create_unlinked_chunks(neo4j_client, unlinked, tenant_id)
        for pid, nid in unlinked_nodes.items():
            if pid not in qdrant_id_to_neo4j_ids:
                qdrant_id_to_neo4j_ids[pid] = []
            qdrant_id_to_neo4j_ids[pid].append(nid)

    for relation in payload.relations:
        from_node_id = entity_name_to_node_id.get(relation["from_entity"])
        to_node_id = entity_name_to_node_id.get(relation["to_entity"])

        if from_node_id and to_node_id:
            rel_props = {"tenant_id": tenant_id}
            if payload.source:
                rel_props["source"] = payload.source
            neo4j_client.upsert_relationship(
                from_id=from_node_id,
                to_id=to_node_id,
                rel_type=relation["type"],
                properties=rel_props,
            )

    return entity_name_to_node_id, qdrant_id_to_neo4j_ids, qdrant_id_to_entity_names


_STRUCTURAL_KEY_FIELDS = frozenset({"code_key", "dbt_key"})


def structural_key(tenant_id: str, label: str, identifier: str) -> str:
    """Build a tenant-scoped composite key for a structural graph node."""
    return f"{tenant_id}::{label}::{identifier}"


def upsert_structural_node(
    client: Any,
    *,
    label: str,
    allowed_labels: tuple[str, ...],
    key_field: str,
    key_value: str,
    properties: dict[str, Any],
) -> None:
    """MERGE a structural (non-chunk) node into Neo4j with whitelisted label."""
    if label not in allowed_labels:
        raise ValueError(f"Unsupported structural node label: {label}")
    if key_field not in _STRUCTURAL_KEY_FIELDS:
        raise ValueError(f"Unsupported structural key field: {key_field}")
    query = f"""
    MERGE (n:{label} {{{key_field}: ${key_field}}})
    SET n += $properties
    """
    props = dict(properties)
    props[key_field] = key_value
    client.execute_write(query, {key_field: key_value, "properties": props})


def upsert_structural_edge(
    client: Any,
    *,
    edge_type: str,
    allowed_edge_types: tuple[str, ...],
    key_field: str,
    from_key: str,
    to_key: str,
    tenant_id: str,
) -> None:
    """MERGE a directed relationship between two structural Neo4j nodes."""
    if edge_type not in allowed_edge_types:
        raise ValueError(f"Unsupported structural edge type: {edge_type}")
    if key_field not in _STRUCTURAL_KEY_FIELDS:
        raise ValueError(f"Unsupported structural key field: {key_field}")
    query = f"""
    MATCH (a {{{key_field}: $from_key}})
    MATCH (b {{{key_field}: $to_key}})
    MERGE (a)-[r:{edge_type}]->(b)
    SET r.tenant_id = $tenant_id
    """
    client.execute_write(
        query,
        {"from_key": from_key, "to_key": to_key, "tenant_id": tenant_id},
    )


def upsert_structural_nodes_batch(
    client: Any,
    *,
    label: str,
    allowed_labels: tuple[str, ...],
    key_field: str,
    rows: list[dict[str, Any]],
    chunk_size: int = 500,
) -> None:
    """Batch-MERGE structural nodes of one whitelisted label via UNWIND."""
    if label not in allowed_labels:
        raise ValueError(f"Unsupported structural node label: {label}")
    if key_field not in _STRUCTURAL_KEY_FIELDS:
        raise ValueError(f"Unsupported structural key field: {key_field}")
    if not rows:
        return
    query = f"""
    UNWIND $rows AS row
    MERGE (n:{label} {{{key_field}: row.key}})
    SET n += row.properties
    """
    for i in range(0, len(rows), chunk_size):
        client.execute_write(query, {"rows": rows[i : i + chunk_size]})


_ENSURED_STRUCTURAL_INDEXES: set[tuple[int, str, str]] = set()


def ensure_structural_indexes(
    client: Any,
    *,
    labels: tuple[str, ...],
    allowed_labels: tuple[str, ...],
    key_field: str,
) -> None:
    """Create idempotent range indexes on ``(label, key_field)`` for batch MATCH/MERGE."""
    if key_field not in _STRUCTURAL_KEY_FIELDS:
        raise ValueError(f"Unsupported structural key field: {key_field}")
    for label in labels:
        if label not in allowed_labels:
            raise ValueError(f"Unsupported structural node label: {label}")
    driver = getattr(client, "driver", None)
    if driver is None:
        return
    missing = [
        label
        for label in labels
        if (id(driver), label, key_field) not in _ENSURED_STRUCTURAL_INDEXES
    ]
    if not missing:
        return
    with driver.session() as session:
        for label in missing:
            session.run(
                f"CREATE INDEX IF NOT EXISTS FOR (n:{label}) ON (n.{key_field})"
            )
            _ENSURED_STRUCTURAL_INDEXES.add((id(driver), label, key_field))


def upsert_structural_edges_batch(
    client: Any,
    *,
    edge_type: str,
    allowed_edge_types: tuple[str, ...],
    key_field: str,
    rows: list[dict[str, Any]],
    tenant_id: str,
    chunk_size: int = 500,
    source_label: str | None = None,
    target_label: str | None = None,
    allowed_labels: tuple[str, ...] | None = None,
) -> None:
    """Batch-MERGE directed structural edges of one whitelisted type via UNWIND."""
    if edge_type not in allowed_edge_types:
        raise ValueError(f"Unsupported structural edge type: {edge_type}")
    if key_field not in _STRUCTURAL_KEY_FIELDS:
        raise ValueError(f"Unsupported structural key field: {key_field}")
    if source_label is not None or target_label is not None:
        if not source_label or not target_label or allowed_labels is None:
            raise ValueError("source_label, target_label, and allowed_labels must be provided together")
        if source_label not in allowed_labels or target_label not in allowed_labels:
            raise ValueError(f"Unsupported structural node label: {source_label}/{target_label}")
        src_clause = f":{source_label}"
        dst_clause = f":{target_label}"
    else:
        src_clause = ""
        dst_clause = ""
    if not rows:
        return
    query = f"""
    UNWIND $rows AS row
    MATCH (a{src_clause} {{{key_field}: row.from_key}})
    MATCH (b{dst_clause} {{{key_field}: row.to_key}})
    MERGE (a)-[r:{edge_type}]->(b)
    SET r.tenant_id = $tenant_id
    """
    for i in range(0, len(rows), chunk_size):
        client.execute_write(
            query, {"rows": rows[i : i + chunk_size], "tenant_id": tenant_id}
        )
