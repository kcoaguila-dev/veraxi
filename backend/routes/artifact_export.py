"""Artifact export schemas, office envelope unwrapping, and binary builders."""

import json
import re

from backend.routes.artifacts import EXPORT_CONTENT_TYPES, MAX_TITLE_CHARS
from backend.services.office_export import (
    export_docx,
    export_pdf,
    export_pptx,
    export_xlsx,
    spec_to_markdown,
)
from fastapi import HTTPException
from pydantic import BaseModel


class ExportArtifactRequest(BaseModel):
    """Body of POST /api/artifacts/export.

    ``format`` picks the Office/PDF exporter; ``content`` is the
    artifact text (Markdown/HTML/CSV per ``content_type``) and
    ``spec`` an optional structured JSON spec (sections / sheets /
    slides) the DOCX/XLSX/PPTX builders render directly. With
    ``content_type="json"`` and no explicit ``spec``, the content
    itself is parsed as the spec.
    """

    format: str
    title: str = ""
    content: str = ""
    content_type: str = "markdown"
    spec: dict | None = None


def _safe_export_filename(title: str, extension: str) -> str:
    """Build an attachment filename from an artifact title, stripped
    of path separators, quotes, and anything else that could break
    out of the Content-Disposition header or a filesystem path."""
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", title or "").strip("._")
    base = base[:80].strip("._") or "artifact"
    return f"{base}.{extension}"


# Envelope keys a ``create_office_artifact`` block carries alongside
# its spec payload ({"format", "title", plus "slides" / "sheets" /
# "sections"} or a "content" / "content_type" pair). They describe the
# block, they are not part of the spec the builders consume.
_OFFICE_ENVELOPE_KEYS = {"format", "title", "content", "content_type"}
_SPEC_PAYLOAD_KEYS = ("sections", "sheets", "slides")


def _resolve_export_spec(payload: ExportArtifactRequest) -> dict | None:
    """The explicit spec wins; with ``content_type="json"`` the
    content itself is the spec when it parses to a JSON object.
    Envelope keys from a ``create_office_artifact`` block are stripped
    so the builders receive only the spec payload."""
    if payload.spec is not None:
        return payload.spec
    if payload.content_type != "json" or not payload.content.strip():
        return None
    try:
        parsed = json.loads(payload.content)
    except ValueError:
        raise HTTPException(
            status_code=400, detail="content is not valid JSON"
        ) from None
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="JSON spec must be an object")
    return {k: v for k, v in parsed.items() if k not in _OFFICE_ENVELOPE_KEYS}


def _unwrap_office_envelope(payload: ExportArtifactRequest) -> ExportArtifactRequest:
    """Resolve a ``create_office_artifact`` envelope sent as JSON
    content into a plain export request.

    A spec envelope (``slides`` / ``sheets`` / ``sections`` payload)
    only lends its ``title`` when the request itself has none — the
    spec resolution above handles the payload. A content envelope
    (``content`` + ``content_type``, no spec payload) is rewritten to
    a content export of the wrapped body. Anything else — including
    unparseable JSON, which the spec resolution rejects with 400 —
    passes through unchanged.
    """
    if payload.spec is not None or payload.content_type != "json":
        return payload
    try:
        parsed = json.loads(payload.content)
    except ValueError:
        return payload
    if not isinstance(parsed, dict):
        return payload
    title = payload.title
    if not title and isinstance(parsed.get("title"), str):
        title = parsed["title"]
    if len(title) > MAX_TITLE_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"title too long (max {MAX_TITLE_CHARS} characters)",
        )
    content = parsed.get("content")
    if any(key in parsed for key in _SPEC_PAYLOAD_KEYS) or not isinstance(
        content, str
    ):
        if title == payload.title:
            return payload
        return ExportArtifactRequest(
            format=payload.format,
            title=title,
            content=payload.content,
            content_type=payload.content_type,
        )
    content_type = parsed.get("content_type") or "markdown"
    if content_type not in EXPORT_CONTENT_TYPES or content_type == "json":
        raise HTTPException(
            status_code=400,
            detail=(
                "envelope content_type must be one of "
                f"{sorted(EXPORT_CONTENT_TYPES - {'json'})}"
            ),
        )
    return ExportArtifactRequest(
        format=payload.format,
        title=title,
        content=content,
        content_type=content_type,
    )


def _build_export(payload: ExportArtifactRequest, spec: dict | None) -> bytes:
    """Dispatch to the deterministic exporter for ``payload.format``.
    Builders raise ValueError on a malformed spec, which the route
    maps to 400. Nothing here executes artifact content."""
    if payload.format == "pdf":
        # The PDF builder consumes content, not specs: render a spec
        # to Markdown first (an explicit spec wins over content).
        if spec is not None:
            return export_pdf(payload.title, spec_to_markdown(spec), "markdown")
        return export_pdf(payload.title, payload.content, payload.content_type)
    if payload.format == "docx":
        return export_docx(payload.title, payload.content, spec)
    if payload.format == "xlsx":
        return export_xlsx(payload.title, payload.content, spec)
    return export_pptx(payload.title, payload.content, spec)


