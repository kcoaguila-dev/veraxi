"""Deterministic office artifact envelope extraction, slide parsing, and delivery helpers."""

import json
from backend.storage.errors import SERVICE_BOUNDARY_ERRORS
import re
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage

from backend.mcp_server.orchestrator import (
    _OFFICE_ARTIFACT_FORMATS,
    _SLIDE_INTENT_CREATE_RE,
    _SLIDE_INTENT_EXPLICIT_RE,
    _current_turn_messages,
    _latest_human_text,
)

def _detect_office_artifact_intent(messages: Sequence[BaseMessage]) -> str | None:
    """Return ``"pptx"`` when the latest user message asks for slides.

    Intent is deliberately narrow: an explicit deck format/name
    (``slide deck``, ``pptx``, ``PowerPoint``) or a creation verb near
    ``slide``/``presentation``. Questions *about* slides do not match,
    so ordinary chat never gets a forced tool directive.
    """
    text = _latest_human_text(messages).lower()
    if not text:
        return None
    if _SLIDE_INTENT_CREATE_RE.search(text):
        return "pptx"
    question_like = "?" in text or text.startswith(
        ("what", "how", "why", "when", "explain", "tell me about")
    )
    if not question_like and _SLIDE_INTENT_EXPLICIT_RE.search(text):
        return "pptx"
    return None


def _tool_names(tools_list: list) -> set[str]:
    names: set[str] = set()
    for tool in tools_list:
        if not isinstance(tool, dict):
            continue
        fn = tool.get("function")
        if isinstance(fn, dict) and isinstance(fn.get("name"), str):
            names.add(fn["name"])
    return names


_FENCED_JSON_RE = re.compile(r"```json\s*\n(.*?)\n```", re.DOTALL)


def _is_office_envelope(obj: Any) -> bool:
    if not isinstance(obj, dict):
        return False
    if obj.get("format") not in _OFFICE_ARTIFACT_FORMATS:
        return False
    return any(key in obj for key in ("slides", "sheets", "sections", "content"))


def _office_envelope_from_block(block: str) -> dict | None:
    match = _FENCED_JSON_RE.fullmatch(block.strip())
    if not match:
        return None
    try:
        obj = json.loads(match.group(1))
    except SERVICE_BOUNDARY_ERRORS:
        return None
    return obj if _is_office_envelope(obj) else None


def _blocks_from_artifact_payload(artifact: Any) -> list[str]:
    blocks: list[str] = []
    if not isinstance(artifact, (list, tuple)):
        return blocks
    for entry in artifact:
        if not isinstance(entry, dict):
            continue
        payload = entry.get("payload")
        if isinstance(payload, dict):
            block = payload.get("artifact_block")
            if isinstance(block, str) and _office_envelope_from_block(block):
                blocks.append(block)
    return blocks


def _blocks_from_content(content: Any) -> list[str]:
    if not isinstance(content, str):
        return []
    blocks: list[str] = []
    for match in _FENCED_JSON_RE.finditer(content):
        block = match.group(0)
        if _office_envelope_from_block(block):
            blocks.append(block)
    return blocks


def _extract_office_artifact_blocks(messages: Sequence[BaseMessage]) -> list[str]:
    """Exact ```json blocks produced by create_office_artifact this turn.

    The canonical source is the ToolMessage artifact payload, which
    carries the block verbatim; message content is a fallback for
    transports that flatten the payload into text.
    """
    blocks: list[str] = []
    for message in _current_turn_messages(messages):
        candidates = _blocks_from_artifact_payload(
            getattr(message, "artifact", None)
        ) + _blocks_from_content(getattr(message, "content", None))
        for block in candidates:
            if block not in blocks:
                blocks.append(block)
    return blocks


def _strip_office_envelope_blocks(content: str, keep: str) -> str:
    def _replace(match: re.Match) -> str:
        block = match.group(0)
        if block == keep or not _office_envelope_from_block(block):
            return block
        return ""

    return _FENCED_JSON_RE.sub(_replace, content).strip()


def _envelope_slide_titles(block: str) -> list[str]:
    envelope = _office_envelope_from_block(block)
    if not envelope:
        return []
    slides = envelope.get("slides")
    if not isinstance(slides, list):
        return []
    return [
        str(slide["title"])
        for slide in slides
        if isinstance(slide, dict) and slide.get("title")
    ]


def _deck_ready_summary(titles: list[str]) -> str:
    listed = ", ".join(
        f"slide {i} says '{title}'" for i, title in enumerate(titles, 1)
    )
    return f"Your {len(titles)}-slide deck is ready: {listed}."


def _ensure_office_artifact_blocks(content: str, blocks: list[str]) -> str:
    """Deterministically attach tool-produced blocks to the final reply.

    The LLM only has to write the summary: a block it omitted is
    appended verbatim, a block it altered (a different office envelope)
    is replaced by the exact tool output, and a prose slide outline is
    collapsed to a concise deck-ready summary so the chat does not
    show the deck twice (once as prose, once as the artifact card).
    """
    result = content
    for block in blocks:
        if block in result:
            continue
        result = _strip_office_envelope_blocks(result, keep=block)
        titles = _envelope_slide_titles(block)
        if titles and _parse_markdown_slides(result):
            result = _deck_ready_summary(titles)
        result = f"{result.rstrip()}\n\n{block}" if result.strip() else block
    return result


_SLIDE_HEADING_RE = re.compile(
    r"^\s{0,3}(?:#{1,6}\s*)?(?:\*\*)?slide\s+(\d+)\s*(?:\*\*)?"
    r"\s*(?:[:.\-–—]\s*)?(.*)$",
    re.IGNORECASE,
)
_BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)$")


def _parse_markdown_slides(content: str) -> list[dict] | None:
    """Parse ``Slide 1: …`` style prose into a slides spec, or None.

    Requires at least two slide headings — a single heading is an
    ordinary document outline, not a deck the model forgot to build.
    """
    segments: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    for line in content.splitlines():
        heading = _SLIDE_HEADING_RE.match(line)
        if heading:
            current = (heading.group(2).strip(), [])
            segments.append(current)
            continue
        if current is None:
            continue
        text = line.strip().strip("*").strip()
        if not text:
            continue
        bullet = _BULLET_RE.match(line)
        current[1].append(bullet.group(1).strip() if bullet else text)
    if len(segments) < 2:
        return None
    slides: list[dict] = []
    for title, lines in segments:
        if not title and lines:
            title, lines = lines[0], lines[1:]
        if not title:
            return None
        slide: dict[str, Any] = {"title": title}
        if lines:
            slide["bullets"] = lines
        slides.append(slide)
    return slides


def _build_markdown_slide_block(content: str) -> str | None:
    """Safety net: build the pptx block for prose slides, or None."""
    slides = _parse_markdown_slides(content)
    if not slides:
        return None
    from backend.mcp_server.tool_dispatch import _build_office_artifact

    result = _build_office_artifact(
        {"format": "pptx", "title": "Presentation", "spec": {"slides": slides}}
    )
    block = result.get("block")
    return block if isinstance(block, str) else None


def _apply_deterministic_artifact_delivery(
    response: AIMessage, messages: Sequence[BaseMessage]
) -> None:
    """Guarantee the final AIMessage carries a valid artifact block."""
    if not isinstance(response.content, str):
        return
    if getattr(response, "tool_calls", None):
        return
    blocks = _extract_office_artifact_blocks(messages)
    if blocks:
        response.content = _ensure_office_artifact_blocks(response.content, blocks)
        return
    fallback_block = _build_markdown_slide_block(response.content)
    if fallback_block:
        titles = _envelope_slide_titles(fallback_block)
        summary = _deck_ready_summary(titles) if titles else "Your deck is ready."
        response.content = f"{summary}\n\n{fallback_block}"


MAX_CODE_TOOL_ROUNDS = 6
MAX_DOC_TOOL_ROUNDS = 3


