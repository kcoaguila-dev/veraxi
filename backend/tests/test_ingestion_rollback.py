"""Tests for compensating Neo4j + Qdrant rollback on partial ingestion failure (ADR-0002)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


def test_partial_ingestion_failure_rolls_back_both_qdrant_and_neo4j():
    from backend.ingestion.__main__ import _rollback_neo4j_qdrant_links

    mock_neo4j = MagicMock()
    _rollback_neo4j_qdrant_links(
        mock_neo4j,
        tenant_id="tenant-rb",
        neo4j_node_ids=["node-1", "node-2"],
        qdrant_point_ids=["qp-1", "qp-2"],
    )

    mock_neo4j.execute_write.assert_called_once()
    cypher, params = mock_neo4j.execute_write.call_args[0]
    assert "$tenant_id" in cypher
    assert "$qdrant_ids" in cypher
    assert "any(pid IN coalesce(n.qdrant_point_ids, []) WHERE pid IN $qdrant_ids)" in cypher
    assert "DETACH DELETE" in cypher
    assert params == {
        "tenant_id": "tenant-rb",
        "qdrant_ids": ["qp-1", "qp-2"],
    }


def test_rollback_helper_is_noop_when_no_qdrant_points():
    from backend.ingestion.__main__ import _rollback_neo4j_qdrant_links

    mock_neo4j = MagicMock()
    _rollback_neo4j_qdrant_links(
        mock_neo4j,
        tenant_id="tenant-rb",
        neo4j_node_ids=["node-1"],
        qdrant_point_ids=[],
    )
    mock_neo4j.execute_write.assert_not_called()


def test_rollback_helper_matches_by_qdrant_point_ids_even_when_node_ids_empty():
    """Mid-write_to_graph() failures have empty neo4j_node_ids yet still wrote partial nodes."""
    from backend.ingestion.__main__ import _rollback_neo4j_qdrant_links

    mock_neo4j = MagicMock()
    _rollback_neo4j_qdrant_links(
        mock_neo4j,
        tenant_id="tenant-rb",
        neo4j_node_ids=[],
        qdrant_point_ids=["qp-1"],
    )
    mock_neo4j.execute_write.assert_called_once()
    cypher, params = mock_neo4j.execute_write.call_args[0]
    assert "any(pid IN coalesce(n.qdrant_point_ids, []) WHERE pid IN $qdrant_ids)" in cypher
    assert params == {"tenant_id": "tenant-rb", "qdrant_ids": ["qp-1"]}


def test_run_ingestion_triggers_neo4j_rollback_when_qdrant_backlink_fails():
    from backend.ingestion.__main__ import run_ingestion

    mock_cfg = MagicMock()
    mock_cfg.qdrant_collection_name = "veraxi_docs"
    mock_cfg.ingest_section_summaries_enabled = False
    mock_cfg.entity_resolution_threshold = 0.90

    mock_qdrant = MagicMock()
    mock_qdrant.has_file_hash.return_value = False
    mock_qdrant.client.scroll.return_value = ([], None)
    mock_qdrant.insert_points.return_value = ["qp-1"]
    mock_qdrant.get_points.side_effect = RuntimeError("Qdrant backlink failure")

    mock_neo4j = MagicMock()

    with (
        patch("backend.ingestion.__main__.QdrantStorageClient.from_config", return_value=mock_qdrant),
        patch("backend.ingestion.__main__.Neo4jStorageClient.from_config", return_value=mock_neo4j),
        patch("backend.ingestion.__main__.chunk_and_embed", return_value=[("hello chunk", [0.1, 0.2], None)]),
        patch("backend.ingestion.__main__.extract_entities_and_relations", return_value=([], [])),
        patch("backend.ingestion.__main__.resolve_entities", return_value=([], {})),
        patch(
            "backend.ingestion.__main__.write_to_graph",
            return_value=({"EntityA": "neo-1"}, {"qp-1": ["neo-1"]}, {"qp-1": ["EntityA"]}),
        ),
        patch("backend.ingestion.__main__._rollback_neo4j_qdrant_links") as mock_neo_rb,
        pytest.raises(RuntimeError, match="Qdrant backlink failure"),
    ):
        run_ingestion(mock_cfg, "hello world", {"entities": ["Doc"], "relations": {}}, tenant_id="t1")

    mock_qdrant.delete_points.assert_called_once_with("veraxi_docs", ["qp-1"])
    mock_neo_rb.assert_called_once_with(
        mock_neo4j,
        tenant_id="t1",
        neo4j_node_ids=["neo-1"],
        qdrant_point_ids=["qp-1"],
    )


def test_run_ingestion_rolls_back_neo4j_when_write_to_graph_raises_midway():
    from backend.ingestion.__main__ import run_ingestion

    mock_cfg = MagicMock()
    mock_cfg.qdrant_collection_name = "veraxi_docs"
    mock_cfg.ingest_section_summaries_enabled = False
    mock_cfg.entity_resolution_threshold = 0.90

    mock_qdrant = MagicMock()
    mock_qdrant.has_file_hash.return_value = False
    mock_qdrant.insert_points.return_value = ["qp-1", "qp-2"]

    mock_neo4j = MagicMock()

    with (
        patch("backend.ingestion.__main__.QdrantStorageClient.from_config", return_value=mock_qdrant),
        patch("backend.ingestion.__main__.Neo4jStorageClient.from_config", return_value=mock_neo4j),
        patch(
            "backend.ingestion.__main__.chunk_and_embed",
            return_value=[("chunk 1", [0.1, 0.2], None), ("chunk 2", [0.2, 0.3], None)],
        ),
        patch("backend.ingestion.__main__.extract_entities_and_relations", return_value=([], [])),
        patch("backend.ingestion.__main__.resolve_entities", return_value=([], {})),
        patch(
            "backend.ingestion.__main__.write_to_graph",
            side_effect=RuntimeError("Neo4j timeout on node 5 of 10"),
        ),
        pytest.raises(RuntimeError, match="Neo4j timeout"),
    ):
        run_ingestion(mock_cfg, "hello world", {"entities": ["Doc"], "relations": {}}, tenant_id="t1")

    mock_qdrant.delete_points.assert_called_once_with("veraxi_docs", ["qp-1", "qp-2"])
    mock_neo4j.execute_write.assert_called_once()
    cypher, params = mock_neo4j.execute_write.call_args[0]
    assert "$qdrant_ids" in cypher
    assert params == {"tenant_id": "t1", "qdrant_ids": ["qp-1", "qp-2"]}


def test_section_summaries_rolls_back_qdrant_points_on_neo4j_failure():
    from backend.ingestion.section_summaries import (
        generate_and_insert_section_summaries,
    )

    mock_qdrant = MagicMock()
    mock_qdrant.insert_points.return_value = ["sum-1"]
    mock_neo4j = MagicMock()
    mock_neo4j.execute_write.side_effect = RuntimeError("Neo4j link write failed")

    chunks_with_meta = [
        (f"chunk text {i} " * 20, f"qp-{i}", {"breadcrumb": "Chapter 1", "page_number": i})
        for i in range(1, 9)
    ]

    with (
        patch("backend.ingestion.section_summaries._summarize_section_text", return_value="Summary"),
        patch("backend.ingestion.section_summaries.embed_text", return_value=[0.1, 0.2]),
        patch("backend.ingestion.section_summaries.embed_text_sparse", return_value={}),
        pytest.raises(RuntimeError, match="Neo4j link write failed"),
    ):
        generate_and_insert_section_summaries(
            chunks_with_meta,
            source="book.pdf",
            document_id="doc-1",
            file_hash="abc123",
            tenant_id="t1",
            collection_name="veraxi_docs",
            qdrant=mock_qdrant,
            neo4j=mock_neo4j,
            cfg=MagicMock(),
            entity_ids=["ent-1"],
        )

    mock_qdrant.delete_points.assert_called_once_with("veraxi_docs", ["sum-1"])
