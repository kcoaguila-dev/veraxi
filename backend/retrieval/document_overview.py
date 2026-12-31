"""Deterministic whole-document overview retrieval (structural + stratified + graph).

Solves global summarization / book-overview queries where standard top-k vector
similarity search returns fragmented body chunks. Uses metadata already written
during ingestion (``chunk_index``, ``page_number``, ``breadcrumb``, ``source``,
and Neo4j ``qdrant_point_ids``) with zero extra LLM calls.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import sentry_sdk
from backend.config import get_config
from backend.retrieval.merge_rank import VectorHit
from backend.storage.errors import QDRANT_ERRORS
from backend.storage.neo4j_client import Neo4jStorageClient
from backend.storage.qdrant_client import QdrantStorageClient

logger = logging.getLogger(__name__)

_NOISE_BOILERPLATE_RE = re.compile(
    r"(?:library of congress|cataloging-in-publication|internet archive|"
    r"kahle/austin|all rights reserved|printed in the united states|"
    r"isbn[-\s:]?\d|^\$?\d+(?:\.\d{2})?\s*(?:usd|cad|gbp|eur)?$|"
    r"^\d{4,}\s+[a-z]{2,5}(?:\s+\d+)+$)",
    re.IGNORECASE,
)
_TOC_RE = re.compile(r"\b(?:table of\s+)?contents\b", re.IGNORECASE)
_INTRO_RE = re.compile(
    r"\b(?:preface|introduction|foreword|executive summary)\b", re.IGNORECASE
)
_ANCHOR_RE = re.compile(
    r"\b(?:part\s+[ivx\d]+|chapter\s+\d+|preface|introduction|"
    r"conclusion|epilogue|contents|summary)\b",
    re.IGNORECASE,
)
_BACKMATTER_RE = re.compile(
    r"^(?:index|notes|endnotes|bibliography|references|appendix|"
    r"acknowledgments?|about the authors?)\b",
    re.IGNORECASE,
)
_TEMPORAL_ENTITY_RE = re.compile(
    r"^(?:"
    r"(?:the\s+)?(?:first|second|third|fourth|last|next|past|early|late|previous|following|\w+teenth|\w+tieth)\b"
    r".{0,30}\b(?:quarter|month|year|half|week|day|few)s?(?:'s)?\b"
    r"|(?:just\s+)?a\s+(?:day|week|month|quarter|year)\b.{0,25}\b(?:earlier|later|ago)\b"
    r"|(?:almost|nearly|about|around|over|under)\s+(?:a|an|one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s+(?:day|week|month|quarter|year)s?\b"
    r")",
    re.IGNORECASE,
)
_BOILERPLATE_ENTITY_NAMES = frozenset(
    {
        "notes",
        "index",
        "contents",
        "preface",
        "introduction",
        "appendix",
        "today",
        "the operating section",
        "the permissions department",
    }
)
_ALL_CAPS_DATE_RE = re.compile(r"^[A-Z][A-Z\s\-]*\d{4}$")


def _chunk_sort_key(chunk: dict[str, Any]) -> tuple[int, int, str]:
    payload = chunk.get("payload") or {}
    chunk_index = payload.get("chunk_index")
    page_number = payload.get("page_number")
    idx_val = int(chunk_index) if isinstance(chunk_index, (int, float)) else 10**9
    page_val = int(page_number) if isinstance(page_number, (int, float)) else 10**9
    return (idx_val, page_val, str(chunk.get("id") or ""))


def _is_noisy_breadcrumb(text: str) -> bool:
    """True when a breadcrumb is cover/price/ISBN/OCR noise rather than a heading."""
    cleaned = text.strip()
    if len(cleaned) < 3 or len(cleaned) > 140:
        return True
    if _NOISE_BOILERPLATE_RE.search(cleaned):
        return True
    alpha_count = sum(1 for ch in cleaned if ch.isalpha())
    if alpha_count < 3 or (alpha_count / len(cleaned)) < 0.45:
        return True
    tokens = cleaned.split()
    if len(tokens) >= 4:
        single_char_tokens = sum(1 for t in tokens if len(t) == 1)
        if single_char_tokens / len(tokens) > 0.45:
            return True
    return False


def _extract_outline(
    chunks: list[dict[str, Any]], max_sections: int = 45
) -> list[dict[str, Any]]:
    """Build a clean, full-span section outline from ``breadcrumb`` metadata."""
    sections: dict[str, dict[str, Any]] = {}
    ordered_keys: list[str] = []

    for chunk in chunks:
        payload = chunk.get("payload") or {}
        breadcrumb = str(payload.get("breadcrumb") or "").strip()
        if not breadcrumb or _is_noisy_breadcrumb(breadcrumb):
            continue
        page = payload.get("page_number")
        page_int = int(page) if isinstance(page, (int, float)) else None
        if breadcrumb not in sections:
            sections[breadcrumb] = {
                "section": breadcrumb,
                "first_page": page_int,
                "last_page": page_int,
                "chunk_count": 1,
            }
            ordered_keys.append(breadcrumb)
        else:
            entry = sections[breadcrumb]
            entry["chunk_count"] += 1
            if page_int is not None:
                if entry["first_page"] is None or page_int < entry["first_page"]:
                    entry["first_page"] = page_int
                if entry["last_page"] is None or page_int > entry["last_page"]:
                    entry["last_page"] = page_int

    total = len(ordered_keys)
    if total <= max_sections:
        return [sections[k] for k in ordered_keys]

    anchor_indices = {
        idx for idx, key in enumerate(ordered_keys) if _ANCHOR_RE.search(key)
    }
    chosen: set[int] = set()
    step = total / max_sections
    for i in range(max_sections):
        pos = min(total - 1, int((i + 0.5) * step))
        chosen.add(pos)

    if len(chosen) < max_sections:
        for idx in sorted(anchor_indices):
            if len(chosen) >= max_sections:
                break
            chosen.add(idx)

    return [sections[ordered_keys[idx]] for idx in sorted(chosen)]


def _is_substantive_front_chunk(chunk: dict[str, Any]) -> bool:
    payload = chunk.get("payload") or {}
    text = str(payload.get("text") or "").strip()
    if len(text) < 40:
        return False
    if _NOISE_BOILERPLATE_RE.search(text):
        return False
    alpha = sum(1 for ch in text if ch.isalpha())
    return (alpha / len(text)) >= 0.45


def _find_toc_start(sorted_chunks: list[dict[str, Any]], scan_limit: int) -> int | None:
    toc_start = next(
        (
            i
            for i in range(scan_limit)
            if _TOC_RE.search(
                str((sorted_chunks[i].get("payload") or {}).get("breadcrumb") or "")
            )
        ),
        None,
    )
    if toc_start is not None:
        return toc_start
    return next(
        (
            i
            for i in range(scan_limit)
            if _TOC_RE.match(
                str((sorted_chunks[i].get("payload") or {}).get("text") or "").strip()
            )
        ),
        None,
    )


def _pick_front_chunks(
    sorted_chunks: list[dict[str, Any]],
    front_limit: int,
    max_front: int,
    selected: list[int],
    seen: set[int],
) -> None:
    front_picked = 0
    for i in range(front_limit):
        if i in seen:
            continue
        if _is_substantive_front_chunk(sorted_chunks[i]):
            selected.append(i)
            seen.add(i)
            front_picked += 1
            if front_picked >= max_front:
                break
    if front_picked == 0:
        for i in range(min(len(sorted_chunks), max_front)):
            if i not in seen:
                selected.append(i)
                seen.add(i)


def _select_front_and_toc_chunks(
    sorted_chunks: list[dict[str, Any]],
    *,
    max_front: int = 4,
    max_toc: int = 8,
    max_intro: int = 3,
) -> tuple[list[int], int]:
    """Identify jacket/title, TOC, and intro chunk positions in opening pages."""
    total = len(sorted_chunks)
    if total == 0:
        return [], 0

    scan_limit = min(total, max(30, min(200, int(total * 0.15))))
    selected: list[int] = []
    seen: set[int] = set()

    # 1. Table of Contents chunks
    toc_start = _find_toc_start(sorted_chunks, scan_limit)

    toc_end = 0
    if toc_start is not None:
        toc_bc = str((sorted_chunks[toc_start].get("payload") or {}).get("breadcrumb") or "")
        for i in range(toc_start, min(scan_limit, toc_start + max_toc)):
            bc = str((sorted_chunks[i].get("payload") or {}).get("breadcrumb") or "")
            if i > toc_start and toc_bc and bc and bc != toc_bc and not _TOC_RE.search(bc):
                break
            selected.append(i)
            seen.add(i)
            toc_end = i + 1

    # 2. Substantive title / jacket overview chunks before TOC (or at start)
    front_limit = toc_start if toc_start is not None else min(scan_limit, 25)
    _pick_front_chunks(sorted_chunks, front_limit, max_front, selected, seen)

    # 3. Opening Preface / Introduction chunks right after TOC
    intro_picked = 0
    for i in range(toc_end, scan_limit):
        if i in seen:
            continue
        bc = str((sorted_chunks[i].get("payload") or {}).get("breadcrumb") or "")
        if _INTRO_RE.search(bc) and _is_substantive_front_chunk(sorted_chunks[i]):
            selected.append(i)
            seen.add(i)
            intro_picked += 1
            if intro_picked >= max_intro:
                break

    body_start = max(toc_end, (max(selected) + 1) if selected else 0)
    return sorted(selected), body_start


def _is_clean_prose(text: str) -> bool:
    """True when chunk text is readable prose (not OCR garbage or table rules)."""
    cleaned = text.strip()
    if len(cleaned) < 25:
        return False
    if "---|---" in cleaned or cleaned.count("|") > max(6, len(cleaned) // 25):
        return False
    alpha = sum(1 for ch in cleaned if ch.isalpha())
    if (alpha / len(cleaned)) < 0.55:
        return False
    tokens = cleaned.split()
    if len(tokens) >= 3:
        single_chars = sum(1 for t in tokens if len(t) == 1)
        if single_chars / len(tokens) > 0.35:
            return False
    return True


def _is_clean_entity_name(name: str) -> bool:
    """Filter out temporal phrases, OCR fragments, and boilerplate headings."""
    cleaned = name.strip()
    if len(cleaned) < 3:
        return False
    lower = cleaned.lower()
    if lower in _BOILERPLATE_ENTITY_NAMES or _TEMPORAL_ENTITY_RE.match(cleaned):
        return False
    if _ALL_CAPS_DATE_RE.match(cleaned):
        return False
    return not (cleaned.islower() and len(cleaned.split()) <= 2)


def _find_body_end(sorted_chunks: list[dict[str, Any]], body_start: int) -> int:
    """Exclude trailing Index / Notes / Bibliography using page-aware guard."""
    total = len(sorted_chunks)
    if total == 0:
        return 0
    pages = [
        int(p)
        for c in sorted_chunks
        if isinstance((p := (c.get("payload") or {}).get("page_number")), (int, float))
    ]
    max_page = max(pages) if pages else 0
    if max_page >= 20:
        page_cutoff = max_page * 0.65
        tail_guard = next(
            (
                i
                for i in range(body_start, total)
                if isinstance(
                    (pg := (sorted_chunks[i].get("payload") or {}).get("page_number")),
                    (int, float),
                )
                and pg >= page_cutoff
            ),
            max(body_start, int(total * 0.50)),
        )
    else:
        tail_guard = max(body_start, int(total * 0.50))

    for i in range(tail_guard, total):
        payload = sorted_chunks[i].get("payload") or {}
        bc = str(payload.get("breadcrumb") or "").strip()
        if bc and _BACKMATTER_RE.match(bc):
            return i
        first_line = str(payload.get("text") or "").strip().splitlines()[0].strip() if str(payload.get("text") or "").strip() else ""
        if first_line and _BACKMATTER_RE.fullmatch(first_line):
            return i
    return total


def _pick_best_in_stratum(
    chunks: list[dict[str, Any]], start: int, end: int
) -> int:
    """Prefer a substantive, clean prose chunk near the stratum midpoint."""
    mid = (start + end) // 2
    best_idx = mid
    best_score = -1000.0
    for idx in range(start, end):
        payload = chunks[idx].get("payload") or {}
        text = str(payload.get("text") or "").strip()
        length = len(text)
        is_table = bool(payload.get("is_table"))
        clean_bonus = 300 if _is_clean_prose(text) else -400
        dist_penalty = abs(idx - mid) / max(1, (end - start))
        score = clean_bonus + min(length, 600) - (150 if is_table else 0) - (dist_penalty * 80)
        if score > best_score:
            best_score = score
            best_idx = idx
    return best_idx


def _select_stratified_body_indices(
    sorted_chunks: list[dict[str, Any]],
    body_start: int,
    body_end: int,
    sample_count: int = 16,
    closing_count: int = 2,
) -> list[int]:
    """Select substantive chunks evenly across the body plus closing chunks."""
    if body_end <= body_start:
        return []
    span = body_end - body_start
    if span <= sample_count + closing_count:
        return list(range(body_start, body_end))

    chosen: list[int] = []
    seen: set[int] = set()
    main_end = max(body_start + 1, body_end - max(closing_count * 3, int(span * 0.05)))
    main_span = main_end - body_start
    step = main_span / max(1, sample_count)
    for i in range(sample_count):
        s_start = body_start + int(i * step)
        s_end = min(main_end, body_start + max(s_start - body_start + 1, int((i + 1) * step)))
        if s_end <= s_start:
            continue
        pos = _pick_best_in_stratum(sorted_chunks, s_start, s_end)
        if pos not in seen:
            chosen.append(pos)
            seen.add(pos)

    # Closing / conclusion chunks near body_end (must be clean prose)
    closing_picked = 0
    for pos in range(body_end - 1, main_end - 1, -1):
        if pos in seen:
            continue
        text = str((sorted_chunks[pos].get("payload") or {}).get("text") or "").strip()
        if len(text) >= 60 and _is_clean_prose(text):
            chosen.append(pos)
            seen.add(pos)
            closing_picked += 1
            if closing_picked >= closing_count:
                break

    return sorted(chosen)


def _select_focused_indices(
    sorted_chunks: list[dict[str, Any]], focus: str, max_chunks: int = 12
) -> list[int]:
    """Select chronological chunks matching ``focus`` on breadcrumb or text."""
    tokens = [t.lower() for t in re.findall(r"[a-zA-Z0-9]{2,}", focus)]
    if not tokens:
        return []

    scored: list[tuple[float, int]] = []
    for idx, chunk in enumerate(sorted_chunks):
        payload = chunk.get("payload") or {}
        bc = str(payload.get("breadcrumb") or "").lower()
        text = str(payload.get("text") or "").lower()
        bc_hits = sum(1 for tok in tokens if tok in bc)
        text_hits = sum(1 for tok in tokens if tok in text)
        if bc_hits == 0 and text_hits == 0:
            continue
        score = (bc_hits * 3.0) + text_hits + (2.0 if focus.lower() in bc else 0.0)
        scored.append((score, idx))

    if not scored:
        return []
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    best_score = scored[0][0]
    min_threshold = best_score * 0.5
    filtered = [pair for pair in scored if pair[0] >= min_threshold]
    top_indices = sorted(idx for _score, idx in filtered[:max_chunks])
    return top_indices


def _compact_chunk_text(text: str, max_chars: int, *, is_toc: bool = False) -> str:
    if is_toc:
        compacted = re.sub(r"[ \t]{2,}", " ", text)
        compacted = re.sub(r"\.{3,}", "...", compacted)
        compacted = re.sub(r"-{3,}", "---", compacted)
    else:
        compacted = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(compacted) > max_chars:
        return compacted[:max_chars].rstrip() + "..."
    return compacted


def _filter_entities(entities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        ent
        for ent in entities
        if _is_clean_entity_name(str(ent.get("name") or ""))
    ]


def _filter_relations(relations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        rel
        for rel in relations
        if _is_clean_entity_name(str(rel.get("from") or ""))
        and _is_clean_entity_name(str(rel.get("to") or ""))
    ]


def _page_range(chunks: list[dict[str, Any]]) -> list[int] | None:
    pages = [
        int(p)
        for c in chunks
        if isinstance((p := (c.get("payload") or {}).get("page_number")), (int, float))
    ]
    if not pages:
        return None
    return [min(pages), max(pages)]


def _fetch_graph_context(
    neo4j_client: Any,
    tenant_id: str,
    source_name: str,
    point_ids: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if neo4j_client is None:
        return [], []
    top_entities: list[dict[str, Any]] = []
    top_relations: list[dict[str, Any]] = []
    try:
        raw_entities = neo4j_client.get_source_top_entities(
            tenant_id=tenant_id,
            source_ids=[source_name],
            point_ids=point_ids,
            limit=15,
        )
        top_entities = _filter_entities(raw_entities)
    except (*QDRANT_ERRORS, RuntimeError, ValueError) as exc:
        sentry_sdk.capture_exception(exc)
        logger.warning("Failed fetching top entities for %s: %s", source_name, exc)

    if hasattr(neo4j_client, "get_source_top_relations"):
        try:
            raw_rels = neo4j_client.get_source_top_relations(
                tenant_id=tenant_id,
                source_ids=[source_name],
                point_ids=point_ids,
                limit=20,
            )
            top_relations = _filter_relations(raw_rels)[:15]
        except (*QDRANT_ERRORS, RuntimeError, ValueError) as exc:
            sentry_sdk.capture_exception(exc)
            logger.warning("Failed fetching top relations for %s: %s", source_name, exc)
    return top_entities, top_relations


def _select_overview_indices(
    sorted_chunks: list[dict[str, Any]],
    *,
    focus: str | None,
    front_count: int,
    sample_count: int,
) -> list[int]:
    if focus and focus.strip():
        focused = _select_focused_indices(sorted_chunks, focus.strip())
        if focused:
            return focused

    total = len(sorted_chunks)
    if total <= front_count + sample_count:
        return list(range(total))

    front_indices, body_start = _select_front_and_toc_chunks(
        sorted_chunks, max_front=front_count
    )
    body_end = _find_body_end(sorted_chunks, body_start)
    body_indices = _select_stratified_body_indices(
        sorted_chunks, body_start, body_end, sample_count=sample_count
    )
    return sorted(set(front_indices) | set(body_indices))


def _summarize_single_source(
    source_name: str,
    chunks: list[dict[str, Any]],
    *,
    tenant_id: str,
    neo4j_client: Any,
    front_count: int,
    sample_count: int,
    max_chars_per_chunk: int,
    focus: str | None = None,
    max_total_chars: int = 16000,
) -> tuple[dict[str, Any], list[VectorHit]]:
    sorted_chunks = sorted(chunks, key=_chunk_sort_key)
    _, body_start = _select_front_and_toc_chunks(
        sorted_chunks, max_front=front_count
    )
    body_end = _find_body_end(sorted_chunks, body_start)
    outline = _extract_outline(sorted_chunks[:body_end])
    selected_indices = _select_overview_indices(
        sorted_chunks,
        focus=focus,
        front_count=front_count,
        sample_count=sample_count,
    )
    sampled = [sorted_chunks[i] for i in selected_indices]
    point_ids = [str(c.get("id") or "") for c in sampled if c.get("id")]

    top_entities, top_relations = _fetch_graph_context(
        neo4j_client, tenant_id, source_name, point_ids
    )

    sampled_records: list[dict[str, Any]] = []
    hits: list[VectorHit] = []
    used_chars = 0
    for chunk in sampled:
        payload = dict(chunk.get("payload") or {})
        bc = str(payload.get("breadcrumb") or "")
        is_toc = bool(_TOC_RE.search(bc))
        excerpt = _compact_chunk_text(
            str(payload.get("text") or ""),
            max_chars_per_chunk,
            is_toc=is_toc,
        )
        if used_chars + len(excerpt) > max_total_chars and sampled_records:
            break
        used_chars += len(excerpt)
        sampled_records.append(
            {
                "chunk_index": payload.get("chunk_index"),
                "page_number": payload.get("page_number"),
                "breadcrumb": payload.get("breadcrumb"),
                "text": excerpt,
            }
        )
        hit_payload = {
            "source": payload.get("source") or source_name,
            "document_id": payload.get("document_id"),
            "chunk_index": payload.get("chunk_index"),
            "page_number": payload.get("page_number"),
            "breadcrumb": payload.get("breadcrumb"),
            "text": excerpt,
        }
        hits.append(
            VectorHit(
                id=str(chunk.get("id") or f"overview-{len(hits)}"),
                score=1.0,
                payload=hit_payload,
            )
        )

    summary: dict[str, Any] = {
        "source": source_name,
        "total_chunks": len(sorted_chunks),
        "page_range": _page_range(sorted_chunks),
        "outline": outline,
        "top_entities": top_entities,
        "top_relations": top_relations,
        "sampled_chunks": sampled_records,
    }
    if focus and focus.strip():
        summary["focus"] = focus.strip()
    return summary, hits


def format_overview_markdown(overview: dict[str, Any]) -> str:
    """Render a compact, token-budgeted Markdown digest for all overview sources."""
    sources = overview.get("sources") or []
    if not sources:
        return "No matching document sources found."

    parts: list[str] = []
    for src in sources:
        name = src.get("source") or "Unknown Document"
        total = src.get("total_chunks") or 0
        pr = src.get("page_range")
        page_str = f"pp. {pr[0]}–{pr[1]}" if isinstance(pr, list) and len(pr) == 2 else "pages N/A"
        header = f"### Document: {name} ({total} chunks, {page_str})"
        if src.get("focus"):
            header += f" — Focus: {src['focus']}"
        parts.append(header)

        outline = src.get("outline") or []
        if outline:
            outline_items = []
            for entry in outline:
                sec = entry.get("section") or ""
                fp, lp = entry.get("first_page"), entry.get("last_page")
                pg = f"p.{fp}" if fp == lp and fp is not None else (
                    f"pp.{fp}-{lp}" if fp is not None and lp is not None else ""
                )
                outline_items.append(f"{sec} ({pg})" if pg else sec)
            parts.append("**Full-Span Outline:** " + " | ".join(outline_items))

        entities = src.get("top_entities") or []
        if entities:
            ent_str = ", ".join(str(e.get("name")) for e in entities[:10] if e.get("name"))
            if ent_str:
                parts.append(f"**Key Entities:** {ent_str}")

        relations = src.get("top_relations") or []
        if relations:
            rel_str = "; ".join(
                f"{r.get('from')} -[{r.get('relation')}]-> {r.get('to')}"
                for r in relations[:10]
                if r.get("from") and r.get("relation") and r.get("to")
            )
            if rel_str:
                parts.append(f"**Key Relationships:** {rel_str}")

        chunks = src.get("sampled_chunks") or []
        if chunks:
            parts.append("**Chronological Excerpts:**")
            for ch in chunks:
                pg = ch.get("page_number")
                bc = ch.get("breadcrumb")
                loc = f"p. {pg}" if pg is not None else "p. ?"
                if bc:
                    loc += f" | {bc}"
                parts.append(f"- [{name}, {loc}]: {ch.get('text', '')}")

    formatted = "\n\n".join(parts)
    if len(formatted) > 14000:
        return formatted[:13997].rstrip() + "..."
    return formatted


def build_document_overview(
    tenant_id: str,
    source_ids: list[str],
    *,
    qdrant_client: Any = None,
    neo4j_client: Any = None,
    collection_name: str | None = None,
    front_count: int = 4,
    sample_count: int = 16,
    max_chars_per_chunk: int = 750,
    focus: str | None = None,
) -> tuple[dict[str, Any], list[VectorHit]]:
    """Build deterministic structural + stratified overview for ``source_ids``."""
    clean_ids = [str(s).strip() for s in (source_ids or []) if s and str(s).strip()]
    if not clean_ids:
        return {"tenant_id": tenant_id, "sources": []}, []

    cfg = get_config()
    eff_collection = collection_name or cfg.qdrant_collection_name
    eff_qdrant = qdrant_client or QdrantStorageClient.from_config(cfg)
    eff_neo4j = neo4j_client or Neo4jStorageClient.from_config(cfg)
    should_close_neo4j = neo4j_client is None

    try:
        all_chunks = eff_qdrant.scroll_source_chunks(
            eff_collection, tenant_id, clean_ids
        )
        by_source: dict[str, list[dict[str, Any]]] = {}
        for chunk in all_chunks:
            payload = chunk.get("payload") or {}
            src = str(payload.get("source") or payload.get("document_id") or clean_ids[0])
            by_source.setdefault(src, []).append(chunk)

        summaries: list[dict[str, Any]] = []
        all_hits: list[VectorHit] = []
        for src_name, src_chunks in by_source.items():
            summary, hits = _summarize_single_source(
                src_name,
                src_chunks,
                tenant_id=tenant_id,
                neo4j_client=eff_neo4j,
                front_count=front_count,
                sample_count=sample_count,
                max_chars_per_chunk=max_chars_per_chunk,
                focus=focus,
            )
            summaries.append(summary)
            all_hits.extend(hits)

        return {"tenant_id": tenant_id, "sources": summaries}, all_hits
    finally:
        if should_close_neo4j and hasattr(eff_neo4j, "close"):
            try:
                eff_neo4j.close()
            except (OSError, RuntimeError) as exc:
                logger.debug("Failed closing Neo4j client after overview: %s", exc)
