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


def test_run_ingestion_prunes_superseded_version_after_new_write(monkeypatch) -> None:
    """Re-ingesting a modified document prunes prior version only after new write succeeds."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import backend.ingestion.__main__ as ing_mod

    fake_qdrant = MagicMock()
    fake_qdrant.has_file_hash.return_value = False
    fake_qdrant.scroll_source_chunks.return_value = [
        {"id": "old-p1", "document_id": "doc-v1", "file_hash": "hash-v1"},
        {"id": "old-p2", "document_id": "doc-v1", "file_hash": "hash-v1"},
    ]
    fake_qdrant.insert_points.return_value = ["new-p1"]
    fake_qdrant.get_points.return_value = []
    fake_qdrant.delete_by_document.return_value = 2

    fake_neo4j = MagicMock()
    fake_neo4j.execute_query.return_value = [{"pruned": 1}]

    monkeypatch.setattr(ing_mod.QdrantStorageClient, "from_config", lambda _cfg: fake_qdrant)
    monkeypatch.setattr(ing_mod.Neo4jStorageClient, "from_config", lambda _cfg: fake_neo4j)
    monkeypatch.setattr(
        ing_mod,
        "chunk_and_embed",
        lambda *_a, **_kw: [("updated content", [0.1, 0.2], {"indices": [1], "values": [0.5]})],
    )
    monkeypatch.setattr(
        ing_mod,
        "extract_entities_and_relations_fast",
        lambda *_a, **_kw: ([{"name": "Alice", "type": "Person"}], []),
    )
    monkeypatch.setattr(
        ing_mod,
        "write_to_graph",
        lambda *_a, **_kw: ({"Alice": "n1"}, {"new-p1": ["n1"]}, {"new-p1": ["Alice"]}),
    )

    cfg = SimpleNamespace(
        qdrant_collection_name="veraxi_docs",
        code_qdrant_collection_name="veraxi_code",
        code_embedding_model_name=None,
        code_embedding_dimension=768,
        ingest_section_summaries_enabled=False,
    )

    result = ing_mod.run_ingestion(
        cfg,
        "updated content",
        {"entities": ["Person"], "relations": []},
        tenant_id="tenant-a",
        fast_extraction=True,
        source="notes.md",
        document_id="doc-v2",
        file_hash="hash-v2",
    )

    assert result["pruned_superseded_documents"] == 1
    fake_qdrant.delete_by_document.assert_called_once_with(
        "veraxi_docs", "doc-v1", tenant_id="tenant-a"
    )
    assert fake_neo4j.execute_query.called


def test_run_ingestion_does_not_prune_old_version_if_new_write_fails(monkeypatch) -> None:
    """If the new version fails midway, the old version must remain untouched."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import pytest

    import backend.ingestion.__main__ as ing_mod

    fake_qdrant = MagicMock()
    fake_qdrant.has_file_hash.return_value = False
    fake_qdrant.scroll_source_chunks.return_value = [
        {"id": "old-p1", "document_id": "doc-v1", "file_hash": "hash-v1"},
    ]
    fake_qdrant.insert_points.return_value = ["new-p1"]

    fake_neo4j = MagicMock()

    monkeypatch.setattr(ing_mod.QdrantStorageClient, "from_config", lambda _cfg: fake_qdrant)
    monkeypatch.setattr(ing_mod.Neo4jStorageClient, "from_config", lambda _cfg: fake_neo4j)
    monkeypatch.setattr(
        ing_mod,
        "chunk_and_embed",
        lambda *_a, **_kw: [("broken content", [0.1, 0.2], {"indices": [1], "values": [0.5]})],
    )
    monkeypatch.setattr(
        ing_mod,
        "extract_entities_and_relations_fast",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("extraction boom")),
    )

    cfg = SimpleNamespace(
        qdrant_collection_name="veraxi_docs",
        code_qdrant_collection_name="veraxi_code",
        code_embedding_model_name=None,
        code_embedding_dimension=768,
        ingest_section_summaries_enabled=False,
    )

    with pytest.raises(RuntimeError, match="extraction boom"):
        ing_mod.run_ingestion(
            cfg,
            "broken content",
            {"entities": ["Person"], "relations": []},
            tenant_id="tenant-a",
            fast_extraction=True,
            source="notes.md",
            document_id="doc-v2",
            file_hash="hash-v2",
        )

    fake_qdrant.delete_by_document.assert_not_called()
