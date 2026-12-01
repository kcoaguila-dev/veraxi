"""Tests for Phase B: ingestion NER denoising and opt-in section summaries."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from backend.ingestion.entity_resolution import is_clean_entity_name
from backend.ingestion.section_summaries import generate_and_insert_section_summaries
from backend.retrieval.document_overview import _is_clean_entity_name


def test_temporal_and_boilerplate_entities_filtered_at_ingestion_and_overview():
    noisy = [
        "the thirteenth consecutive year",
        "just a year and a half earlier",
        "the previous year's",
        "the third and fourth quarter",
        "today",
        "le dou",
        "Notes",
    ]
    for item in noisy:
        assert is_clean_entity_name(item) is False, f"expected noisy in entity_resolution: {item}"
        assert _is_clean_entity_name(item) is False, f"expected noisy in document_overview: {item}"

    valid = ["Enron", "IBM Corporation", "Howard M. Schilit", "CFFO"]
    for item in valid:
        assert is_clean_entity_name(item) is True
        assert _is_clean_entity_name(item) is True


def test_generate_and_insert_section_summaries_links_qdrant_and_neo4j():
    chunks_with_ids = [
        (
            f"Chunk {i} discusses revenue recognition and channel stuffing at Enron.",
            f"pid-{i}",
            {"page_number": i + 1, "breadcrumb": "Part Two: Earnings Manipulation" if i < 15 else "Part Three: Cash Flow"},
        )
        for i in range(30)
    ]

    inserted_calls: list[dict] = []

    class _FakeQdrant:
        def insert_points(self, collection_name, vectors, sparse_vectors, payloads, tenant_id="default"):
            inserted_calls.append(
                {
                    "collection_name": collection_name,
                    "count": len(payloads),
                    "payloads": payloads,
                    "tenant_id": tenant_id,
                }
            )
            return [f"sum-pid-{idx}" for idx in range(len(payloads))]

    class _FakeNeo4j:
        def __init__(self):
            self.writes: list[tuple[str, dict]] = []

        def execute_write(self, query, params):
            self.writes.append((query, params))
            return []

    fake_qdrant = _FakeQdrant()
    fake_neo4j = _FakeNeo4j()

    with (
        patch(
            "backend.ingestion.section_summaries._summarize_section_text",
            return_value="Section summary explaining channel stuffing and cash flow timing.",
        ),
        patch(
            "backend.ingestion.section_summaries.embed_text",
            return_value=[0.1, 0.2],
        ),
        patch(
            "backend.ingestion.section_summaries.embed_text_sparse",
            return_value={"indices": [1], "values": [1.0]},
        ),
    ):
        summary_pids = generate_and_insert_section_summaries(
            chunks_with_ids,
            source="Financial Shenanigans.pdf",
            document_id="doc-fs",
            file_hash="hash123",
            tenant_id="t1",
            collection_name="veraxi_docs",
            qdrant=fake_qdrant,
            neo4j=fake_neo4j,
            cfg=SimpleNamespace(llm_model_name="gpt-4o-mini", llm_api_key="k", llm_base_url=""),
            entity_ids=["ent-1", "ent-2"],
        )

    assert len(summary_pids) == 2
    assert len(inserted_calls) == 1
    payloads = inserted_calls[0]["payloads"]
    assert all(p["chunk_type"] == "section_summary" for p in payloads)
    assert payloads[0]["breadcrumb"] == "Part Two: Earnings Manipulation"
    assert payloads[1]["breadcrumb"] == "Part Three: Cash Flow"
    assert payloads[0]["neo4j_node_ids"] == ["ent-1", "ent-2"]
    # Bidirectional link: Neo4j entities receive summary point IDs via parameterized Cypher
    assert len(fake_neo4j.writes) == 1
    cypher, params = fake_neo4j.writes[0]
    assert "$summary_pids" in cypher
    assert params["tenant_id"] == "t1"
    assert params["summary_pids"] == ["sum-pid-0", "sum-pid-1"]
