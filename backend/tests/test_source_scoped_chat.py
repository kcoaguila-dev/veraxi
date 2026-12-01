"""Tests for source-scoped Chat Mode awareness, tool gating, CRAG guard, and dual-collection search."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from langchain_core.messages import AIMessage, HumanMessage

from backend.mcp_server.orchestrator import (
    _can_bind_tools_this_step,
    evaluate_context,
    route_evaluation,
)
from backend.mcp_server.tool_dispatch import get_tools
from backend.mcp_server.tools.search_vectors import search_vectors
from backend.services.repo_context import (
    _selected_sources_summary,
    build_selected_sources_prompt,
)
from backend.storage.scope import has_selected_doc_sources, scope_filter_values


def test_scope_filter_values_extracts_doc_ids():
    repo_keys, source_ids = scope_filter_values(
        {"doc_ids": ["Financial Shenanigans.pdf"], "repo_keys": ["owner/repo"]}
    )
    assert repo_keys == ["owner/repo"]
    assert source_ids == ["Financial Shenanigans.pdf"]

    _, singular = scope_filter_values({"doc_id": "notes.md"})
    assert singular == ["notes.md"]


def test_has_selected_doc_sources_reflects_scope_state():
    assert has_selected_doc_sources(None) is False
    assert has_selected_doc_sources({}) is False
    assert has_selected_doc_sources({"source_scope": {"repo_keys": ["a/b"]}}) is False
    assert (
        has_selected_doc_sources(
            {"source_scope": {"doc_ids": ["Financial Shenanigans.pdf"]}}
        )
        is True
    )
    assert (
        has_selected_doc_sources(
            {"source_scope": {"source_ids": ["Financial Shenanigans.pdf"]}}
        )
        is True
    )


def test_get_tools_auto_enables_doc_tools_when_sources_scoped():
    scoped_tools = asyncio.run(
        get_tools(
            {
                "workspace_mode": "chat",
                "file_search_enabled": False,
                "source_scope": {"doc_ids": ["Financial Shenanigans.pdf"]},
            },
            tenant_id="t1",
        )
    )
    names = {t["function"]["name"] for t in scoped_tools}
    assert "search_vectors" in names
    assert "query_graph" in names
    assert "document_overview" in names
    assert "corpus_briefing" in names

    # Reverse state: unscoped + file_search_enabled=False must NOT bind doc tools
    unscoped_tools = asyncio.run(
        get_tools(
            {"workspace_mode": "chat", "file_search_enabled": False},
            tenant_id="t1",
        )
    )
    unscoped_names = {t["function"]["name"] for t in unscoped_tools}
    assert "search_vectors" not in unscoped_names
    assert "document_overview" not in unscoped_names


def test_selected_sources_prompt_injects_exact_titles_in_chat_mode():
    settings = {
        "workspace_mode": "chat",
        "source_scope": {"doc_ids": ["Financial Shenanigans, Fourth Edition.pdf"]},
    }
    prompt = build_selected_sources_prompt(settings)
    assert prompt is not None
    assert "<selected_sources>" in prompt
    assert "Financial Shenanigans, Fourth Edition.pdf" in prompt
    assert "document_overview" in prompt
    assert "NEVER ask" in prompt

    # Reverse state: no sources -> None
    assert build_selected_sources_prompt({"workspace_mode": "chat"}) is None

    # Code mode summary also lists exact doc titles
    summary_lines = _selected_sources_summary(settings)
    assert any("Financial Shenanigans, Fourth Edition.pdf" in line for line in summary_lines)


def test_can_bind_tools_allows_bounded_rounds_for_scoped_docs():
    msgs = [
        HumanMessage(content="Summarize the book"),
        AIMessage(
            content="",
            tool_calls=[{"id": "tc1", "name": "document_overview", "args": {}}],
        ),
        HumanMessage(content="tool output placeholder"),
    ]
    scoped_settings = {
        "workspace_mode": "chat",
        "source_scope": {"doc_ids": ["Financial Shenanigans.pdf"]},
    }
    assert (
        _can_bind_tools_this_step(
            msgs, scoped_settings, is_fallback=False, is_after_tool=True
        )
        is True
    )
    # Unscoped chat stops after 1 tool round
    assert (
        _can_bind_tools_this_step(
            msgs, {"workspace_mode": "chat"}, is_fallback=False, is_after_tool=True
        )
        is False
    )


def test_crag_does_not_web_fallback_when_doc_sources_pinned_and_web_disabled():
    state = {
        "messages": [
            HumanMessage(content="Summarize the book"),
            AIMessage(
                content="",
                tool_calls=[{"id": "tc1", "name": "document_overview", "args": {}}],
            ),
        ],
        "retrieved_context": "Source: Financial Shenanigans.pdf (120 chunks)",
        "tool_settings": {
            "workspace_mode": "chat",
            "web_search": {"enabled": False},
            "source_scope": {"doc_ids": ["Financial Shenanigans.pdf"]},
        },
    }
    res = asyncio.run(evaluate_context(state))
    assert res["context_relevance"] == "yes"
    assert route_evaluation({**state, **res}) == "agent"


def test_search_vectors_searches_docs_collection_even_when_repo_also_scoped():
    searched_collections: list[str] = []

    class _FakeQdrant:
        def search_hybrid(
            self,
            collection_name: str,
            query_vector,
            sparse_query_vector,
            limit: int = 10,
            tenant_id: str = "default",
            source_scope: dict | None = None,
        ):
            searched_collections.append(collection_name)
            return [
                {
                    "id": f"hit-{collection_name}",
                    "score": 0.9,
                    "payload": {"source": "Financial Shenanigans.pdf", "text": "ok"},
                }
            ]

    fake_cfg = SimpleNamespace(
        code_embedding_model_name="jina-code",
        code_qdrant_collection_name="veraxi_code",
        qdrant_collection_name="veraxi_docs",
    )

    with (
        patch("backend.mcp_server.tools.search_vectors.get_config", return_value=fake_cfg),
        patch(
            "backend.mcp_server.tools.search_vectors.QdrantStorageClient.from_config",
            return_value=_FakeQdrant(),
        ),
        patch(
            "backend.mcp_server.tools.search_vectors.embed_code_text",
            return_value=[0.1, 0.2],
        ),
        patch(
            "backend.mcp_server.tools.search_vectors.embed_text",
            return_value=[0.1, 0.2],
        ),
        patch(
            "backend.mcp_server.tools.search_vectors.embed_text_sparse",
            return_value={"indices": [1], "values": [1.0]},
        ),
    ):
        hits = search_vectors(
            "revenue recognition",
            limit=5,
            tenant_id="t1",
            source_scope={
                "repo_keys": ["kcoaguila-dev/veraxi"],
                "doc_ids": ["Financial Shenanigans.pdf"],
                "source_ids": ["Financial Shenanigans.pdf"],
            },
        )

    assert "veraxi_docs" in searched_collections
    assert len(hits) >= 1
