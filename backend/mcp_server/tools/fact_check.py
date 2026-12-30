"""Native fact-check proof engine for Veraxi MCP server."""

import logging

from neo4j.exceptions import DriverError, Neo4jError
import re
from typing import Any

from backend.evaluation.grounding import evaluate_groundedness
from backend.evaluation.lexical import (
    get_stopwords,
    is_meaningful_token,
    pretokenize_cjk,
    stem_word,
)
from backend.ingestion.document_parser import extract_verbatim_quote
from backend.mcp_server.tools.query_graph import query_graph
from backend.mcp_server.tools.search_vectors import search_vectors
from backend.retrieval.merge_rank import merge_rank

logger = logging.getLogger(__name__)


def _compute_fallback_grounding(
    claim: str, evidence: str, sources: list[str] | None = None
) -> float:
    """Deterministic token-level overlap score with light stemming and source awareness."""
    source_text = " ".join(sources or []).lower()
    full_evidence = f"{evidence} {source_text}".lower()
    evidence_tokens = set(re.findall(r"\w+", pretokenize_cjk(full_evidence)))

    stopwords = get_stopwords(text=f"{claim} {full_evidence}", include_negations=False)
    claim_tokens = [
        w.lower()
        for w in re.findall(r"\w+", pretokenize_cjk(claim))
        if is_meaningful_token(w)
    ]
    meaningful = [w for w in claim_tokens if w not in stopwords]
    if not meaningful:
        return 1.0

    matches = 0
    for w in meaningful:
        st = stem_word(w)
        if w in evidence_tokens or (st and any(st in ew for ew in evidence_tokens)):
            matches += 1
    return round(matches / max(1, len(meaningful)), 2)


def _retrieve_fact_check_hits(claim: str, top_k: int, tenant_id: str) -> list[Any]:
    """Retrieve fused vector and graph hits for the claim via shared hybrid_retrieve."""
    from backend.mcp_server.tools.hybrid_retrieve import hybrid_retrieve

    return hybrid_retrieve(
        query_text=claim[:400],
        limit=top_k,
        max_hops=2,
        tenant_id=tenant_id,
        search_vectors_fn=search_vectors,
        query_graph_fn=query_graph,
        merge_rank_fn=merge_rank,
    )


def _extract_evidence_from_hits(
    claim: str, hits: list[Any]
) -> tuple[str, list[dict[str, Any]]]:
    """Extract context text and structured evidence records from retrieved hits."""
    context_chunks = []
    evidence_records = []

    for h in hits:
        if hasattr(h, "payload"):
            payload = getattr(h, "payload", {}) or {}
        elif isinstance(h, dict):
            payload = h.get("payload", h) if "payload" in h else h
        else:
            payload = {}
        chunk_text = payload.get("text", "")
        if not chunk_text:
            continue
        page_num = payload.get("page_number")
        source = (
            payload.get("source")
            or payload.get("document_id")
            or "Unknown Document"
        )
        breadcrumb = payload.get("breadcrumb")
        is_table = bool(payload.get("is_table"))

        header_prefix = f"[Document: {source}"
        if page_num:
            header_prefix += f" | Page: {page_num}"
        if breadcrumb:
            header_prefix += f" | Section: {breadcrumb}"
        header_prefix += "]\n"
        context_chunks.append(header_prefix + chunk_text)

        quote = extract_verbatim_quote(claim, chunk_text, max_words=35)
        evidence_records.append(
            {
                "id": getattr(h, "id", None),
                "score": getattr(h, "score", None),
                "source": source,
                "page": page_num,
                "breadcrumb": breadcrumb,
                "is_table": is_table,
                "verbatim_quote": quote,
                "chunk_text": chunk_text,
            }
        )

    context = "\n---\n".join(context_chunks) if context_chunks else ""
    return context, evidence_records


def perform_fact_check(
    claim: str,
    min_score: float = 0.8,
    *, tenant_id: str,
    peek: bool = True,
    top_k: int = 3,
) -> dict[str, Any]:
    """
    Evaluates factual groundedness of a claim against the repository knowledge base.
    Extracts verbatim sub-sentence quotes, page numbers, and returns proof data and markdown.
    """
    if not claim or not claim.strip():
        return {
            "score": 0.0,
            "min_score": min_score,
            "passed": False,
            "error": "Empty claim provided.",
            "evidence": [],
            "markdown": "❌ **Fact Check Error:** Empty claim provided.",
        }

    evidence_records: list[dict] = []
    context = ""

    try:
        hits = _retrieve_fact_check_hits(claim, top_k, tenant_id)
        context, evidence_records = _extract_evidence_from_hits(claim, hits)
    except (DriverError, Neo4jError, OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as exc:
        logger.debug(f"Failed to retrieve vector context for fact check: {exc}")

    if not context or not evidence_records:
        # If no supporting evidence passages were retrieved, the claim is unsupported by definition.
        # DO NOT fall back to context = claim, which caused false 100% passes.
        status_badge = "🔴 **FACT CHECK FAILED [Disputed or unverified claims]**"
        md_lines = [
            "### 🛡️ VERAXI FORENSIC FACT-CHECK PROOF CARD",
            f'> **Claim:** *"{claim}"*',
            "",
            f"- **Verification:** {status_badge}",
            f"- **Grounding Score:** `0.00` (Required Threshold: `{min_score:.2f}`)",
            "",
            "#### 📑 Forensic Evidence Citations (0 passages retrieved)",
            "| # | Document | Location | Verbatim Proof Quote |",
            "|---|---|---|---|",
            "",
            "> ⚠️ *No relevant evidence passages were retrieved from the knowledge base to support this claim.*",
        ]
        return {
            "score": 0.0,
            "min_score": min_score,
            "passed": False,
            "error": "No supporting evidence retrieved from knowledge base.",
            "evidence": [],
            "markdown": "\n".join(md_lines),
        }

    score = None
    try:
        score = evaluate_groundedness(
            response_text=claim,
            context_text=context,
            method="deterministic",
            require_byok=True,
        )
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as exc:
        logger.debug(f"Deterministic grounding evaluation failed, using fallback: {exc}")

    if score is None:
        source_names = [ev.get("source", "") for ev in evidence_records]
        score = _compute_fallback_grounding(claim, context, source_names)

    passed = score >= min_score

    # Construct Markdown Proof Card
    status_badge = (
        "🟢 **FACT CHECK PASSED [Factual alignment confirmed]**"
        if passed
        else "🔴 **FACT CHECK FAILED [Disputed or unverified claims]**"
    )

    md_lines = [
        "### 🛡️ VERAXI FORENSIC FACT-CHECK PROOF CARD",
        f'> **Claim:** *"{claim}"*',
        "",
        f"- **Verification:** {status_badge}",
        f"- **Grounding Score:** `{score:.2f}` (Required Threshold: `{min_score:.2f}`)",
        "",
        f"#### 📑 Forensic Evidence Citations ({len(evidence_records)} passages retrieved)",
        "| # | Document | Location | Verbatim Proof Quote |",
        "|---|---|---|---|",
    ]

    for idx, ev in enumerate(evidence_records, start=1):
        src = ev["source"]
        if len(src) > 50:
            src = src[:47] + "..."
        page_str = f"Page {ev['page']}" if ev.get("page") else "N/A"
        quote_str = (
            f"*\"{ev['verbatim_quote']}\"*" if ev.get("verbatim_quote") else "N/A"
        )
        md_lines.append(f"| **{idx}** | *{src}* | **{page_str}** | {quote_str} |")

    card_markdown = "\n".join(md_lines)
    result_data = {
        "score": score,
        "min_score": min_score,
        "passed": passed,
        "evidence": evidence_records,
        "markdown": card_markdown,
    }
    return result_data
