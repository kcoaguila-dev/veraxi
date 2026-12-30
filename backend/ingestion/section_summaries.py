"""Opt-in collapsed-tree section summary generation during document ingestion.

When ``INGEST_SECTION_SUMMARIES_ENABLED=true``, groups ingested leaf chunks
into up to 12 chronological sections (aligned to ``breadcrumb`` boundaries),
generates a concise 2-3 sentence summary per section, embeds it into Qdrant
with ``chunk_type="section_summary"``, and links its point IDs back to the
document's Neo4j entity nodes (preserving ADR-0002 bidirectional linking).
"""

from __future__ import annotations
from backend.storage.errors import SERVICE_BOUNDARY_ERRORS

import logging
from typing import Any

import sentry_sdk

from backend.ingestion.chunk_embed import embed_text, embed_text_sparse

logger = logging.getLogger(__name__)


def _group_chunks_into_sections(
    chunks: list[tuple[str, str, dict[str, Any]]],
    max_sections: int = 12,
    min_chunks_per_section: int = 8,
) -> list[dict[str, Any]]:
    """Group ``(text, point_id, payload)`` tuples into chronological sections."""
    if len(chunks) < min_chunks_per_section:
        return []

    target_size = max(min_chunks_per_section, len(chunks) // max_sections)
    sections: list[dict[str, Any]] = []
    current_texts: list[str] = []
    current_pages: list[int] = []
    current_bc = ""

    for text, _pid, payload in chunks:
        bc = str(payload.get("breadcrumb") or "").strip()
        pg = payload.get("page_number")
        if (
            len(current_texts) >= target_size
            and bc
            and bc != current_bc
            and len(sections) < max_sections - 1
        ):
            sections.append(
                {
                    "breadcrumb": current_bc or bc,
                    "page_number": min(current_pages) if current_pages else None,
                    "text": "\n".join(current_texts)[:6000],
                }
            )
            current_texts = []
            current_pages = []
            current_bc = bc

        if not current_bc and bc:
            current_bc = bc
        current_texts.append(text)
        if isinstance(pg, (int, float)):
            current_pages.append(int(pg))

    if current_texts:
        sections.append(
            {
                "breadcrumb": current_bc or "Section Summary",
                "page_number": min(current_pages) if current_pages else None,
                "text": "\n".join(current_texts)[:6000],
            }
        )
    return sections[:max_sections]


def _summarize_section_text(section_text: str, breadcrumb: str, cfg: Any) -> str:
    """Generate a concise 2-3 sentence section summary via OpenAI-compatible LLM."""
    from openai import OpenAI

    client_args = cfg.get_llm_client_args() if hasattr(cfg, "get_llm_client_args") else {}
    if not client_args.get("api_key") and getattr(cfg, "llm_api_key", None):
        client_args["api_key"] = cfg.llm_api_key
    client = OpenAI(**client_args)
    resp = client.chat.completions.create(
        model=getattr(cfg, "llm_model_name", "gpt-4o-mini"),
        messages=[
            {
                "role": "system",
                "content": (
                    "Summarize the following document section in 2-3 dense, factual sentences, "
                    "highlighting core concepts and named entities/case studies."
                ),
            },
            {
                "role": "user",
                "content": f"Section: {breadcrumb}\n\n{section_text}",
            },
        ],
        max_tokens=220,
        temperature=0.2,
    )
    return (resp.choices[0].message.content or "").strip()


def generate_and_insert_section_summaries(
    chunks_with_ids: list[tuple[str, str, dict[str, Any]]],
    *,
    source: str,
    document_id: str,
    file_hash: str,
    tenant_id: str,
    collection_name: str,
    qdrant: Any,
    neo4j: Any,
    cfg: Any,
    entity_ids: list[str] | None = None,
) -> list[str]:
    """Build, embed, insert, and link collapsed-tree section summaries."""
    sections = _group_chunks_into_sections(chunks_with_ids)
    if not sections:
        return []

    vectors: list[list[float]] = []
    sparse_vectors: list[dict[str, Any]] = []
    payloads: list[dict[str, Any]] = []
    clean_entity_ids = [str(eid) for eid in (entity_ids or []) if eid]

    for idx, sec in enumerate(sections):
        try:
            summary_text = _summarize_section_text(
                sec["text"], sec["breadcrumb"], cfg
            )
            if not summary_text:
                continue
            vec = embed_text(summary_text)
            s_vec = embed_text_sparse(summary_text)
        except SERVICE_BOUNDARY_ERRORS as exc:
            sentry_sdk.capture_exception(exc)
            logger.warning("Section summary skipped for %s (%s): %s", source, idx, exc)
            continue

        payload: dict[str, Any] = {
            "text": summary_text,
            "source": source,
            "document_id": document_id,
            "source_type": "section_summary",
            "chunk_type": "section_summary",
            "file_hash": file_hash,
            "breadcrumb": sec["breadcrumb"],
            "section_index": idx,
        }
        if sec.get("page_number") is not None:
            payload["page_number"] = sec["page_number"]
        if clean_entity_ids:
            payload["neo4j_node_ids"] = clean_entity_ids
        vectors.append(vec)
        sparse_vectors.append(s_vec)
        payloads.append(payload)

    if not payloads:
        return []

    summary_pids = qdrant.insert_points(
        collection_name, vectors, sparse_vectors, payloads, tenant_id=tenant_id
    )

    if clean_entity_ids and summary_pids and neo4j is not None:
        try:
            neo4j.execute_write(
                """
                MATCH (n:Entity {tenant_id: $tenant_id})
                WHERE n.id IN $entity_ids
                SET n.qdrant_point_ids = reduce(
                    acc = coalesce(n.qdrant_point_ids, []),
                    pid IN $summary_pids |
                    CASE WHEN pid IN acc THEN acc ELSE acc + pid END
                )
                """,
                {
                    "tenant_id": tenant_id,
                    "entity_ids": clean_entity_ids,
                    "summary_pids": [str(p) for p in summary_pids],
                },
            )
        except Exception as exc:
            sentry_sdk.capture_exception(exc)
            try:
                qdrant.delete_points(collection_name, summary_pids)
            except Exception as rb_exc:  # noqa: BLE001 — compensating rollback must never mask original exception (reports to Sentry)
                sentry_sdk.capture_exception(rb_exc)
                logger.error(
                    "Compensating rollback of section summary Qdrant points failed: %s",
                    rb_exc,
                )
            raise
    return summary_pids
