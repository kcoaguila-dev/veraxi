"""Hybrid dynamic Fish Audio TTS model catalog (live OpenAPI + bundled snapshot)."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any

import httpx
import orjson
import sentry_sdk
from backend.storage.errors import HTTP_ERRORS, PARSE_ERRORS

logger = logging.getLogger(__name__)

FISH_OPENAPI_URL = "https://api.fish.audio/openapi.json"
_SNAPSHOT_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "fish_audio_snapshot.json"
)
_KNOWN_LEGACY_MODELS = frozenset({"s1", "speech-1.5", "speech-1.6"})

# Minimal hardcoded safety net if even the bundled snapshot file is missing.
_EMERGENCY_CATALOG: dict[str, Any] = {
    "schema_version": 1,
    "source": "emergency-fallback",
    "default_model": "s3-pro",
    "default_free_model": "s3-pro-free",
    "models": [
        {
            "id": "s3-pro-free",
            "label": "Free (s3-pro-free)",
            "is_free": True,
            "is_default": False,
            "is_default_free": True,
            "is_legacy": False,
        },
        {
            "id": "s3-pro",
            "label": "Pro (s3-pro)",
            "is_free": False,
            "is_default": True,
            "is_default_free": False,
            "is_legacy": False,
        },
    ],
}


def _ttl_seconds() -> int:
    return int(os.environ.get("MODEL_CATALOG_TTL_SECONDS", "86400"))


def _is_offline() -> bool:
    return os.environ.get("MODEL_CATALOG_OFFLINE", "false").lower() == "true"


def _parse_openapi_models(raw_spec: dict[str, Any]) -> dict[str, Any]:
    """Extract Fish Audio /v1/tts model header enum from an OpenAPI JSON payload."""
    paths = raw_spec.get("paths")
    if not isinstance(paths, dict):
        raise TypeError("OpenAPI spec missing 'paths'")

    parameters = paths.get("/v1/tts", {}).get("post", {}).get("parameters", [])
    model_param = next(
        (
            p
            for p in parameters
            if isinstance(p, dict)
            and p.get("in") == "header"
            and p.get("name") == "model"
        ),
        None,
    )
    if model_param is None:
        raise ValueError("OpenAPI /v1/tts POST missing 'model' header parameter")

    schema = model_param.get("schema", {})
    enum_values = [
        m for m in schema.get("enum", []) if isinstance(m, str) and m.strip()
    ]
    if not enum_values:
        raise ValueError("OpenAPI 'model' header schema missing 'enum' values")

    default_pro = schema.get("default")
    if not isinstance(default_pro, str) or default_pro not in enum_values:
        default_pro = next(
            (m for m in reversed(enum_values) if not m.endswith("-free")),
            enum_values[-1],
        )

    free_candidates = [m for m in enum_values if m.endswith("-free")]
    default_free = free_candidates[-1] if free_candidates else default_pro

    models = [
        {
            "id": model_id,
            "label": f"Free ({model_id})"
            if model_id.endswith("-free")
            else f"Pro ({model_id})",
            "is_free": model_id.endswith("-free"),
            "is_default": model_id == default_pro,
            "is_default_free": model_id == default_free,
            "is_legacy": model_id in _KNOWN_LEGACY_MODELS,
        }
        for model_id in reversed(enum_values)
    ]

    return {
        "schema_version": 1,
        "source": "live",
        "default_model": default_pro,
        "default_free_model": default_free,
        "models": models,
    }


def load_snapshot_catalog() -> dict[str, Any]:
    """Load the bundled Fish Audio snapshot JSON, or emergency fallback."""
    try:
        if _SNAPSHOT_PATH.exists():
            data = orjson.loads(_SNAPSHOT_PATH.read_bytes())
            if isinstance(data, dict) and data.get("models"):
                return {**data, "source": "snapshot"}
    except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,) as e:
        sentry_sdk.capture_exception(e)
        logger.warning("Failed to load Fish Audio snapshot %s: %s", _SNAPSHOT_PATH, e)
    return dict(_EMERGENCY_CATALOG)


class FishAudioCatalogService:
    """In-memory TTL-cached Fish Audio model catalog with snapshot fallback."""

    def __init__(self) -> None:
        self._cached: dict[str, Any] | None = None
        self._cached_at: float = 0.0
        self._lock = asyncio.Lock()

    def clear_cache(self) -> None:
        """Reset in-memory cache (primarily for tests)."""
        self._cached = None
        self._cached_at = 0.0

    async def get_catalog(self, force_refresh: bool = False) -> dict[str, Any]:
        """Return the Fish Audio TTS model catalog (live OpenAPI or snapshot)."""
        now = time.monotonic()
        if (
            not force_refresh
            and self._cached is not None
            and (now - self._cached_at) < _ttl_seconds()
        ):
            return self._cached

        async with self._lock:
            now = time.monotonic()
            if (
                not force_refresh
                and self._cached is not None
                and (now - self._cached_at) < _ttl_seconds()
            ):
                return self._cached

            if _is_offline():
                catalog = load_snapshot_catalog()
                self._cached = catalog
                self._cached_at = now
                return catalog

            try:
                async with httpx.AsyncClient() as client:
                    resp = await client.get(
                        FISH_OPENAPI_URL, timeout=10.0, follow_redirects=True
                    )
                    resp.raise_for_status()
                catalog = _parse_openapi_models(resp.json())
            except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,) as e:
                logger.warning(
                    "Fish Audio OpenAPI refresh failed, using bundled snapshot: %s", e
                )
                catalog = load_snapshot_catalog()

            self._cached = catalog
            self._cached_at = time.monotonic()
            return catalog


fish_audio_catalog = FishAudioCatalogService()


def get_fallback_model(requested_model: str, catalog: dict[str, Any]) -> str | None:
    """Return a current default model to retry with if ``requested_model`` is rejected."""
    candidate = (
        catalog.get("default_free_model")
        if requested_model.endswith("-free")
        else catalog.get("default_model")
    )
    if not isinstance(candidate, str) or not candidate or candidate == requested_model:
        return None
    return candidate
