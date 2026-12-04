#!/usr/bin/env python3
"""Sync the bundled Fish Audio TTS model catalog from Fish Audio's OpenAPI spec.

Fetches https://api.fish.audio/openapi.json, extracts the ``/v1/tts`` ``model``
header enum and metadata, and writes ``backend/data/fish_audio_snapshot.json``.

Usage:
    backend/.venv/bin/python scripts/sync_fish_audio_catalog.py
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
from pathlib import Path
import sys
from typing import Any

import httpx
import orjson

logger = logging.getLogger(__name__)

DEFAULT_OPENAPI_URL = "https://api.fish.audio/openapi.json"
_REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_PATH = _REPO_ROOT / "backend" / "data" / "fish_audio_snapshot.json"

_KNOWN_LEGACY_MODELS = frozenset({"s1", "speech-1.5", "speech-1.6"})


def _format_model_label(model_id: str, is_free: bool) -> str:
    """Build a human-friendly dropdown label for a Fish Audio model ID."""
    if is_free:
        return f"Free ({model_id})"
    return f"Pro ({model_id})"


def extract_fish_models_from_openapi(raw_spec: dict[str, Any]) -> dict[str, Any]:
    """Extract Fish Audio TTS model catalog from an OpenAPI JSON document."""
    paths = raw_spec.get("paths")
    if not isinstance(paths, dict):
        raise ValueError("OpenAPI spec missing 'paths' object")

    tts_post = paths.get("/v1/tts", {}).get("post", {})
    parameters = tts_post.get("parameters", [])
    if not isinstance(parameters, list):
        raise ValueError("OpenAPI /v1/tts POST missing 'parameters' list")

    model_param: dict[str, Any] | None = None
    for param in parameters:
        if (
            isinstance(param, dict)
            and param.get("in") == "header"
            and param.get("name") == "model"
        ):
            model_param = param
            break

    if model_param is None:
        raise ValueError("OpenAPI /v1/tts POST missing header parameter 'model'")

    schema = model_param.get("schema", {})
    enum_values = schema.get("enum")
    if not isinstance(enum_values, list) or not enum_values:
        raise ValueError("OpenAPI 'model' header schema missing non-empty 'enum'")

    default_pro = schema.get("default")
    if not isinstance(default_pro, str) or default_pro not in enum_values:
        default_pro = next(
            (m for m in reversed(enum_values) if not m.endswith("-free")),
            enum_values[-1],
        )

    free_candidates = [m for m in enum_values if isinstance(m, str) and m.endswith("-free")]
    default_free = free_candidates[-1] if free_candidates else default_pro

    models: list[dict[str, Any]] = []
    # Put newest/recommended models first (API lists oldest -> newest).
    for model_id in reversed(enum_values):
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        is_free = model_id.endswith("-free")
        is_legacy = model_id in _KNOWN_LEGACY_MODELS
        models.append(
            {
                "id": model_id,
                "label": _format_model_label(model_id, is_free),
                "is_free": is_free,
                "is_default": model_id == default_pro,
                "is_default_free": model_id == default_free,
                "is_legacy": is_legacy,
            }
        )

    return {
        "schema_version": 1,
        "source": DEFAULT_OPENAPI_URL,
        "synced_at": dt.datetime.now(dt.UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "default_model": default_pro,
        "default_free_model": default_free,
        "description": model_param.get("description", ""),
        "models": models,
    }


def sync_fish_snapshot(
    source_url: str = DEFAULT_OPENAPI_URL,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Download Fish Audio OpenAPI spec and write the compacted TTS catalog."""
    response = httpx.get(source_url, timeout=timeout, follow_redirects=True)
    response.raise_for_status()
    raw_spec = response.json()
    if not isinstance(raw_spec, dict):
        raise ValueError("Unexpected Fish Audio OpenAPI payload shape")

    catalog = extract_fish_models_from_openapi(raw_spec)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = orjson.dumps(
        catalog,
        option=orjson.OPT_INDENT_2 | orjson.OPT_SORT_KEYS,
    )
    output_path.write_bytes(serialized + b"\n")
    return catalog


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-url", default=DEFAULT_OPENAPI_URL)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    catalog = sync_fish_snapshot(
        source_url=args.source_url,
        output_path=args.output,
        timeout=args.timeout,
    )
    logger.info(
        "Synced %d Fish Audio TTS models (default=%s, free=%s) -> %s",
        len(catalog["models"]),
        catalog["default_model"],
        catalog["default_free_model"],
        args.output,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
