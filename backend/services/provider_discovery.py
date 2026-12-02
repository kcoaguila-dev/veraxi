"""Layer 2: Live per-provider model discovery using BYOK keys or local URLs.

Queries native provider ``/models`` endpoints, filters out non-chat models,
intersects and enriches results with Layer 1 ``models.dev`` metadata, and
caches responses for 15 minutes keyed by an HMAC-SHA256 digest (never raw keys).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from backend.services.model_catalog import (
    CatalogModel,
    LEGACY_TO_CANONICAL_PROVIDER_KEY,
    ModelCatalogService,
    get_model_catalog_service,
    is_chat_model_entry,
)

logger = logging.getLogger(__name__)

_PROCESS_HMAC_SECRET = secrets.token_bytes(32)
_DISCOVERY_CACHE_TTL_SECONDS = 900.0

_PROVIDER_ENDPOINTS: dict[str, str] = {
    "openai": "https://api.openai.com/v1/models",
    "anthropic": "https://api.anthropic.com/v1/models",
    "google": "https://generativelanguage.googleapis.com/v1beta/models",
    "groq": "https://api.groq.com/openai/v1/models",
    "mistral": "https://api.mistral.ai/v1/models",
    "deepseek": "https://api.deepseek.com/models",
    "kimi": "https://api.moonshot.ai/v1/models",
}


class ProviderDiscoveryError(Exception):
    """Domain error surfaced cleanly as an HTTP status code."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _cache_key(provider: str, api_key: str | None, base_url: str | None) -> str:
    payload = f"{provider}:{api_key or ''}:{base_url or ''}".encode()
    return hmac.new(_PROCESS_HMAC_SECRET, payload, hashlib.sha256).hexdigest()


def _parse_openai_compat_models(payload: dict[str, Any]) -> list[tuple[str, str | None]]:
    items = payload.get("data")
    if not isinstance(items, list):
        return []
    out: list[tuple[str, str | None]] = []
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            display = item.get("display_name") if isinstance(item.get("display_name"), str) else None
            out.append((item["id"], display))
    return out


def _parse_google_models(payload: dict[str, Any]) -> list[tuple[str, str | None]]:
    items = payload.get("models")
    if not isinstance(items, list):
        return []
    out: list[tuple[str, str | None]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        methods = item.get("supportedGenerationMethods")
        if isinstance(methods, list) and "generateContent" not in methods:
            continue
        raw_name = item.get("name")
        if not isinstance(raw_name, str) or not raw_name:
            continue
        model_id = raw_name.removeprefix("models/")
        display = item.get("displayName") if isinstance(item.get("displayName"), str) else None
        out.append((model_id, display))
    return out


def _parse_ollama_tags(payload: dict[str, Any]) -> list[tuple[str, str | None]]:
    items = payload.get("models")
    if not isinstance(items, list):
        return []
    out: list[tuple[str, str | None]] = []
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            out.append((item["name"], None))
    return out


def _enrich_live_models(
    provider: str,
    raw_pairs: list[tuple[str, str | None]],
    catalog_service: ModelCatalogService,
    *,
    source: str = "live",
) -> list[CatalogModel]:
    """Filter non-chat models and enrich live IDs with Layer 1 metadata."""
    seen: set[str] = set()
    enriched: list[CatalogModel] = []
    for model_id, upstream_display in raw_pairs:
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)

        known = catalog_service.get_model(model_id, provider=provider)
        if known is not None:
            enriched.append(
                CatalogModel(
                    id=known.id,
                    provider=provider,
                    display_name=known.display_name,
                    release_date=known.release_date,
                    context_window=known.context_window,
                    max_output_tokens=known.max_output_tokens,
                    supports_tools=known.supports_tools,
                    supports_vision=known.supports_vision,
                    supports_reasoning=known.supports_reasoning,
                    is_legacy=known.is_legacy,
                    is_deprecated=known.is_deprecated,
                    source="local" if source == "local" else "live",
                )
            )
            continue

        # Unknown (day-0 or local) model: apply pattern-based non-chat filter
        if not is_chat_model_entry(model_id, {}):
            continue

        enriched.append(
            CatalogModel(
                id=model_id,
                provider=provider,
                display_name=upstream_display or model_id,
                is_legacy=False,
                source="local" if source == "local" else "live",
            )
        )

    active = [m for m in enriched if not m.is_legacy and not m.is_deprecated]
    legacy = [m for m in enriched if m.is_legacy or m.is_deprecated]
    active.sort(key=lambda m: (m.release_date or "", m.id), reverse=True)
    legacy.sort(key=lambda m: (m.release_date or "", m.id), reverse=True)
    return active + legacy


class ProviderDiscoveryService:
    """Queries live provider /models endpoints with HMAC-keyed 15m TTL caching."""

    def __init__(self, catalog_service: ModelCatalogService | None = None) -> None:
        self._catalog = catalog_service or get_model_catalog_service()
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, list[CatalogModel]]] = {}

    async def discover(
        self,
        provider: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        force_refresh: bool = False,
    ) -> list[CatalogModel]:
        canon = LEGACY_TO_CANONICAL_PROVIDER_KEY.get(
            provider.strip().lower(), provider.strip().lower()
        )
        if canon not in _PROVIDER_ENDPOINTS and canon != "local":
            raise ProviderDiscoveryError(400, f"Unsupported provider: {provider}")

        if canon != "local" and not (api_key and api_key.strip()):
            raise ProviderDiscoveryError(
                400, f"API key is required to discover models for {canon}."
            )
        if canon == "local" and not (base_url and base_url.strip()):
            raise ProviderDiscoveryError(
                400, "Base URL is required to discover local models."
            )

        key_hash = _cache_key(canon, api_key, base_url)
        now = time.monotonic()
        if not force_refresh:
            with self._lock:
                cached = self._cache.get(key_hash)
                if cached and now < cached[0]:
                    return list(cached[1])

        if canon == "local":
            raw_pairs = await self._fetch_local_models(base_url or "")
            models = _enrich_live_models(
                canon, raw_pairs, self._catalog, source="local"
            )
        else:
            raw_pairs = await self._fetch_cloud_models(
                canon, (api_key or "").strip(), base_url
            )
            models = _enrich_live_models(
                canon, raw_pairs, self._catalog, source="live"
            )

        with self._lock:
            self._cache[key_hash] = (now + _DISCOVERY_CACHE_TTL_SECONDS, models)
        return list(models)

    async def _fetch_cloud_models(
        self, provider: str, api_key: str, base_url: str | None
    ) -> list[tuple[str, str | None]]:
        url = _PROVIDER_ENDPOINTS[provider]
        if base_url and provider == "openai":
            url = f"{base_url.rstrip('/')}/models"

        headers: dict[str, str]
        if provider == "anthropic":
            headers = {
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            }
        elif provider == "google":
            headers = {"x-goog-api-key": api_key}
        else:
            headers = {"Authorization": f"Bearer {api_key}"}
            if provider == "openai" and (org_id := os.environ.get("OPENAI_ORGANIZATION")):
                headers["OpenAI-Organization"] = org_id

        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(url, headers=headers, timeout=5.0)
        except httpx.RequestError as exc:
            raise ProviderDiscoveryError(
                502, f"Failed to reach {provider} models endpoint: {exc}"
            ) from exc

        if response.status_code in (401, 403):
            raise ProviderDiscoveryError(
                401, f"Authentication failed for {provider} (HTTP {response.status_code})."
            )
        if response.status_code != 200:
            raise ProviderDiscoveryError(
                502, f"{provider} models endpoint returned HTTP {response.status_code}."
            )

        payload = response.json()
        if not isinstance(payload, dict):
            return []
        if provider == "google":
            return _parse_google_models(payload)
        return _parse_openai_compat_models(payload)

    async def _fetch_local_models(self, base_url: str) -> list[tuple[str, str | None]]:
        cleaned = base_url.rstrip("/")
        async with httpx.AsyncClient() as client:
            try:
                resp = await client.get(f"{cleaned}/models", timeout=3.0)
                if resp.status_code == 200 and isinstance(resp.json(), dict):
                    pairs = _parse_openai_compat_models(resp.json())
                    if pairs:
                        return pairs
            except httpx.RequestError:
                pass

            # Fallback to Ollama native /api/tags at server root
            parsed = urlparse(cleaned)
            ollama_root = f"{parsed.scheme}://{parsed.netloc}"
            try:
                tags_resp = await client.get(f"{ollama_root}/api/tags", timeout=3.0)
                if tags_resp.status_code == 200 and isinstance(tags_resp.json(), dict):
                    return _parse_ollama_tags(tags_resp.json())
            except httpx.RequestError as exc:
                raise ProviderDiscoveryError(
                    502, f"Failed to reach local models endpoint: {exc}"
                ) from exc
        return []


_default_discovery = ProviderDiscoveryService()


def get_provider_discovery_service() -> ProviderDiscoveryService:
    """Return the process-wide ProviderDiscoveryService singleton."""
    return _default_discovery
