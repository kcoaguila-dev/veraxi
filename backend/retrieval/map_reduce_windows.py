"""Pure chapter-window builder for Deep Mode Map-Reduce book summarization.

Lives in ``backend/retrieval/`` so it can reuse :mod:`backend.retrieval.document_overview`
and :class:`backend.retrieval.merge_rank.VectorHit` without importing from
``mcp_server/``.
"""

from __future__ import annotations

from typing import Any

from backend.retrieval.document_overview import _compact_chunk_text, _is_clean_prose
from backend.retrieval.merge_rank import VectorHit


def _window_sections(window_chunks: list[dict[str, Any]], limit: int = 8) -> list[str]:
    seen: set[str] = set()
    sections: list[str] = []
    for chunk in window_chunks:
        bc = str((chunk.get("payload") or {}).get("breadcrumb") or "").strip()
        if bc and bc not in seen:
            seen.add(bc)
            sections.append(bc)
            if len(sections) >= limit:
                break
    return sections


def _window_page_bounds(window_chunks: list[dict[str, Any]]) -> tuple[int | None, int | None]:
    pages = [
        int(p)
        for c in window_chunks
        if isinstance((p := (c.get("payload") or {}).get("page_number")), (int, float))
    ]
    if not pages:
        return None, None
    return min(pages), max(pages)


def build_chapter_windows(
    sorted_chunks: list[dict[str, Any]],
    body_start: int,
    body_end: int,
    *,
    max_windows: int = 8,
    chars_per_window: int = 4000,
) -> list[dict[str, Any]]:
    """Partition body chunks into ``max_windows`` chronological synthesis windows."""
    if body_end <= body_start:
        return []

    body = sorted_chunks[body_start:body_end]
    total = len(body)
    num_windows = min(max(1, max_windows), total)
    step = total / num_windows
    windows: list[dict[str, Any]] = []

    for w_idx in range(num_windows):
        w_start = int(w_idx * step)
        w_end = total if w_idx == num_windows - 1 else int((w_idx + 1) * step)
        slice_chunks = body[w_start:w_end]
        if not slice_chunks:
            continue

        # Pick clean prose chunks evenly spaced inside this window up to chars_per_window
        prose_candidates = [
            c for c in slice_chunks if _is_clean_prose(str((c.get("payload") or {}).get("text") or ""))
        ] or slice_chunks

        chosen: list[tuple[dict[str, Any], str]] = []
        used_chars = 0
        stride = max(1, len(prose_candidates) // 10)
        for c in prose_candidates[::stride]:
            p = c.get("payload") or {}
            excerpt = _compact_chunk_text(str(p.get("text") or ""), 550)
            if used_chars + len(excerpt) > chars_per_window and chosen:
                break
            chosen.append((c, excerpt))
            used_chars += len(excerpt)

        if not chosen:
            c0 = prose_candidates[0]
            chosen.append((c0, _compact_chunk_text(str((c0.get("payload") or {}).get("text") or ""), 550)))

        page_start, page_end = _window_page_bounds(slice_chunks)
        sections = _window_sections(slice_chunks)
        excerpts_lines: list[str] = []
        hits: list[VectorHit] = []
        for c, excerpt in chosen:
            p = dict(c.get("payload") or {})
            src = p.get("source") or p.get("document_id") or "Document"
            pg = p.get("page_number")
            loc = f"p. {pg}" if pg is not None else "p. ?"
            excerpts_lines.append(f"- [{src}, {loc}]: {excerpt}")
            hits.append(
                VectorHit(
                    id=str(c.get("id") or f"win-{w_idx}-{len(hits)}"),
                    score=1.0,
                    payload={**p, "text": excerpt},
                )
            )

        windows.append(
            {
                "window_index": w_idx + 1,
                "page_start": page_start,
                "page_end": page_end,
                "sections": sections,
                "excerpts_text": "\n".join(excerpts_lines),
                "hits": hits,
            }
        )

    return windows
