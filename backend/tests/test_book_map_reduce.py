"""Tests for chapter-window Map-Reduce and Deep Mode source_scope propagation."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from backend.mcp_server.orchestrator_multi_agent import (
    _is_global_summary_query,
    graph_specialist_node,
    mcp_agentic_debate,
    vector_specialist_node,
    web_specialist_node,
)
from backend.retrieval.map_reduce_windows import build_chapter_windows


def _make_large_book(n: int = 240) -> list[dict]:
    chunks = [
        {
            "id": "toc-0",
            "payload": {
                "source": "Shenanigans.pdf",
                "chunk_index": 0,
                "page_number": 1,
                "breadcrumb": "Contents",
                "text": "Table of Contents for Financial Shenanigans.",
            },
        }
    ]
    for i in range(1, n):
        ch = (i // 30) + 1
        chunks.append(
            {
                "id": f"pt-{i}",
                "payload": {
                    "source": "Shenanigans.pdf",
                    "chunk_index": i,
                    "page_number": i + 5,
                    "breadcrumb": f"Chapter {ch}",
                    "text": f"Detailed forensic accounting discussion {i} in Chapter {ch} with concrete company examples.",
                },
            }
        )
    return chunks


def test_build_chapter_windows_splits_chronologically():
    chunks = _make_large_book(240)
    windows = build_chapter_windows(
        chunks, body_start=1, body_end=240, max_windows=6, chars_per_window=2000
    )
    assert len(windows) == 6
    assert windows[0]["page_start"] < windows[-1]["page_end"]
    for w in windows:
        assert w["sections"]
        assert w["excerpts_text"]
        assert len(w["hits"]) >= 1


def test_is_global_summary_query():
    assert _is_global_summary_query("do a summary of the book") is True
    assert _is_global_summary_query("Give me a chapter-by-chapter overview") is True
    assert _is_global_summary_query("What revenue trick did WorldCom use?") is False


def test_deep_mode_specialists_forward_source_scope_and_guard_web():
    captured_sv: dict = {}
    captured_qg: dict = {}

    def _fake_sv(query, limit=5, tenant_id="default", source_scope=None):
        captured_sv["source_scope"] = source_scope
        return []

    def _fake_qg(entity_name, max_hops=2, tenant_id="default", source_scope=None):
        captured_qg["source_scope"] = source_scope
        return []

    scope = {"doc_ids": ["Shenanigans.pdf"], "source_ids": ["Shenanigans.pdf"]}
    state = {
        "query": "WorldCom reserves",
        "tenant_id": "t1",
        "tool_settings": {"source_scope": scope, "web_search": {"enabled": False}},
    }

    with (
        patch("backend.mcp_server.tools.search_vectors.search_vectors", side_effect=_fake_sv),
        patch("backend.mcp_server.tools.query_graph.query_graph", side_effect=_fake_qg),
        patch("backend.mcp_server.orchestrator_multi_agent.mcp_web_search_outcome") as mock_web,
    ):
        asyncio.run(vector_specialist_node(state))
        asyncio.run(graph_specialist_node(state))
        web_res = asyncio.run(web_specialist_node(state))

    assert captured_sv["source_scope"] == scope
    assert captured_qg["source_scope"] == scope
    assert web_res["web_data"] == ""
    mock_web.assert_not_called()


def test_deep_mode_book_map_reduce_synthesizes_windows():
    chunks = _make_large_book(200)
    fake_qdrant = SimpleNamespace(
        scroll_source_chunks=lambda *a, **kw: chunks,
        search_hybrid=lambda *a, **kw: [],
    )
    fake_neo4j = SimpleNamespace(
        get_source_top_entities=lambda *a, **kw: [{"name": "Enron", "labels": ["Organization"], "degree": 10}],
        get_source_top_relations=lambda *a, **kw: [],
        execute_read=lambda *a, **kw: [],
        close=lambda: None,
    )
    fake_llm = SimpleNamespace(
        ainvoke=AsyncMock(return_value=SimpleNamespace(content="- Mapped bullet [Shenanigans.pdf, p. 10]")),
        with_structured_output=lambda *a, **kw: SimpleNamespace(
            ainvoke=AsyncMock(return_value=SimpleNamespace(is_approved=True, critique=""))
        ),
    )

    with (
        patch("backend.storage.qdrant_client.QdrantStorageClient.from_config", return_value=fake_qdrant),
        patch("backend.storage.neo4j_client.Neo4jStorageClient.from_config", return_value=fake_neo4j),
        patch("backend.mcp_server.orchestrator_multi_agent._create_chat_llm", return_value=fake_llm),
        patch("backend.mcp_server.tools.evaluate_grounding.mcp_evaluate_grounding", return_value=0.95),
    ):
        res = asyncio.run(
            mcp_agentic_debate(
                "do a summary of the book",
                tenant_id="t1",
                tool_settings={
                    "source_scope": {"doc_ids": ["Shenanigans.pdf"], "source_ids": ["Shenanigans.pdf"]},
                    "web_search": {"enabled": False},
                },
            )
        )

    assert res["results"][0]["grounding_score"] >= 0.9
    # Mapped calls (6) + writer (1) >= 7 LLM invocations
    assert fake_llm.ainvoke.await_count >= 7
