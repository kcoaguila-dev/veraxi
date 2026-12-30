import asyncio
import logging
import re
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from backend.config import get_config
from backend.mcp_server.orchestrator import _create_chat_llm
from backend.mcp_server.tools.web_search import mcp_web_search_outcome
from backend.storage.scope import has_selected_doc_sources, scope_filter_values

logger = logging.getLogger(__name__)

_GLOBAL_SUMMARY_RE = re.compile(
    r"\b(?:summar(?:y|ize|ise)|overview|outline|study\s+guide|chapter[-\s]by[-\s]chapter|"
    r"key\s+themes|main\s+takeaways|table\s+of\s+contents|entire\s+book|whole\s+book)\b",
    re.IGNORECASE,
)


def _is_global_summary_query(query: str) -> bool:
    """True when the query asks for a broad whole-document or chapter-by-chapter summary."""
    return bool(query and _GLOBAL_SUMMARY_RE.search(query))

# Debate workflow limits — the single source the Deep-mode pre-flight
# estimate (formatter.estimate_deep_usage) derives its call counts from.
DEBATE_MAX_ITERATIONS = 3  # writer/skeptic rounds before debate_router ends
DEBATE_SPECIALIST_COUNT = 3  # vector + graph + web specialists (retrieval only, no LLM calls)
DEBATE_LLM_CALLS_PER_ROUND = 2  # writer + skeptic


class DebateState(TypedDict, total=False):
    query: str
    tenant_id: str
    vector_data: str
    graph_data: str
    web_data: str
    web_search_status: str
    research_data: str
    draft: str
    critique: str
    grounding_score: float
    is_approved: bool
    iterations: int
    tool_settings: dict
    vector_hits: list
    graph_hits: list


async def _map_single_window(
    llm: Any,
    sem: asyncio.Semaphore,
    source_name: str,
    window: dict,
    query: str,
) -> str:
    pg_s, pg_e = window.get("page_start"), window.get("page_end")
    pg_label = f"pp. {pg_s}-{pg_e}" if pg_s is not None and pg_e is not None else "pages N/A"
    sections = ", ".join(window.get("sections") or []) or "Body"
    prompt = (
        f"You are summarizing Part {window['window_index']} ({pg_label}; sections: {sections}) "
        f"of '{source_name}' to help answer: {query}\n\n"
        "Extract the core arguments, frameworks, and concrete company/real-world examples "
        "in 3-5 concise bullets. Cite exact page numbers from the excerpts like [Title, p. N]. "
        "Do NOT invent facts outside these excerpts.\n\n"
        f"{window['excerpts_text']}"
    )
    async with sem:
        resp = await llm.ainvoke(prompt)
    return f"#### Window {window['window_index']} ({pg_label} | {sections})\n{resp.content}"


async def _run_book_map_reduce(
    query: str, tenant_id: str, source_ids: list[str]
) -> tuple[str, list] | None:
    """Run bounded parallel Map-Reduce over chapter windows for large pinned books."""
    from backend.retrieval.document_overview import (
        _chunk_sort_key,
        _find_body_end,
        _select_front_and_toc_chunks,
        build_document_overview,
        format_overview_markdown,
    )
    from backend.retrieval.map_reduce_windows import build_chapter_windows
    from backend.storage.neo4j_client import Neo4jStorageClient
    from backend.storage.qdrant_client import QdrantStorageClient

    cfg = get_config()
    qdrant = QdrantStorageClient.from_config(cfg)
    neo4j = Neo4jStorageClient.from_config(cfg)
    try:
        all_chunks = qdrant.scroll_source_chunks(
            cfg.qdrant_collection_name, tenant_id, source_ids[:2]
        )
        if len(all_chunks) < 150:
            return None
        sorted_chunks = sorted(all_chunks, key=_chunk_sort_key)
        _, body_start = _select_front_and_toc_chunks(sorted_chunks)
        body_end = _find_body_end(sorted_chunks, body_start)
        windows = build_chapter_windows(
            sorted_chunks, body_start, body_end, max_windows=6
        )
        if not windows:
            return None

        ov, ov_hits = build_document_overview(
            tenant_id=tenant_id,
            source_ids=source_ids[:2],
            qdrant_client=qdrant,
            neo4j_client=neo4j,
        )
        llm = _create_chat_llm(cfg.llm_model_name, cfg.llm_api_key)
        sem = asyncio.Semaphore(4)
        src_name = source_ids[0]
        mapped_sections = await asyncio.gather(
            *[_map_single_window(llm, sem, src_name, w, query) for w in windows]
        )
        all_hits = list(ov_hits)
        for w in windows:
            all_hits.extend(w.get("hits") or [])

        overview_md = format_overview_markdown(ov)
        combined = (
            f"### Document Structure & Overview:\n{overview_md}\n\n"
            "### Map-Reduce Chapter Digests:\n" + "\n\n".join(mapped_sections)
        )
        return combined, all_hits
    finally:
        if hasattr(neo4j, "close"):
            try:
                neo4j.close()
            except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as exc:
                logger.debug("Failed closing Neo4j client after map-reduce: %s", exc)


async def vector_specialist_node(state: DebateState):
    """Vector Specialist Subagent: Retrieves top-k dense and sparse vector chunks from Qdrant."""
    query = state["query"]
    tenant_id = state.get("tenant_id", "default")
    tool_settings = state.get("tool_settings") or {}
    source_scope = tool_settings.get("source_scope")
    _repo_keys, source_ids = scope_filter_values(source_scope)
    logger.info(f"Multi-Agent: Vector Specialist searching for '{query}'...")

    if source_ids and _is_global_summary_query(query):
        try:
            mr_result = await _run_book_map_reduce(query, tenant_id, source_ids)
            if mr_result is not None:
                mapped_text, hits = mr_result
                return {"vector_data": mapped_text, "vector_hits": hits}
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
            logger.warning(f"Map-reduce book summary failed, falling back to vector search: {e}")

    try:
        from backend.mcp_server.tools.search_vectors import search_vectors

        hits = search_vectors(
            query, limit=5, tenant_id=tenant_id, source_scope=source_scope
        )
        snippets = []
        for i, hit in enumerate(hits, 1):
            text = (
                hit.payload.get("text")
                or hit.payload.get("content")
                or str(hit.payload)
            )
            source = (
                hit.payload.get("source")
                or hit.payload.get("document_id")
                or "Unknown Document"
            )
            page = hit.payload.get("page_number")
            loc = f" | Page {page}" if page is not None else ""
            snippets.append(
                f"[Vector Source {i}: {source}{loc}] (chunk {hit.id}): {text}"
            )
        vector_data = "\n\n".join(snippets) if snippets else ""
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
        logger.warning(f"Vector specialist search failed: {e}")
        hits = []
        vector_data = ""

    return {"vector_data": vector_data, "vector_hits": hits}


async def graph_specialist_node(state: DebateState):
    """Graph Specialist Subagent: Traverses Neo4j for causal chains, entities, and relationship paths."""
    query = state["query"]
    tenant_id = state.get("tenant_id", "default")
    source_scope = (state.get("tool_settings") or {}).get("source_scope")
    logger.info(f"Multi-Agent: Graph Specialist querying paths for '{query}'...")

    try:
        from backend.mcp_server.tools.query_graph import (
            query_graph,
            seed_graph_hits_from_vectors,
        )
        from backend.mcp_server.tools.search_vectors import search_vectors

        graph_hits = query_graph(
            entity_name=query,
            max_hops=2,
            tenant_id=tenant_id,
            source_scope=source_scope,
        )
        if not graph_hits:
            v_hits = search_vectors(
                query, limit=3, tenant_id=tenant_id, source_scope=source_scope
            )
            graph_hits = seed_graph_hits_from_vectors(
                v_hits=v_hits,
                query_text=query,
                max_hops=2,
                tenant_id=tenant_id,
                max_seeds=3,
                query_graph_fn=query_graph,
                source_scope=source_scope,
            )

        graph_snippets = []
        for i, hit in enumerate(graph_hits[:10], 1):
            payload = hit.payload or {}
            src = payload.get("source_entity")
            name = payload.get("name") or payload.get("title") or hit.id
            rel = payload.get("relation_type") or "CONNECTED_TO"
            labels = payload.get("labels", [])
            lbl_str = f" ({', '.join(labels)})" if labels else ""
            txt = payload.get("text")
            txt_str = f' - "{txt[:120]}..."' if txt else ""
            if src:
                graph_snippets.append(
                    f"[Graph Relation {i}]: ({src}) ──[{rel}]──▶ ({name}{lbl_str}){txt_str}"
                )
            else:
                graph_snippets.append(
                    f"[Graph Relation {i}]: ({name}{lbl_str}) [rel: {rel}]{txt_str}"
                )

        graph_data = "\n".join(graph_snippets) if graph_snippets else ""
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
        logger.warning(f"Graph specialist query failed: {e}")
        graph_hits = []
        graph_data = ""

    return {"graph_data": graph_data, "graph_hits": graph_hits}


async def web_specialist_node(state: DebateState):
    """Web Specialist Subagent: Fetches live external web information as fallback or enrichment."""
    query = state["query"]
    tool_settings = state.get("tool_settings") or {}
    web_cfg = tool_settings.get("web_search") or {}
    web_enabled = web_cfg.get("enabled", False) if isinstance(web_cfg, dict) else False
    if has_selected_doc_sources(tool_settings) and not web_enabled:
        logger.info("Multi-Agent: Pinned sources active and web_search disabled; skipping web specialist.")
        return {"web_data": ""}
    logger.info(f"Multi-Agent: Web Specialist searching for '{query}'...")

    try:
        outcome = mcp_web_search_outcome(query, tool_settings=tool_settings)
        if outcome.status in {"missing_key", "degraded", "failed"}:
            detail = outcome.error_code or outcome.status
            logger.warning(
                "Web specialist search %s (%s): %s",
                outcome.status,
                outcome.provider,
                detail,
            )
            return {
                "web_data": f"[Web Search {outcome.status.upper()} ({outcome.provider}): {detail}]",
                "web_search_status": outcome.status,
            }
        context = []
        for i, res in enumerate(outcome.results[:5], 1):
            context.append(f"[Web Source {i}] ({res.get('url')}): {res.get('content')}")
        web_data = "\n\n".join(context) if context else ""
        web_status = outcome.status
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
        logger.warning(f"Web specialist search failed: {e}")
        web_data = ""
        web_status = "failed"

    return {"web_data": web_data, "web_search_status": web_status}


def _build_fused_evidence_section(
    vector_hits: list,
    graph_hits: list,
    query: str,
) -> str:
    """Builds unified RRF-ranked hybrid evidence from vector and graph specialist hits."""
    if not vector_hits and not graph_hits:
        return ""

    try:
        from backend.retrieval.merge_rank import merge_rank

        fused_results = merge_rank(
            vector_hits=vector_hits,
            graph_hits=graph_hits,
            query_text=query,
        )
        fused_snippets = []
        for i, res in enumerate(fused_results[:6], 1):
            text = (
                res.payload.get("text")
                or res.payload.get("content")
                or str(res.payload)
            )
            src = (
                res.payload.get("source")
                or res.payload.get("document_id")
                or "Knowledge Store"
            )
            page = res.payload.get("page_number")
            loc = f" | Page {page}" if page is not None else ""
            fused_snippets.append(
                f"[Fused Evidence {i}: {src}{loc}] (chunk {res.id}, Score: {res.fused_score:.3f}): {text}"
            )
        if fused_snippets:
            return (
                "### Fused Hybrid Evidence (RRF Ranked):\n"
                + "\n\n".join(fused_snippets)
            )
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
        logger.warning(f"Failed running merge_rank in synthesizer_node: {e}")

    return ""


async def synthesizer_node(state: DebateState):
    """Evidence Synthesizer: Fuses findings from Vector, Graph, and Web specialists into unified evidence."""
    sections = []
    vector_hits = state.get("vector_hits") or []
    graph_hits = state.get("graph_hits") or []
    query = state.get("query", "")
    raw_vector_data = state.get("vector_data") or ""

    if "### Map-Reduce Chapter Digests:" in raw_vector_data:
        sections.append(raw_vector_data)
    else:
        fused_section = _build_fused_evidence_section(vector_hits, graph_hits, query)
        if fused_section:
            sections.append(fused_section)
        elif raw_vector_data:
            # Fallback to raw vector_data if vector_hits are absent or fusion failed
            sections.append("### Vector Evidence (Qdrant):\n" + raw_vector_data)

    if state.get("graph_data"):
        sections.append("### Graph Relations (Neo4j):\n" + state["graph_data"])
    if state.get("web_data"):
        sections.append("### Live Web Findings:\n" + state["web_data"])

    research_data = "\n\n".join(sections) if sections else "No research evidence found."
    return {"research_data": research_data}


async def writer_node(state: DebateState):
    """Writer Subagent: Synthesizes a factual, analytical answer grounded strictly in multi-specialist data."""
    config = get_config()
    llm = _create_chat_llm(config.llm_model_name, config.llm_api_key)

    query = state["query"]
    research_data = state.get("research_data", "")
    critique = state.get("critique", "")
    tool_settings = state.get("tool_settings") or {}

    logger.info("Multi-Agent: Writer synthesizing response...")

    from backend.services.repo_context import build_study_mode_prompt
    from backend.storage.scope import has_selected_doc_sources

    study_note = build_study_mode_prompt(tool_settings)
    extra_rules: list[str] = []
    if study_note:
        extra_rules.append(study_note)
    if has_selected_doc_sources(tool_settings) or study_note:
        extra_rules.append(
            "At the very end of your response, append 3-4 concise, high-leverage follow-up questions "
            "inside `<follow_ups>[\"Question 1\", \"Question 2\", \"Question 3\"]</follow_ups>`."
        )
    extra_block = ("\n\n" + "\n\n".join(extra_rules)) if extra_rules else ""

    prompt = f"""You are the Writer agent in a multi-agent GraphRAG research team.
Your job is to answer the user's query based ONLY on the provided Research Data.
You must cite your sources inline using brackets like [Fused Evidence X], [Vector Source X], [Graph Relation X], or [Web Source X].{extra_block}

User Query: {query}

Research Data:
{research_data}
"""
    if critique:
        prompt += f"\n\nPrevious Critique from the Skeptic Verifier:\n{critique}\nPlease correct the draft to address all cited issues."

    response = await llm.ainvoke(prompt)

    return {
        "draft": str(response.content),
        "iterations": state.get("iterations", 0) + 1,
    }


class SkepticEvaluation(BaseModel):
    critique: str = Field(
        description="Detailed explanation of any factual errors, missing citations, or unsupported claims. Leave empty if well grounded."
    )
    is_approved: bool = Field(
        description="True if the draft is accurately supported by the research data, False otherwise."
    )


async def skeptic_node(state: DebateState):
    """Skeptic / Grounding Verifier Subagent: Critiques the draft against the evidence data."""
    config = get_config()
    llm = _create_chat_llm(config.llm_model_name, config.llm_api_key)
    structured_llm = llm.with_structured_output(
        SkepticEvaluation, method="function_calling"
    )

    draft = state.get("draft", "")
    research_data = state.get("research_data", "")

    logger.info("Multi-Agent: Skeptic evaluating draft grounding...")

    # 1. Quantitative grounding score
    grounding_score = 1.0
    try:
        from backend.mcp_server.tools.evaluate_grounding import mcp_evaluate_grounding

        grounding_score = float(mcp_evaluate_grounding(draft, research_data))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
        logger.warning(f"Grounding score evaluation failed: {e}")

    # 2. Qualitative critique
    prompt = f"""You are the Skeptic / Verifier agent. Your job is to aggressively fact-check the Writer's draft against the Research Data.
If the Writer makes ANY claim that is not explicitly supported by the Research Data, or fails to cite it, you must reject it (is_approved=False) and provide a constructive critique.

Research Data:
{research_data}

Writer's Draft:
{draft}
"""

    try:
        eval_result = await structured_llm.ainvoke(prompt)
        is_approved = eval_result.is_approved and (grounding_score >= 0.70)
        critique = eval_result.critique
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
        import sentry_sdk

        sentry_sdk.capture_exception(e)
        logger.error(f"Skeptic node evaluation failed: {e}")
        # Fail closed on evaluation failure: require high deterministic score to approve
        is_approved = grounding_score >= 0.85
        critique = (
            f"Automated skeptic LLM evaluation encountered an error ({e}). "
            f"Verification required deterministic grounding >= 0.85 (got {grounding_score:.2f})."
        )

    logger.info(
        f"Multi-Agent: Skeptic approval: {is_approved} (Grounding Score: {grounding_score:.2f})"
    )
    return {
        "is_approved": is_approved,
        "critique": critique,
        "grounding_score": grounding_score,
    }


def debate_router(state: DebateState) -> str:
    """Routes based on Skeptic approval or iteration limit."""
    if state.get("is_approved", False) or state.get("iterations", 0) >= DEBATE_MAX_ITERATIONS:
        return END
    return "writer"


def get_debate_workflow():
    workflow = StateGraph(DebateState)
    workflow.add_node("vector_specialist", vector_specialist_node)
    workflow.add_node("graph_specialist", graph_specialist_node)
    workflow.add_node("web_specialist", web_specialist_node)
    workflow.add_node("synthesizer", synthesizer_node)
    workflow.add_node("writer", writer_node)
    workflow.add_node("skeptic", skeptic_node)

    # Parallel retrieval across specialists
    workflow.add_edge(START, "vector_specialist")
    workflow.add_edge(START, "graph_specialist")
    workflow.add_edge(START, "web_specialist")

    workflow.add_edge("vector_specialist", "synthesizer")
    workflow.add_edge("graph_specialist", "synthesizer")
    workflow.add_edge("web_specialist", "synthesizer")

    workflow.add_edge("synthesizer", "writer")
    workflow.add_edge("writer", "skeptic")
    workflow.add_conditional_edges(
        "skeptic", debate_router, {"writer": "writer", END: END}
    )

    return workflow


async def mcp_agentic_debate(
    query: str, tenant_id: str, tool_settings: dict | None = None
) -> dict:
    """Entrypoint function to run the specialized multi-agent GraphRAG workflow."""
    logger.info(f"Starting Multi-Agent GraphRAG Workflow for query: {query}")

    workflow = get_debate_workflow()
    app = workflow.compile()

    initial_state = {
        "query": query,
        "tenant_id": tenant_id,
        "tool_settings": tool_settings or {},
        "iterations": 0,
        "vector_data": "",
        "graph_data": "",
        "web_data": "",
        "research_data": "",
        "draft": "",
        "critique": "",
        "grounding_score": 1.0,
        "is_approved": False,
    }

    # Run the graph asynchronously
    final_state = await app.ainvoke(initial_state)

    return {
        "results": [
            {
                "id": "multi_agent_result",
                "text": final_state.get("draft", "No draft produced."),
                "sources": ["Multi-Agent Verified GraphRAG"],
                "grounding_score": final_state.get("grounding_score", 1.0),
                "iterations": final_state.get("iterations", 1),
            }
        ]
    }
