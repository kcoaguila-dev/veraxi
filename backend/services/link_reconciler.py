"""Report-only Neo4j <-> Qdrant bidirectional link reconciler.

Pages through a tenant's Qdrant points and Neo4j nodes (parameterized Cypher
only) to detect:
  - ``orphan_points``: Qdrant points not referenced by any Neo4j node.
  - ``orphan_nodes``: Neo4j nodes with no live Qdrant point links.
  - ``dangling_refs``: Neo4j ``qdrant_point_ids`` entries pointing at missing
    Qdrant points.

Strictly read-only; repair is intentionally separated into a guarded workflow.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

import sentry_sdk

logger = logging.getLogger(__name__)


class StaleReconciliationReportError(ValueError):
    """Raised when repair is attempted using an expired reconciliation report."""


@dataclass(frozen=True)
class LinkRepairResult:
    """Result of a guarded Neo4j <-> Qdrant link repair run."""

    tenant_id: str
    dry_run: bool
    deleted_point_ids: list[str] = field(default_factory=list)
    deleted_node_ids: list[str] = field(default_factory=list)
    capped: bool = False


@dataclass(frozen=True)
class LinkReconciliationReport:
    """Structured drift report for one tenant's Neo4j <-> Qdrant links."""

    tenant_id: str
    qdrant_point_count: int
    neo4j_node_count: int
    orphan_point_count: int
    orphan_node_count: int
    dangling_ref_count: int
    orphan_points_sample: list[str] = field(default_factory=list)
    orphan_nodes_sample: list[str] = field(default_factory=list)
    dangling_refs_sample: list[dict[str, str]] = field(default_factory=list)
    generated_at: float = field(default_factory=time.time)

    @property
    def is_clean(self) -> bool:
        return (
            self.orphan_point_count == 0
            and self.orphan_node_count == 0
            and self.dangling_ref_count == 0
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "is_clean": self.is_clean,
            "qdrant_point_count": self.qdrant_point_count,
            "neo4j_node_count": self.neo4j_node_count,
            "orphan_point_count": self.orphan_point_count,
            "orphan_node_count": self.orphan_node_count,
            "dangling_ref_count": self.dangling_ref_count,
            "orphan_points_sample": self.orphan_points_sample,
            "orphan_nodes_sample": self.orphan_nodes_sample,
            "dangling_refs_sample": self.dangling_refs_sample,
        }


def _scroll_tenant_qdrant_point_ids(
    qdrant_client: Any,
    collection_name: str,
    *,
    tenant_id: str,
    page_size: int = 256,
) -> set[str]:
    """Return all Qdrant point IDs belonging to ``tenant_id``."""
    from qdrant_client.models import FieldCondition, Filter, MatchValue

    raw_client = getattr(qdrant_client, "client", qdrant_client)
    tenant_filter = Filter(
        must=[FieldCondition(key="tenant_id", match=MatchValue(value=tenant_id))]
    )
    point_ids: set[str] = set()
    offset: Any = None
    while True:
        records, next_offset = raw_client.scroll(
            collection_name=collection_name,
            scroll_filter=tenant_filter,
            limit=page_size,
            offset=offset,
            with_payload=False,
            with_vectors=False,
        )
        for rec in records:
            point_ids.add(str(rec.id))
        if next_offset is None or not records:
            break
        offset = next_offset
    return point_ids


def _query_tenant_neo4j_links(
    neo4j_client: Any,
    *,
    tenant_id: str,
) -> list[tuple[str, list[str]]]:
    """Return ``(node_id, qdrant_point_ids)`` rows for ``tenant_id``."""
    query = (
        "MATCH (n) "
        "WHERE n.tenant_id = $tenant_id "
        "RETURN elementId(n) AS node_id, "
        "coalesce(n.qdrant_point_ids, []) AS point_ids"
    )
    rows = neo4j_client.execute_query(query, {"tenant_id": tenant_id})
    links: list[tuple[str, list[str]]] = []
    for row in rows:
        node_id = str(row.get("node_id") or "")
        raw_pids = row.get("point_ids") or []
        pids = [str(pid) for pid in raw_pids if pid is not None and str(pid)]
        links.append((node_id, pids))
    return links


def reconcile_tenant_links(
    *,
    tenant_id: str,
    neo4j_client: Any,
    qdrant_client: Any,
    collection_name: str,
    sample_limit: int = 100,
) -> LinkReconciliationReport:
    """Compare Qdrant points and Neo4j node links for one tenant (report-only)."""
    qdrant_ids = _scroll_tenant_qdrant_point_ids(
        qdrant_client, collection_name, tenant_id=tenant_id
    )
    neo4j_links = _query_tenant_neo4j_links(neo4j_client, tenant_id=tenant_id)

    referenced_point_ids: set[str] = set()
    orphan_nodes: list[str] = []
    dangling_refs: list[dict[str, str]] = []

    for node_id, pids in neo4j_links:
        live_for_node = 0
        for pid in pids:
            referenced_point_ids.add(pid)
            if pid in qdrant_ids:
                live_for_node += 1
            else:
                dangling_refs.append({"node_id": node_id, "point_id": pid})
        if live_for_node == 0:
            orphan_nodes.append(node_id)

    orphan_points = sorted(qdrant_ids - referenced_point_ids)
    report = LinkReconciliationReport(
        tenant_id=tenant_id,
        qdrant_point_count=len(qdrant_ids),
        neo4j_node_count=len(neo4j_links),
        orphan_point_count=len(orphan_points),
        orphan_node_count=len(orphan_nodes),
        dangling_ref_count=len(dangling_refs),
        orphan_points_sample=orphan_points[:sample_limit],
        orphan_nodes_sample=orphan_nodes[:sample_limit],
        dangling_refs_sample=dangling_refs[:sample_limit],
    )

    if not report.is_clean:
        sentry_sdk.add_breadcrumb(
            category="integrity.links",
            message="Neo4j <-> Qdrant link drift detected",
            level="warning",
            data={
                "tenant_id": tenant_id,
                "orphan_points": report.orphan_point_count,
                "orphan_nodes": report.orphan_node_count,
                "dangling_refs": report.dangling_ref_count,
            },
        )
        logger.warning(
            "Link drift for tenant=%s: orphan_points=%d orphan_nodes=%d "
            "dangling_refs=%d",
            tenant_id,
            report.orphan_point_count,
            report.orphan_node_count,
            report.dangling_ref_count,
        )
    return report


def repair_tenant_links(
    report: LinkReconciliationReport,
    *,
    neo4j_client: Any,
    qdrant_client: Any,
    collection_name: str,
    dry_run: bool = True,
    max_deletions: int = 100,
    max_report_age_seconds: int = 900,
) -> LinkRepairResult:
    """Guarded repair for orphaned Qdrant points and Neo4j nodes.

    Requires a fresh ``LinkReconciliationReport`` (within
    ``max_report_age_seconds``), enforces a per-run ``max_deletions`` cap,
    defaults to ``dry_run=True``, and logs an audit line per deletion.
    """
    age = time.time() - report.generated_at
    if age > max_report_age_seconds:
        raise StaleReconciliationReportError(
            f"Reconciliation report for tenant={report.tenant_id} is {int(age)}s old "
            f"(max allowed: {max_report_age_seconds}s). Re-run report before repair."
        )

    cap = max(0, max_deletions)
    points_to_delete = list(report.orphan_points_sample[:cap])
    remaining = max(0, cap - len(points_to_delete))
    nodes_to_delete = list(report.orphan_nodes_sample[:remaining])
    total_orphans = report.orphan_point_count + report.orphan_node_count
    capped = total_orphans > (len(points_to_delete) + len(nodes_to_delete))

    if dry_run:
        return LinkRepairResult(
            tenant_id=report.tenant_id,
            dry_run=True,
            deleted_point_ids=points_to_delete,
            deleted_node_ids=nodes_to_delete,
            capped=capped,
        )

    if points_to_delete:
        raw_client = getattr(qdrant_client, "client", qdrant_client)
        raw_client.delete(
            collection_name=collection_name,
            points_selector=points_to_delete,
        )
        for pid in points_to_delete:
            logger.info(
                "AUDIT link_reconciler deleted orphan qdrant_point_id=%s tenant=%s",
                pid,
                report.tenant_id,
            )

    if nodes_to_delete:
        neo4j_client.execute_query(
            "MATCH (n) WHERE n.tenant_id = $tenant_id AND elementId(n) IN $node_ids "
            "DETACH DELETE n",
            {"tenant_id": report.tenant_id, "node_ids": nodes_to_delete},
        )
        for nid in nodes_to_delete:
            logger.info(
                "AUDIT link_reconciler deleted orphan neo4j_node_id=%s tenant=%s",
                nid,
                report.tenant_id,
            )

    return LinkRepairResult(
        tenant_id=report.tenant_id,
        dry_run=False,
        deleted_point_ids=points_to_delete,
        deleted_node_ids=nodes_to_delete,
        capped=capped,
    )
