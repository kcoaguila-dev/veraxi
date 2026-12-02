#!/usr/bin/env python3
"""Sync the bundled models.dev snapshot for Veraxi's offline/fallback catalog.

Fetches https://models.dev/api.json, extracts only the providers Veraxi
supports, strips bulky fields not used by Veraxi (cost, experimental modes,
interleaved metadata), and writes ``backend/data/models_dev_snapshot.json``.

Usage:
    backend/.venv/bin/python scripts/sync_model_catalog.py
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

DEFAULT_SOURCE_URL = "https://models.dev/api.json"
_REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_PATH = (
    _REPO_ROOT / "backend" / "data" / "models_dev_snapshot.json"
)
DEFAULT_FLUTTER_FALLBACK_PATH = (
    _REPO_ROOT / "app" / "assets" / "models_catalog_fallback.json"
)

# Maps models.dev provider keys -> Veraxi canonical lowercase provider keys.
PROVIDER_KEY_MAP: dict[str, str] = {
    "openai": "openai",
    "anthropic": "anthropic",
    "google": "google",
    "deepseek": "deepseek",
    "moonshotai": "kimi",
    "mistral": "mistral",
    "groq": "groq",
}

KEEP_MODEL_FIELDS = (
    "id",
    "name",
    "family",
    "release_date",
    "last_updated",
    "status",
    "modalities",
    "limit",
    "tool_call",
    "reasoning",
    "reasoning_options",
    "attachment",
    "open_weights",
)


def compact_models_dev_payload(raw_payload: dict[str, Any]) -> dict[str, Any]:
    """Filter and compact a raw models.dev api.json payload for Veraxi."""
    providers_out: dict[str, Any] = {}
    for upstream_key, canonical_key in PROVIDER_KEY_MAP.items():
        provider_block = raw_payload.get(upstream_key)
        if not isinstance(provider_block, dict):
            continue
        raw_models = provider_block.get("models")
        if not isinstance(raw_models, dict):
            continue

        compact_models: dict[str, dict[str, Any]] = {}
        for model_id, model_data in sorted(raw_models.items()):
            if not isinstance(model_data, dict):
                continue
            entry = {
                field: model_data[field]
                for field in KEEP_MODEL_FIELDS
                if field in model_data
            }
            entry.setdefault("id", model_id)
            compact_models[model_id] = entry

        providers_out[canonical_key] = {
            "id": canonical_key,
            "upstream_id": upstream_key,
            "name": provider_block.get("name", canonical_key.title()),
            "models": compact_models,
        }

    return {
        "schema_version": 1,
        "source": DEFAULT_SOURCE_URL,
        "synced_at": dt.datetime.now(dt.UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "providers": providers_out,
    }


def sync_snapshot(
    source_url: str = DEFAULT_SOURCE_URL,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Download models.dev catalog and write the compacted snapshot JSON."""
    response = httpx.get(source_url, timeout=timeout, follow_redirects=True)
    response.raise_for_status()
    raw_payload = response.json()
    if not isinstance(raw_payload, dict) or "openai" not in raw_payload:
        raise ValueError("Unexpected models.dev payload shape")

    compacted = compact_models_dev_payload(raw_payload)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = orjson.dumps(
        compacted,
        option=orjson.OPT_INDENT_2 | orjson.OPT_SORT_KEYS,
    )
    output_path.write_bytes(serialized + b"\n")
    return compacted


def write_flutter_fallback_catalog(
    snapshot_path: Path = DEFAULT_OUTPUT_PATH,
    flutter_path: Path = DEFAULT_FLUTTER_FALLBACK_PATH,
) -> None:
    """Export pre-filtered catalog JSON for Flutter Web/offline fallback."""
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from backend.services.model_catalog import (
        CANONICAL_TO_LEGACY_PROVIDER_KEY,
        ModelCatalogService,
    )
    from backend.thinking_policy import resolve_thinking_capability

    svc = ModelCatalogService(snapshot_path=snapshot_path)
    catalog = svc._load_bundled_snapshot()
    providers_payload: dict[str, Any] = {}
    for canonical_key, legacy_name in CANONICAL_TO_LEGACY_PROVIDER_KEY.items():
        if canonical_key == "local":
            continue
        entries = catalog.get(canonical_key, [])
        serialized_entries = []
        for entry in entries:
            item = entry.to_dict()
            item["thinking"] = resolve_thinking_capability(entry.id).to_dict()
            serialized_entries.append(item)
        providers_payload[canonical_key] = {
            "display_name": legacy_name,
            "models": serialized_entries,
        }
    providers_payload["local"] = {"display_name": "Local", "models": []}
    payload = {
        "catalog_updated_at": svc.get_synced_at(),
        "providers": providers_payload,
    }
    flutter_path.parent.mkdir(parents=True, exist_ok=True)
    flutter_path.write_bytes(
        orjson.dumps(payload, option=orjson.OPT_INDENT_2 | orjson.OPT_SORT_KEYS) + b"\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-url", default=DEFAULT_SOURCE_URL)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument(
        "--flutter-output", type=Path, default=DEFAULT_FLUTTER_FALLBACK_PATH
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    compacted = sync_snapshot(source_url=args.source_url, output_path=args.output)
    write_flutter_fallback_catalog(
        snapshot_path=args.output, flutter_path=args.flutter_output
    )
    counts = {
        k: len(v.get("models", {}))
        for k, v in compacted.get("providers", {}).items()
    }
    logger.info("Synced %s and %s (%s)", args.output, args.flutter_output, counts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
