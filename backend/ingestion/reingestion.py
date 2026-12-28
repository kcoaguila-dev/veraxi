"""Replace-on-change document re-ingestion pruning (ADR-0012).

After a modified version of a document is written under a new ``document_id``,
prunes the prior version's Qdrant chunks and removes any Neo4j nodes whose
``qdrant_point_ids`` become empty — strictly scoped by ``tenant_id`` with
parameterized Cypher.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReingestionPruneResult:
    tenant_id: str
    old_document_id: str
    deleted_qdrant_points: int
    pruned_neo4j_nodes: int


def prune_superseded_document(
    *,
    tenant_id: str,
    old_document_id: str,
    old_qdrant_point_ids: list[str],
    qdrant_client: Any,
    neo4j_client: Any,
    collection_name: str,
) -> ReingestionPruneResult:
    """Prune superseded document chunks from Qdrant and orphaned nodes from Neo4j."""
    deleted_points = qdrant_client.delete_by_document(
        collection_name, old_document_id, tenant_id=tenant_id
    )
    pruned_nodes = 0
    if old_qdrant_point_ids:
        # Remove the superseded point IDs from Neo4j nodes and detach-delete any
        # node whose remaining qdrant_point_ids list becomes empty.
        rows = neo4j_client.execute_query(
            "MATCH (n) "
            "WHERE n.tenant_id = $tenant_id "
            "  AND any(pid IN coalesce(n.qdrant_point_ids, []) WHERE pid IN $old_pids) "
            "SET n.qdrant_point_ids = "
            "  [pid IN coalesce(n.qdrant_point_ids, []) WHERE NOT pid IN $old_pids] "
            "WITH n WHERE size(n.qdrant_point_ids) = 0 "
            "DETACH DELETE n "
            "RETURN count(n) AS pruned",
            {"tenant_id": tenant_id, "old_pids": old_qdrant_point_ids},
        )
        if rows:
            pruned_nodes = int(rows[0].get("pruned") or 0)

    logger.info(
        "Pruned superseded document=%s tenant=%s: qdrant_points=%d neo4j_nodes=%d",
        old_document_id,
        tenant_id,
        deleted_points,
        pruned_nodes,
    )
    return ReingestionPruneResult(
        tenant_id=tenant_id,
        old_document_id=old_document_id,
        deleted_qdrant_points=int(deleted_points),
        pruned_neo4j_nodes=pruned_nodes,
    )
