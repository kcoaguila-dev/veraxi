"""Deterministic office artifact validation and block builder."""

from __future__ import annotations

import json
import logging
from typing import Any

import sentry_sdk
from backend.storage.errors import STORAGE_IO_ERRORS

logger = logging.getLogger(__name__)

_OFFICE_ARTIFACT_FORMATS = ("pdf", "docx", "xlsx", "pptx")
_OFFICE_ARTIFACT_CONTENT_TYPES = ("markdown", "csv")


def _validate_office_artifact_input(
    tool_input: dict, max_title_chars: int, max_code_chars: int
) -> tuple[str, str, dict | None, str | None, str] | dict:
    fmt = tool_input.get("format")
    if fmt not in _OFFICE_ARTIFACT_FORMATS:
        return {
            "error": (
                "format must be one of "
                f"{', '.join(_OFFICE_ARTIFACT_FORMATS)}; got {fmt!r}."
            )
        }
    title = tool_input.get("title")
    if not isinstance(title, str) or not title.strip():
        return {"error": "title is required and must be a non-empty string."}
    title = title.strip()
    if len(title) > max_title_chars:
        return {"error": f"title is too long (max {max_title_chars} characters)."}
    spec = tool_input.get("spec")
    content = tool_input.get("content")
    content_type = tool_input.get("content_type") or "markdown"
    if spec is not None and not isinstance(spec, dict):
        return {"error": "spec must be a JSON object (slides / sheets / sections)."}
    if spec is None and not (isinstance(content, str) and content.strip()):
        return {
            "error": (
                "Provide either a structured spec or Markdown/CSV content "
                "for the document."
            )
        }
    if content_type not in _OFFICE_ARTIFACT_CONTENT_TYPES:
        return {
            "error": (
                "content_type must be one of "
                f"{', '.join(_OFFICE_ARTIFACT_CONTENT_TYPES)}; got {content_type!r}."
            )
        }
    if spec is not None and len(json.dumps(spec)) > max_code_chars:
        return {"error": f"spec is too large (max {max_code_chars} characters)."}
    if isinstance(content, str) and len(content) > max_code_chars:
        return {"error": f"content is too large (max {max_code_chars} characters)."}
    return fmt, title, spec, content, content_type


def _build_office_artifact(tool_input: dict) -> dict:
    """Validate a ``create_office_artifact`` call and build its block.

    Validation *is* building: the supplied spec/content is run through
    the pure deterministic builders in
    :mod:`backend.services.office_export` (nothing is executed — the
    builders only parse and render). On success returns a dict with
    the canonical ``block`` — a fenced ```json envelope in the exact
    shape ``POST /api/artifacts/export`` accepts with
    ``content_type="json"`` and the Flutter artifact panel exports —
    plus the produced file's ``size_bytes``. On any problem returns
    ``{"error": ...}`` with a message the LLM can act on and retry;
    this function never raises, so a bad document request can never
    kill the chat loop.
    """
    from backend.services.artifact_limits import MAX_CODE_CHARS, MAX_TITLE_CHARS

    validated = _validate_office_artifact_input(
        tool_input, MAX_TITLE_CHARS, MAX_CODE_CHARS
    )
    if isinstance(validated, dict):
        return validated
    fmt, title, spec, content, content_type = validated

    from backend.services.office_export import (
        export_docx,
        export_pdf,
        export_pptx,
        export_xlsx,
        spec_to_markdown,
    )

    try:
        if spec is not None:
            if fmt == "pdf":
                # The PDF builder consumes content, not specs: render
                # the spec to Markdown first, like the export route.
                data = export_pdf(title, spec_to_markdown(spec), "markdown")
            elif fmt == "docx":
                data = export_docx(title, "", spec)
            elif fmt == "xlsx":
                data = export_xlsx(title, "", spec)
            else:
                data = export_pptx(title, "", spec)
            envelope: dict[str, Any] = {**spec, "format": fmt, "title": title}
        else:
            body_text = content or ""
            if fmt == "pdf":
                data = export_pdf(title, body_text, content_type)
            elif fmt == "docx":
                data = export_docx(title, body_text)
            elif fmt == "xlsx":
                data = export_xlsx(title, body_text)
            else:
                data = export_pptx(title, body_text)
            envelope = {
                "format": fmt,
                "title": title,
                "content_type": content_type,
                "content": content,
            }
    except ValueError as e:
        return {"error": f"Invalid document spec: {e}"}
    except STORAGE_IO_ERRORS as e:
        sentry_sdk.capture_exception(e)
        logger.error(f"create_office_artifact failed to build {fmt}: {e}")
        return {"error": f"Could not build the document: {e}"}

    block = "```json\n" + json.dumps(envelope, indent=2, ensure_ascii=False) + "\n```"
    return {
        "format": fmt,
        "title": title,
        "size_bytes": len(data),
        "block": block,
    }
