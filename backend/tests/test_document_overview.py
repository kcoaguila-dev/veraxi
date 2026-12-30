"""Tests for deterministic whole-document overview retrieval and MCP tool."""

from __future__ import annotations

from typing import Any

from backend.mcp_server.tools.document_overview import (
    document_overview,
    tool_schemas,
)
from backend.retrieval.document_overview import (
    _is_noisy_breadcrumb,
    build_document_overview,
    format_overview_markdown,
)


class _FakeQdrantClient:
    def __init__(self, chunks: list[dict[str, Any]]) -> None:
        self._chunks = chunks
        self.calls: list[dict[str, Any]] = []

    def scroll_source_chunks(
        self,
        collection_name: str,
        tenant_id: str,
        source_ids: list[str],
        limit: int = 4000,
    ) -> list[dict[str, Any]]:
        self.calls.append(
            {
                "collection_name": collection_name,
                "tenant_id": tenant_id,
                "source_ids": list(source_ids),
                "limit": limit,
            }
        )
        return [
            c
            for c in self._chunks
            if c.get("tenant_id", tenant_id) == tenant_id
            and (
                c["payload"].get("source") in source_ids
                or c["payload"].get("document_id") in source_ids
            )
        ][:limit]


class _FakeNeo4jClient:
    def __init__(self, entities: list[dict[str, Any]] | None = None) -> None:
        self._entities = entities or []
        self.queries: list[tuple[str, dict[str, Any]]] = []

    def get_source_top_entities(
        self,
        tenant_id: str,
        source_ids: list[str],
        point_ids: list[str],
        limit: int = 15,
    ) -> list[dict[str, Any]]:
        self.queries.append(
            (
                "get_source_top_entities",
                {
                    "tenant_id": tenant_id,
                    "source_ids": list(source_ids),
                    "point_ids": list(point_ids),
                    "limit": limit,
                },
            )
        )
        return self._entities[:limit]


def _make_book_chunks(total: int = 120) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    for i in range(total):
        chapter = (i // 20) + 1
        page = (i // 2) + 1
        if i == 0:
            text = "Financial Shenanigans, Fourth Edition by Howard M. Schilit, Jeremy Perler, Yoni Engelhart."
            breadcrumb = "Title & Authors"
        elif i == 1:
            text = "Table of Contents: Part I Establishing the Foundation; Part II Earnings Manipulation Shenanigans."
            breadcrumb = "Table of Contents"
        else:
            text = f"Body content for chunk {i} in chapter {chapter} covering financial analysis."
            breadcrumb = f"Chapter {chapter}"
        chunks.append(
            {
                "id": f"pt-{i}",
                "payload": {
                    "source": "Financial Shenanigans.pdf",
                    "document_id": "doc-fs-4e",
                    "chunk_index": i,
                    "page_number": page,
                    "breadcrumb": breadcrumb,
                    "text": text,
                },
            }
        )
    return chunks


def test_build_document_overview_stratified_and_outline():
    chunks = _make_book_chunks(total=120)
    # Shuffle order to verify sorting by chunk_index
    shuffled = list(reversed(chunks))
    qdrant = _FakeQdrantClient(shuffled)
    neo4j = _FakeNeo4jClient(
        [
            {"name": "Howard M. Schilit", "labels": ["Person"], "degree": 12},
            {"name": "Enron", "labels": ["Organization"], "degree": 9},
        ]
    )

    overview, hits = build_document_overview(
        tenant_id="tenant-a",
        source_ids=["Financial Shenanigans.pdf"],
        qdrant_client=qdrant,
        neo4j_client=neo4j,
        collection_name="veraxi_docs",
        front_count=3,
        sample_count=6,
    )

    assert overview["tenant_id"] == "tenant-a"
    assert len(overview["sources"]) == 1
    src = overview["sources"][0]
    assert src["source"] == "Financial Shenanigans.pdf"
    assert src["total_chunks"] == 120
    assert src["page_range"] == [1, 60]
    # Outline preserves chapter order
    outline_titles = [entry["section"] for entry in src["outline"]]
    assert outline_titles[0] == "Title & Authors"
    assert outline_titles[1] == "Table of Contents"
    assert "Chapter 1" in outline_titles
    assert "Chapter 6" in outline_titles
    # Title/front + TOC chunks (0, 1) + stratified span up to the end
    indices = [c["chunk_index"] for c in src["sampled_chunks"]]
    assert indices[:2] == [0, 1]
    assert indices[-1] > 90
    assert len(indices) == len(set(indices))
    assert any("Howard M. Schilit" in e["name"] for e in src["top_entities"])

    # VectorHits carry full citation metadata for provenance & grounding
    assert len(hits) == len(indices)
    assert hits[0].payload["source"] == "Financial Shenanigans.pdf"
    assert hits[0].payload["page_number"] == 1


def test_build_document_overview_handles_small_doc_without_breadcrumbs():
    chunks = [
        {
            "id": "p0",
            "payload": {
                "source": "short_note.md",
                "chunk_index": 0,
                "text": "Short note intro.",
            },
        },
        {
            "id": "p1",
            "payload": {
                "source": "short_note.md",
                "chunk_index": 1,
                "text": "Short note conclusion.",
            },
        },
    ]
    qdrant = _FakeQdrantClient(chunks)
    neo4j = _FakeNeo4jClient([])

    overview, hits = build_document_overview(
        tenant_id="t1",
        source_ids=["short_note.md"],
        qdrant_client=qdrant,
        neo4j_client=neo4j,
        collection_name="veraxi_docs",
    )

    assert len(overview["sources"]) == 1
    src = overview["sources"][0]
    assert src["total_chunks"] == 2
    assert src["outline"] == []
    assert [c["chunk_index"] for c in src["sampled_chunks"]] == [0, 1]
    assert len(hits) == 2


def test_build_document_overview_empty_source_ids_returns_empty():
    qdrant = _FakeQdrantClient([])
    neo4j = _FakeNeo4jClient([])
    overview, hits = build_document_overview(
        tenant_id="t1",
        source_ids=[],
        qdrant_client=qdrant,
        neo4j_client=neo4j,
        collection_name="veraxi_docs",
    )
    assert overview["sources"] == []
    assert hits == []
    assert qdrant.calls == []


def test_document_overview_tool_schema_and_wrapper():
    schemas = tool_schemas()
    assert len(schemas) == 1
    assert schemas[0]["function"]["name"] == "document_overview"

    chunks = _make_book_chunks(total=10)
    qdrant = _FakeQdrantClient(chunks)
    neo4j = _FakeNeo4jClient([])
    overview, hits = document_overview(
        tenant_id="t1",
        source_scope={"doc_ids": ["Financial Shenanigans.pdf"]},
        qdrant_client=qdrant,
        neo4j_client=neo4j,
    )
    assert overview["sources"][0]["source"] == "Financial Shenanigans.pdf"
    assert len(hits) > 0


def test_noisy_breadcrumb_filter_and_full_span_outline():
    assert _is_noisy_breadcrumb("$40.00 USD") is True
    assert _is_noisy_breadcrumb("456789 QVS 23 22 21 20 19") is True
    assert _is_noisy_breadcrumb("II JD LO c o E II E") is True
    assert _is_noisy_breadcrumb("Library of Congress Cataloging-in-Publication Data") is True
    assert _is_noisy_breadcrumb("Part Two: Earnings Manipulation Shenanigans") is False

    # Build a 300-chunk book with 70 unique chapter breadcrumbs + noisy cover headings
    chunks: list[dict[str, Any]] = [
        {"id": "n0", "payload": {"source": "Book.pdf", "chunk_index": 0, "page_number": 1, "breadcrumb": "25th ANNIVERSARY", "text": "25th ANNIVERSARY"}},
        {"id": "n1", "payload": {"source": "Book.pdf", "chunk_index": 1, "page_number": 2, "breadcrumb": "$40.00 USD", "text": "$40.00 USD"}},
        {"id": "n2", "payload": {"source": "Book.pdf", "chunk_index": 2, "page_number": 2, "breadcrumb": "$40.00 USD", "text": "Book jacket summary covering five key categories of financial shenanigans and forensic accounting."}},
        {"id": "n3", "payload": {"source": "Book.pdf", "chunk_index": 10, "page_number": 8, "breadcrumb": "456789 QVS 23 22 21 20 19", "text": "456789 QVS"}},
        {"id": "n4", "payload": {"source": "Book.pdf", "chunk_index": 20, "page_number": 11, "breadcrumb": "Contents", "text": "Part I Foundation ... 1 | Part II Earnings ... 53 | Part III Cash Flow ... 151"}},
    ]
    for i in range(21, 290):
        sec_num = (i - 21) // 4 + 1
        bc = "INDEX" if i >= 275 else f"Chapter {sec_num}: Topic {sec_num}"
        chunks.append(
            {
                "id": f"b-{i}",
                "payload": {
                    "source": "Book.pdf",
                    "chunk_index": i,
                    "page_number": i,
                    "breadcrumb": bc,
                    "text": f"Detailed analysis of topic {sec_num} with real-world case study evidence and cash flow metrics.",
                },
            }
        )

    qdrant = _FakeQdrantClient(chunks)
    neo4j = _FakeNeo4jClient([{"name": "Enron", "labels": ["Organization"], "degree": 15}])

    overview, _ = build_document_overview(
        tenant_id="t1",
        source_ids=["Book.pdf"],
        qdrant_client=qdrant,
        neo4j_client=neo4j,
        collection_name="veraxi_docs",
    )
    src = overview["sources"][0]
    outline_names = [o["section"] for o in src["outline"]]
    assert "$40.00 USD" not in outline_names
    assert "456789 QVS 23 22 21 20 19" not in outline_names
    # Full-span outline reaches the later chapters, not cut off at chapter 40
    assert any("Chapter 6" in s for s in outline_names)
    # TOC chunk (index 20) and substantive jacket chunk (index 2) are captured
    sampled_indices = {c["chunk_index"] for c in src["sampled_chunks"]}
    assert 20 in sampled_indices
    assert 2 in sampled_indices
    # Back-matter INDEX chunks are excluded from body sampling
    assert all(c.get("breadcrumb") != "INDEX" for c in src["sampled_chunks"])


def test_document_overview_focus_drills_into_matching_section():
    chunks = _make_book_chunks(total=120)
    # Add a distinct Cash Flow section
    for idx in range(70, 76):
        chunks[idx]["payload"]["breadcrumb"] = "Part Three: Cash Flow Shenanigans"
        chunks[idx]["payload"]["text"] = f"Cash flow manipulation technique {idx} shifting inflows."

    qdrant = _FakeQdrantClient(chunks)
    neo4j = _FakeNeo4jClient([])

    overview, hits = build_document_overview(
        tenant_id="t1",
        source_ids=["Financial Shenanigans.pdf"],
        focus="Cash Flow Shenanigans",
        qdrant_client=qdrant,
        neo4j_client=neo4j,
        collection_name="veraxi_docs",
    )
    src = overview["sources"][0]
    assert src["focus"] == "Cash Flow Shenanigans"
    assert len(src["sampled_chunks"]) >= 5
    assert all("Cash Flow" in (c.get("breadcrumb") or "") for c in src["sampled_chunks"])
    assert len(hits) == len(src["sampled_chunks"])


def test_format_overview_markdown_multi_source_and_clean():
    overview = {
        "tenant_id": "t1",
        "sources": [
            {
                "source": "BookA.pdf",
                "total_chunks": 100,
                "page_range": [1, 200],
                "outline": [{"section": "Chapter 1", "first_page": 1, "last_page": 20, "chunk_count": 10}],
                "top_entities": [{"name": "Enron", "labels": ["Organization"], "degree": 12}],
                "top_relations": [{"from": "Enron", "relation": "USED", "to": "SPE"}],
                "sampled_chunks": [{"chunk_index": 0, "page_number": 1, "breadcrumb": "Chapter 1", "text": "Intro text"}],
            },
            {
                "source": "BookB.pdf",
                "total_chunks": 50,
                "page_range": [1, 80],
                "outline": [{"section": "Part I", "first_page": 1, "last_page": 40, "chunk_count": 20}],
                "top_entities": [],
                "top_relations": [],
                "sampled_chunks": [{"chunk_index": 0, "page_number": 1, "breadcrumb": "Part I", "text": "Second book"}],
            },
        ],
    }
    md = format_overview_markdown(overview)
    assert "BookA.pdf" in md
    assert "BookB.pdf" in md
    assert "Enron -[USED]-> SPE" in md
    assert "neo4j_node_ids" not in md


def test_page_aware_index_cutoff_and_prose_and_entity_denoising():
    from backend.retrieval.document_overview import (
        _is_clean_entity_name,
        _is_clean_prose,
    )

    assert _is_clean_prose("var' © hat") is False
    assert _is_clean_prose("---|---") is False
    assert _is_clean_prose("For 25 years, Financial Shenanigans has helped investors detect accounting fraud.") is True

    assert _is_clean_entity_name("the third and fourth quarter") is False
    assert _is_clean_entity_name("today") is False
    assert _is_clean_entity_name("le dou") is False
    assert _is_clean_entity_name("Notes") is False
    assert _is_clean_entity_name("DISCLOSURE-MARCH 2006") is False
    assert _is_clean_entity_name("Enron") is True
    assert _is_clean_entity_name("Howard M. Schilit") is True

    # Simulate a 100-chunk book where the Index starts at pos 68 (chunk_index 68, page 92 of 100)
    # occupying 32% of chunks — old 0.72 guard missed pos 68..71!
    chunks: list[dict[str, Any]] = [
        {"id": "f0", "payload": {"source": "Big.pdf", "chunk_index": 0, "page_number": 1, "breadcrumb": "Title", "text": "Title Page of Financial Book by Author Name."}},
        {"id": "f1", "payload": {"source": "Big.pdf", "chunk_index": 1, "page_number": 2, "breadcrumb": "Contents", "text": "Part I Foundation ... 1 | Part II Earnings ... 40 | Concluding Thoughts ... 90"}},
    ]
    for i in range(2, 66):
        chunks.append(
            {
                "id": f"b-{i}",
                "payload": {
                    "source": "Big.pdf",
                    "chunk_index": i,
                    "page_number": i + 5,
                    "breadcrumb": f"Chapter {(i // 10) + 1}",
                    "text": f"Substantive prose paragraph {i} explaining accounting quality and cash flow controls in detail.",
                },
            }
        )
    # Closing chapter (p. 90) + 2 OCR garbage chunks (p. 91) + 32% Index (pp. 92..100)
    chunks.append({"id": "close-good", "payload": {"source": "Big.pdf", "chunk_index": 66, "page_number": 90, "breadcrumb": "Concluding Thoughts", "text": "Management shenanigans can always be spotted by disciplined cash flow analysis."}})
    chunks.append({"id": "close-ocr", "payload": {"source": "Big.pdf", "chunk_index": 67, "page_number": 91, "breadcrumb": "Concluding Thoughts", "text": "ir SRE ges"}})
    for i in range(68, 100):
        chunks.append(
            {
                "id": f"idx-{i}",
                "payload": {
                    "source": "Big.pdf",
                    "chunk_index": i,
                    "page_number": 92 + (i - 68) // 4,
                    "breadcrumb": "Index" if i < 90 else f"Valeant Pharmaceuticals, {i}",
                    "text": f"| for UTStarcom, {i} | for WM, 5, 6 |",
                },
            }
        )

    qdrant = _FakeQdrantClient(chunks)
    neo4j = _FakeNeo4jClient(
        [
            {"name": "the third and fourth quarter", "labels": ["Concept"], "degree": 20},
            {"name": "almost four years", "labels": ["Concept"], "degree": 18},
            {"name": "Enron", "labels": ["Organization"], "degree": 15},
        ]
    )
    ov, _ = build_document_overview(
        tenant_id="t1",
        source_ids=["Big.pdf"],
        qdrant_client=qdrant,
        neo4j_client=neo4j,
        collection_name="veraxi_docs",
    )
    src = ov["sources"][0]
    # Zero Index chunks or OCR garbage in sampled chunks
    assert all("Index" not in (c.get("breadcrumb") or "") for c in src["sampled_chunks"])
    assert all(c["chunk_index"] < 68 for c in src["sampled_chunks"])
    assert 66 in {c["chunk_index"] for c in src["sampled_chunks"]}
    assert 67 not in {c["chunk_index"] for c in src["sampled_chunks"]}
    # Zero Index entries in outline
    assert all("Valeant" not in o["section"] for o in src["outline"])
    # Denoised entities
    ent_names = [e["name"] for e in src["top_entities"]]
    assert "Enron" in ent_names
    assert "the third and fourth quarter" not in ent_names
    assert "almost four years" not in ent_names
