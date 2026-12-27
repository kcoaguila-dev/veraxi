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
    assert "$node_ids" in cypher
    assert "$qdrant_ids" in cypher
    assert "DETACH DELETE" in cypher
    assert params == {
        "tenant_id": "tenant-rb",
        "node_ids": ["node-1", "node-2"],
        "qdrant_ids": ["qp-1", "qp-2"],
    }


def test_rollback_helper_is_noop_when_no_nodes_written():
    from backend.ingestion.__main__ import _rollback_neo4j_qdrant_links

    mock_neo4j = MagicMock()
    _rollback_neo4j_qdrant_links(
        mock_neo4j,
        tenant_id="tenant-rb",
        neo4j_node_ids=[],
        qdrant_point_ids=["qp-1"],
    )
    mock_neo4j.execute_write.assert_not_called()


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
