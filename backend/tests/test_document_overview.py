"""Tests for deterministic whole-document overview retrieval and MCP tool."""

from __future__ import annotations

from typing import Any

from backend.mcp_server.tools.document_overview import (
    document_overview,
    tool_schemas,
)
from backend.retrieval.document_overview import build_document_overview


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
    # Front-matter chunks (0, 1, 2) + stratified span up to the end
    indices = [c["chunk_index"] for c in src["sampled_chunks"]]
    assert indices[:3] == [0, 1, 2]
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
