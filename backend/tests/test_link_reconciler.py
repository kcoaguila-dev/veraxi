"""Tests for the report-only Neo4j <-> Qdrant link reconciler."""

from __future__ import annotations

from types import SimpleNamespace

from backend.services.link_reconciler import reconcile_tenant_links


class _FakeQdrantRawClient:
    def __init__(self, pages: list[list[str]]) -> None:
        self._pages = pages
        self.calls: list[dict] = []

    def scroll(self, **kwargs):
        self.calls.append(kwargs)
        idx = kwargs.get("offset") or 0
        page = self._pages[idx] if idx < len(self._pages) else []
        records = [SimpleNamespace(id=pid) for pid in page]
        next_offset = idx + 1 if idx + 1 < len(self._pages) else None
        return records, next_offset


class _FakeNeo4jClient:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows
        self.queries: list[tuple[str, dict]] = []

    def execute_query(self, query: str, params: dict):
        self.queries.append((query, params))
        return self._rows


def test_reconciler_reports_clean_when_all_links_match() -> None:
    qdrant = SimpleNamespace(client=_FakeQdrantRawClient([["p1", "p2"]]))
    neo4j = _FakeNeo4jClient(
        [
            {"node_id": "n1", "point_ids": ["p1"]},
            {"node_id": "n2", "point_ids": ["p2"]},
        ]
    )

    report = reconcile_tenant_links(
        tenant_id="tenant-a",
        neo4j_client=neo4j,
        qdrant_client=qdrant,
        collection_name="veraxi_docs",
    )

    assert report.is_clean is True
    assert report.qdrant_point_count == 2
    assert report.neo4j_node_count == 2
    assert report.orphan_point_count == 0
    assert report.orphan_node_count == 0
    assert report.dangling_ref_count == 0
    # Verify parameterized Cypher was used with exact tenant_id
    assert len(neo4j.queries) == 1
    assert "$tenant_id" in neo4j.queries[0][0]
    assert neo4j.queries[0][1] == {"tenant_id": "tenant-a"}


def test_reconciler_detects_orphan_points_orphan_nodes_and_dangling_refs() -> None:
    qdrant = SimpleNamespace(
        client=_FakeQdrantRawClient([["p1", "p2"], ["p_orphan"]])
    )
    neo4j = _FakeNeo4jClient(
        [
            {"node_id": "n_ok", "point_ids": ["p1", "p2"]},
            {"node_id": "n_empty", "point_ids": []},
            {"node_id": "n_dangling", "point_ids": ["p_missing"]},
        ]
    )

    report = reconcile_tenant_links(
        tenant_id="tenant-b",
        neo4j_client=neo4j,
        qdrant_client=qdrant,
        collection_name="veraxi_docs",
    )

    assert report.is_clean is False
    assert report.orphan_point_count == 1
    assert report.orphan_points_sample == ["p_orphan"]
    assert report.orphan_node_count == 2
    assert set(report.orphan_nodes_sample) == {"n_empty", "n_dangling"}
    assert report.dangling_ref_count == 1
    assert report.dangling_refs_sample == [
        {"node_id": "n_dangling", "point_id": "p_missing"}
    ]
