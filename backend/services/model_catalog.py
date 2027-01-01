"""3-Layer Hybrid Model Catalog Service (Layer 1: Community Metadata Backbone).

Loads model specifications from ``models.dev/api.json`` with TTL caching and
automatic fallback to the bundled ``backend/data/models_dev_snapshot.json``.
Filters out non-chat models (embeddings, TTS/STT, image-gen, guardrails) and
classifies dated snapshots / deprecated models as ``is_legacy=True``.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

import httpx
import orjson
from backend.storage.errors import HTTP_ERRORS, PARSE_ERRORS

logger = logging.getLogger(__name__)

_DEFAULT_SNAPSHOT_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "models_dev_snapshot.json"
)

# Maps models.dev upstream provider keys -> Veraxi canonical lowercase keys.
_UPSTREAM_TO_CANONICAL: dict[str, str] = {
    "openai": "openai",
    "anthropic": "anthropic",
    "google": "google",
    "deepseek": "deepseek",
    "moonshotai": "kimi",
    "mistral": "mistral",
    "groq": "groq",
}

# Backwards-compatible display casing expected by GET /api/models & legacy callers.
CANONICAL_TO_LEGACY_PROVIDER_KEY: dict[str, str] = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "deepseek": "DeepSeek",
    "kimi": "Kimi",
    "google": "Google",
    "mistral": "Mistral",
    "groq": "groq",
    "local": "Local",
}

LEGACY_TO_CANONICAL_PROVIDER_KEY: dict[str, str] = {
    v.lower(): k for k, v in CANONICAL_TO_LEGACY_PROVIDER_KEY.items()
}

_NON_CHAT_ID_RE = re.compile(
    r"(?:^|/|-)(?:embed|embedding|whisper|tts|audio|realtime|dall-e|imagen|veo|"
    r"moderation|prompt-guard|orpheus|transcribe|rerank|babbage-002|davinci-002)"
    r"|-instruct$|-image(?:$|-)",
    re.IGNORECASE,
)

_NON_CHAT_FAMILIES = frozenset({"gpt-image", "nano-banana", "imagen", "veo", "dall-e"})

_SNAPSHOT_DATE_RE = re.compile(
    r"(?:-\d{8}|-\d{4}-\d{2}-\d{2}|-(?:0613|0314|0301|1106|0125|2402|2405|2407|2409|2410|2411|2412|2501|2505|2312|2411-rc5))$"
)

_LEGACY_PREFIXES = (
    "gpt-3.5",
    "gpt-4-0",
    "gpt-4-32k",
    "gpt-4-1106",
    "claude-3-haiku",
    "claude-3-sonnet",
    "claude-3-opus",
    "mistral-tiny",
    "mistral-medium-2312",
    "mistral-small-2312",
)


@dataclass(frozen=True)
class CatalogModel:
    """Normalized model specification exposed to API routes, CLI, and UI."""

    id: str
    provider: str
    display_name: str
    release_date: str | None = None
    context_window: int | None = None
    max_output_tokens: int | None = None
    supports_tools: bool = False
    supports_vision: bool = False
    supports_reasoning: bool = False
    reasoning_options: tuple[dict[str, Any], ...] = ()
    is_legacy: bool = False
    is_deprecated: bool = False
    source: Literal["catalog", "live", "local", "custom"] = "catalog"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("reasoning_options", None)
        return data


# Live API aliases that providers expose on /models even when models.dev
# catalogs them under versioned names (e.g. DeepSeek's API serves
# deepseek-chat / deepseek-reasoner).
_CANONICAL_API_ALIASES: dict[str, tuple[CatalogModel, ...]] = {
    "deepseek": (
        CatalogModel(
            id="deepseek-chat",
            provider="deepseek",
            display_name="DeepSeek Chat",
            supports_tools=True,
            supports_reasoning=True,
            source="catalog",
        ),
        CatalogModel(
            id="deepseek-reasoner",
            provider="deepseek",
            display_name="DeepSeek Reasoner",
            supports_tools=True,
            supports_reasoning=True,
            source="catalog",
        ),
    ),
}


def is_chat_model_entry(model_id: str, raw: dict[str, Any]) -> bool:
    """Return True iff the model is suitable for conversational/agentic chat."""
    if not model_id or _NON_CHAT_ID_RE.search(model_id):
        return False

    family = str(raw.get("family") or "").lower()
    if family in _NON_CHAT_FAMILIES:
        return False

    modalities = raw.get("modalities")
    if isinstance(modalities, dict):
        outputs = modalities.get("output")
        if isinstance(outputs, list) and "text" not in outputs:
            return False

    return True


def is_legacy_model_entry(model_id: str, raw: dict[str, Any]) -> bool:
    """Return True if a model is a dated snapshot, deprecated, or noisy variant."""
    status = str(raw.get("status") or "").lower()
    if status == "deprecated":
        return True
    lowered = model_id.lower()
    if lowered.endswith("-customtools"):
        return True
    if _SNAPSHOT_DATE_RE.search(lowered):
        return True
    return lowered.startswith(_LEGACY_PREFIXES)


def _catalog_model_from_raw(
    provider: str, model_id: str, raw: dict[str, Any]
) -> CatalogModel:
    raw_modalities = raw.get("modalities")
    modalities: dict[str, Any] = (
        raw_modalities if isinstance(raw_modalities, dict) else {}
    )
    raw_inputs = modalities.get("input")
    inputs: list[Any] = raw_inputs if isinstance(raw_inputs, list) else []
    raw_limit = raw.get("limit")
    limit: dict[str, Any] = raw_limit if isinstance(raw_limit, dict) else {}

    context = limit.get("context")
    max_out = limit.get("output")
    status = str(raw.get("status") or "").lower()

    raw_ro = raw.get("reasoning_options")
    reasoning_options: tuple[dict[str, Any], ...] = (
        tuple(item for item in raw_ro if isinstance(item, dict))
        if isinstance(raw_ro, list)
        else ()
    )

    return CatalogModel(
        id=model_id,
        provider=provider,
        display_name=str(raw.get("name") or model_id),
        release_date=raw.get("release_date") if isinstance(raw.get("release_date"), str) else None,
        context_window=int(context) if isinstance(context, (int, float)) and context > 0 else None,
        max_output_tokens=int(max_out) if isinstance(max_out, (int, float)) and max_out > 0 else None,
        supports_tools=bool(raw.get("tool_call", False)),
        supports_vision="image" in inputs or bool(raw.get("attachment", False)),
        supports_reasoning=bool(raw.get("reasoning", False)),
        reasoning_options=reasoning_options,
        is_legacy=is_legacy_model_entry(model_id, raw),
        is_deprecated=status == "deprecated",
        source="catalog",
    )


def _sort_catalog_models(models: list[CatalogModel]) -> list[CatalogModel]:
    """Sort non-legacy models first, newest release_date first, then ID."""
    return sorted(
        models,
        key=lambda m: (
            1 if m.is_deprecated else 0,
            1 if m.is_legacy else 0,
            "" if not m.release_date else m.release_date,
            m.id,
        ),
        reverse=False,
    )


def _sort_catalog_models_newest_first(models: list[CatalogModel]) -> list[CatalogModel]:
    """Sort active models newest-first, followed by legacy models newest-first."""
    active = [m for m in models if not m.is_legacy and not m.is_deprecated]
    legacy = [m for m in models if m.is_legacy or m.is_deprecated]
    active.sort(key=lambda m: (m.release_date or "", m.id), reverse=True)
    legacy.sort(key=lambda m: (m.release_date or "", m.id), reverse=True)
    return active + legacy


class ModelCatalogService:
    """Thread-safe Layer 1 model catalog with TTL refresh & offline fallback."""

    def __init__(
        self,
        snapshot_path: Path = _DEFAULT_SNAPSHOT_PATH,
        catalog_url: str | None = None,
        ttl_seconds: int | None = None,
    ) -> None:
        self._snapshot_path = snapshot_path
        self._catalog_url = catalog_url
        self._ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._cache: dict[str, list[CatalogModel]] | None = None
        self._cache_expires_at: float = 0.0
        self._synced_at: str | None = None

    def _effective_url(self) -> str:
        if self._catalog_url:
            return self._catalog_url
        return os.environ.get("MODEL_CATALOG_URL", "https://models.dev/api.json")

    def _effective_ttl(self) -> int:
        if self._ttl_seconds is not None:
            return self._ttl_seconds
        try:
            return int(os.environ.get("MODEL_CATALOG_TTL_SECONDS", "86400"))
        except ValueError:
            return 86400

    def _is_offline(self) -> bool:
        return os.environ.get("MODEL_CATALOG_OFFLINE", "false").lower() == "true"

    def _parse_snapshot_payload(
        self, payload: dict[str, Any]
    ) -> dict[str, list[CatalogModel]]:
        providers_block = payload.get("providers")
        if not isinstance(providers_block, dict):
            return {}

        self._synced_at = (
            payload.get("synced_at")
            if isinstance(payload.get("synced_at"), str)
            else None
        )
        result: dict[str, list[CatalogModel]] = {}
        for canonical_key, provider_data in providers_block.items():
            if not isinstance(provider_data, dict):
                continue
            raw_models = provider_data.get("models")
            if not isinstance(raw_models, dict):
                continue
            parsed = [
                _catalog_model_from_raw(canonical_key, model_id, model_raw)
                for model_id, model_raw in raw_models.items()
                if isinstance(model_raw, dict) and is_chat_model_entry(model_id, model_raw)
            ]
            result[canonical_key] = _sort_catalog_models_newest_first(parsed)
        return self._apply_canonical_aliases(result)

    def _apply_canonical_aliases(
        self, catalog: dict[str, list[CatalogModel]]
    ) -> dict[str, list[CatalogModel]]:
        for provider, aliases in _CANONICAL_API_ALIASES.items():
            existing = catalog.setdefault(provider, [])
            existing_ids = {m.id for m in existing}
            added = [a for a in aliases if a.id not in existing_ids]
            if added:
                catalog[provider] = _sort_catalog_models_newest_first(
                    existing + added
                )
        return catalog

    def _parse_upstream_payload(
        self, payload: dict[str, Any]
    ) -> dict[str, list[CatalogModel]]:
        result: dict[str, list[CatalogModel]] = {}
        for upstream_key, canonical_key in _UPSTREAM_TO_CANONICAL.items():
            provider_data = payload.get(upstream_key)
            if not isinstance(provider_data, dict):
                continue
            raw_models = provider_data.get("models")
            if not isinstance(raw_models, dict):
                continue
            parsed = [
                _catalog_model_from_raw(canonical_key, model_id, model_raw)
                for model_id, model_raw in raw_models.items()
                if isinstance(model_raw, dict) and is_chat_model_entry(model_id, model_raw)
            ]
            result[canonical_key] = _sort_catalog_models_newest_first(parsed)
        return self._apply_canonical_aliases(result)

    def _load_bundled_snapshot(self) -> dict[str, list[CatalogModel]]:
        if not self._snapshot_path.exists():
            logger.warning("Bundled model snapshot not found at %s", self._snapshot_path)
            return {}
        raw = orjson.loads(self._snapshot_path.read_bytes())
        if not isinstance(raw, dict):
            return {}
        return self._parse_snapshot_payload(raw)

    def _fetch_remote_catalog(self) -> dict[str, list[CatalogModel]] | None:
        if self._is_offline():
            return None
        try:
            response = httpx.get(
                self._effective_url(), timeout=5.0, follow_redirects=True
            )
            if response.status_code != 200:
                logger.warning(
                    "Remote model catalog returned HTTP %s; using snapshot",
                    response.status_code,
                )
                return None
            raw = response.json()
            if not isinstance(raw, dict) or "openai" not in raw:
                return None
            parsed = self._parse_upstream_payload(raw)
            return parsed if parsed else None
        except HTTP_ERRORS + PARSE_ERRORS + (RuntimeError,) as exc:
            logger.warning("Remote model catalog fetch failed (%s); using snapshot", exc)
            return None

    def get_catalog(self, force_refresh: bool = False) -> dict[str, list[CatalogModel]]:
        """Return canonical provider -> sorted CatalogModel list."""
        now = time.monotonic()
        with self._lock:
            if (
                not force_refresh
                and self._cache is not None
                and now < self._cache_expires_at
            ):
                return dict(self._cache)

            # Seed immediately from bundled snapshot if cache is empty, or try remote.
            catalog = self._fetch_remote_catalog()
            if catalog is None:
                catalog = (
                    dict(self._cache)
                    if self._cache is not None and not force_refresh
                    else self._load_bundled_snapshot()
                )

            self._cache = catalog
            self._cache_expires_at = now + max(60, self._effective_ttl())
            return dict(catalog)

    def get_synced_at(self) -> str | None:
        return self._synced_at

    def get_model(
        self, model_id: str, provider: str | None = None
    ) -> CatalogModel | None:
        """Look up a single model by ID (and optional provider)."""
        catalog = self.get_catalog()
        if provider:
            canon = LEGACY_TO_CANONICAL_PROVIDER_KEY.get(
                provider.lower(), provider.lower()
            )
            for m in catalog.get(canon, []):
                if m.id == model_id:
                    return m
            return None
        for models in catalog.values():
            for m in models:
                if m.id == model_id:
                    return m
        return None

    def get_context_window(
        self, model_id: str, provider: str | None = None
    ) -> int | None:
        entry = self.get_model(model_id, provider=provider)
        return entry.context_window if entry else None

    def get_default_provider_models(
        self, include_legacy: bool = False
    ) -> dict[str, list[str]]:
        """Return legacy-keyed {Provider: [model_id, ...]} for backwards compat."""
        catalog = self.get_catalog()
        output: dict[str, list[str]] = {}
        for canonical_key, legacy_key in CANONICAL_TO_LEGACY_PROVIDER_KEY.items():
            if canonical_key == "local":
                output[legacy_key] = []
                continue
            entries = catalog.get(canonical_key, [])
            if include_legacy:
                output[legacy_key] = [m.id for m in entries if not m.is_deprecated]
            else:
                output[legacy_key] = [
                    m.id for m in entries if not m.is_legacy and not m.is_deprecated
                ]
        return output


_default_service = ModelCatalogService()


def get_model_catalog_service() -> ModelCatalogService:
    """Return the process-wide ModelCatalogService singleton."""
    return _default_service
