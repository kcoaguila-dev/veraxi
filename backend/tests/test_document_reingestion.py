"""Tests for ADR-0012 replace-on-change document re-ingestion pruning."""

from __future__ import annotations

from backend.ingestion.reingestion import prune_superseded_document


class _FakeQdrant:
    def __init__(self, deleted: int) -> None:
        self._deleted = deleted
        self.calls: list[tuple[str, str, str]] = []

    def delete_by_document(
        self, collection_name: str, document_id: str, *, tenant_id: str
    ) -> int:
        self.calls.append((collection_name, document_id, tenant_id))
        return self._deleted


class _FakeNeo4j:
    def __init__(self, pruned: int) -> None:
        self._pruned = pruned
        self.queries: list[tuple[str, dict]] = []

    def execute_query(self, query: str, params: dict):
        self.queries.append((query, params))
        return [{"pruned": self._pruned}]


def test_prune_superseded_document_deletes_qdrant_and_prunes_empty_neo4j_nodes() -> None:
    qdrant = _FakeQdrant(deleted=4)
    neo4j = _FakeNeo4j(pruned=2)

    res = prune_superseded_document(
        tenant_id="tenant-a",
        old_document_id="doc-v1",
        old_qdrant_point_ids=["p1", "p2", "p3", "p4"],
        qdrant_client=qdrant,
        neo4j_client=neo4j,
        collection_name="veraxi_docs",
    )

    assert res.deleted_qdrant_points == 4
    assert res.pruned_neo4j_nodes == 2
    assert qdrant.calls == [("veraxi_docs", "doc-v1", "tenant-a")]
    assert len(neo4j.queries) == 1
    assert "$tenant_id" in neo4j.queries[0][0]
    assert neo4j.queries[0][1] == {
        "tenant_id": "tenant-a",
        "old_pids": ["p1", "p2", "p3", "p4"],
    }


def test_prune_superseded_document_skips_neo4j_when_no_old_point_ids() -> None:
    qdrant = _FakeQdrant(deleted=0)
    neo4j = _FakeNeo4j(pruned=0)

    res = prune_superseded_document(
        tenant_id="tenant-b",
        old_document_id="doc-empty",
        old_qdrant_point_ids=[],
        qdrant_client=qdrant,
        neo4j_client=neo4j,
        collection_name="veraxi_docs",
    )

    assert res.deleted_qdrant_points == 0
    assert res.pruned_neo4j_nodes == 0
    assert neo4j.queries == []
