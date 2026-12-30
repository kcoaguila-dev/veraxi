"""Admin endpoints — stats, models, config, health."""

import logging
import os
import re
import sys

import httpx
import sentry_sdk
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from backend.config import get_config
from backend.models_config import DEFAULT_PROVIDER_MODELS
from backend.security.ssrf import SsrfBlockedError, validate_external_url
from backend.storage.neo4j_client import Neo4jStorageClient
from backend.storage.qdrant_client import QdrantStorageClient
from backend.storage.source_registry import list_tenant_sources

logger = logging.getLogger(__name__)

router = APIRouter(tags=["admin"])


class DiscoverModelsRequest(BaseModel):
    """Request body for live per-provider model discovery."""

    provider: str
    api_key: str | None = None
    base_url: str | None = None
    force_refresh: bool = False


def _serialize_catalog_entry(
    entry,
    resolve_thinking_capability,
    *,
    is_local: bool = False,
    local_url: str | None = None,
    local_probe=None,
) -> dict:
    payload = entry.to_dict()
    if is_local:
        cap = resolve_thinking_capability(
            entry.id,
            base_url=local_url or "http://localhost:11434",
            runtime_probe=local_probe,
        )
    else:
        cap = resolve_thinking_capability(entry.id)
    payload["thinking"] = cap.to_dict()
    return payload

# Simple cache for models
_models_cache: dict = {}
_models_cache_time: float = 0


def _validate_provider_url(url: str, is_enterprise: bool = False) -> str:
    """Validate user-provided provider URL with DNS-resolving SSRF guard."""
    if not url:
        return url
    try:
        return validate_external_url(url, allow_private=not is_enterprise)
    except SsrfBlockedError as exc:
        raise HTTPException(
            status_code=400, detail="Disallowed provider URL"
        ) from exc


def _register_admin_stats_route(
    app_router, get_tenant_id, verify_infrastructure_access, limiter, config
):
    """Register all admin routes with injected auth dependencies."""

    @app_router.get("/api/admin/stats")
    def get_stats(tenant_id: str = Depends(verify_infrastructure_access)):
        try:
            config = get_config()
            qdrant = QdrantStorageClient.from_config(config)
            neo4j = Neo4jStorageClient.from_config(config)
            stats = {}
            try:
                from qdrant_client.http import models

                filter = models.Filter(
                    must=[
                        models.FieldCondition(
                            key="tenant_id", match=models.MatchValue(value=tenant_id)
                        )
                    ]
                )
                qdrant_points = qdrant.client.count(
                    collection_name=config.qdrant_collection_name, count_filter=filter
                )
                vector_count = qdrant_points.count
                stats["qdrant_points"] = vector_count
            except (httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
                sentry_sdk.capture_exception(e)
                logger.warning(f"Failed to get qdrant stats: {e}")
                vector_count = 0
            try:
                records = neo4j.execute_read(
                    "MATCH (n) WHERE n.tenant_id = $tenant_id RETURN count(n) AS count",
                    parameters={"tenant_id": tenant_id},
                )
                node_count = records[0]["count"] if records else 0
            except (httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
                sentry_sdk.capture_exception(e)
                logger.warning(f"Failed to get neo4j stats: {e}")
                node_count = 0
            try:
                source_count = len(
                    list_tenant_sources(
                        tenant_id, neo4j, qdrant, config.qdrant_collection_name
                    )
                )
            except (httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
                sentry_sdk.capture_exception(e)
                logger.warning(f"Failed to count tenant sources: {e}")
                source_count = 0
            finally:
                neo4j.close()
            return {
                "node_count": node_count,
                "vector_count": vector_count,
                "source_count": source_count,
                "tenant_id": tenant_id,
            }
        except (httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error getting stats: {e}")
            raise HTTPException(status_code=500, detail=str(e))


def _register_admin_models_routes(
    app_router, get_tenant_id, verify_infrastructure_access, limiter, config
):
    @app_router.get("/api/models")
    async def get_models(request: Request):
        """Returns available models, dynamically fetching from providers when possible."""
        global _models_cache, _models_cache_time
        import time

        gateway_mod = sys.modules.get("backend.api_gateway")
        force_cache_reset = (
            gateway_mod is not None
            and getattr(gateway_mod, "_cached_models", True) is None
        )

        if (
            force_cache_reset
            or time.time() - _models_cache_time > 300
            or not _models_cache
        ):
            config = get_config()
            models_dict = dict(DEFAULT_PROVIDER_MODELS)
            if config.llm_api_key and (
                not config.llm_base_url or "openai" in config.llm_base_url.lower()
            ):
                try:
                    async with httpx.AsyncClient() as client:
                        headers = {"Authorization": f"Bearer {config.llm_api_key}"}
                        if org_id := os.environ.get("OPENAI_ORGANIZATION"):
                            headers["OpenAI-Organization"] = org_id
                        base_url = (
                            config.llm_base_url or "https://api.openai.com/v1"
                        ).rstrip("/")
                        response = await client.get(
                            f"{base_url}/models", headers=headers, timeout=5.0
                        )
                        if response.status_code == 200:
                            data = response.json()
                            fetched_models = [m["id"] for m in data.get("data", [])]
                            regex = re.compile(
                                r"(text-davinci-003|gpt-|o\d+|chat-latest)"
                            )
                            exclude_regex = re.compile(r"audio|realtime")
                            filtered = [
                                m
                                for m in fetched_models
                                if regex.search(m) and not exclude_regex.search(m)
                            ]
                            instruct_models = [m for m in filtered if "instruct" in m]
                            other_models = [m for m in filtered if "instruct" not in m]
                            if other_models or instruct_models:
                                fetched_list = other_models + instruct_models
                                combined = list(
                                    dict.fromkeys(models_dict["OpenAI"] + fetched_list)
                                )
                                models_dict["OpenAI"] = combined
                except (httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
                    logging.warning(f"Failed to fetch dynamic OpenAI models: {e}")  # noqa: LOG015
            _models_cache = models_dict
            _models_cache_time = time.time()

        # Copy the cached models to append local ones for this request
        final_models_dict = dict(_models_cache)

        # Fetch Local models if BYOD header is provided
        local_url = request.headers.get("x-byod-local-url")
        if local_url:
            config = get_config()
            local_url = _validate_provider_url(
                local_url, is_enterprise=config.is_enterprise
            )
            base_local = local_url.rstrip("/")
            try:
                async with httpx.AsyncClient() as client:
                    resp = await client.get(f"{base_local}/models", timeout=3.0)
                    if resp.status_code == 200:
                        data = resp.json()
                        fetched = [m["id"] for m in data.get("data", [])]
                        if fetched:
                            final_models_dict["Local"] = fetched
            except (httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
                logging.warning(f"Failed to fetch dynamic Local models: {e}")  # noqa: LOG015

        return final_models_dict

    return get_models


def _register_admin_capabilities_route(
    app_router, get_models, get_tenant_id, verify_infrastructure_access, limiter, config
):
    @app_router.get("/api/models/capabilities")
    async def get_model_capabilities(request: Request):
        """Return per-model thinking/reasoning capabilities for UI filtering."""
        from backend.thinking_policy import (
            probe_local_runtime,
            resolve_thinking_capability,
        )

        models_by_provider = await get_models(request)
        capabilities: dict[str, dict] = {}
        local_url = request.headers.get("x-byod-local-url")

        local_probe = None
        local_models = models_by_provider.get("Local") or []
        if local_url and local_models:
            config = get_config()
            validated_url = _validate_provider_url(
                local_url, is_enterprise=config.is_enterprise
            )
            local_probe = await probe_local_runtime(validated_url, local_models)

        for provider, models in models_by_provider.items():
            for model in models:
                if provider == "Local":
                    cap = resolve_thinking_capability(
                        model,
                        base_url=local_url or "http://localhost:11434",
                        runtime_probe=local_probe,
                    )
                    capabilities[f"local::{model}"] = cap.to_dict()
                else:
                    cap = resolve_thinking_capability(model)
                    capabilities[model] = cap.to_dict()

        # Include legacy/deprecated catalog entries so capability lookups
        # stay accurate for older models in chat history or legacy mode.
        from backend.services.model_catalog import get_model_catalog_service

        for entries in get_model_catalog_service().get_catalog().values():
            for entry in entries:
                if entry.id not in capabilities:
                    capabilities[entry.id] = resolve_thinking_capability(
                        entry.id
                    ).to_dict()

        return capabilities


def _register_admin_catalog_routes(
    app_router, get_tenant_id, verify_infrastructure_access, limiter, config
):
    @app_router.get("/api/models/catalog")
    async def get_models_catalog(request: Request, refresh: bool = False):
        """Return structured 3-layer model catalog with capabilities & metadata."""
        from backend.services.model_catalog import (
            CANONICAL_TO_LEGACY_PROVIDER_KEY,
            get_model_catalog_service,
        )
        from backend.services.provider_discovery import (
            ProviderDiscoveryError,
            get_provider_discovery_service,
        )
        from backend.thinking_policy import (
            probe_local_runtime,
            resolve_thinking_capability,
        )

        catalog_service = get_model_catalog_service()
        catalog = catalog_service.get_catalog(force_refresh=refresh)

        providers_payload: dict[str, dict] = {}
        for canonical_key, legacy_name in CANONICAL_TO_LEGACY_PROVIDER_KEY.items():
            if canonical_key == "local":
                continue
            entries = catalog.get(canonical_key, [])
            providers_payload[canonical_key] = {
                "display_name": legacy_name,
                "models": [
                    _serialize_catalog_entry(entry, resolve_thinking_capability)
                    for entry in entries
                ],
            }

        # Include Local models if X-BYOD-Local-URL header is present
        local_models_list = []
        local_url = request.headers.get("x-byod-local-url")
        if local_url:
            cfg = get_config()
            validated_url = _validate_provider_url(
                local_url, is_enterprise=cfg.is_enterprise
            )
            try:
                discovered = await get_provider_discovery_service().discover(
                    "local", base_url=validated_url, force_refresh=refresh
                )
                local_probe = (
                    await probe_local_runtime(
                        validated_url, [m.id for m in discovered]
                    )
                    if discovered
                    else None
                )
                local_models_list = [
                    _serialize_catalog_entry(
                        entry,
                        resolve_thinking_capability,
                        is_local=True,
                        local_url=validated_url,
                        local_probe=local_probe,
                    )
                    for entry in discovered
                ]
            except ProviderDiscoveryError as exc:
                logger.warning("Local catalog discovery skipped: %s", exc.detail)

        providers_payload["local"] = {
            "display_name": "Local",
            "models": local_models_list,
        }
        return {
            "catalog_updated_at": catalog_service.get_synced_at(),
            "providers": providers_payload,
        }

    @app_router.post("/api/models/discover")
    @limiter.limit(getattr(config, "rate_limit_model_discover", "30/minute"))
    async def discover_provider_models(
        request: Request,
        body: DiscoverModelsRequest,
        _tenant_id: str = Depends(get_tenant_id),
    ):
        """Discover live models for a provider using a BYOK key or local URL."""
        from backend.services.provider_discovery import (
            ProviderDiscoveryError,
            get_provider_discovery_service,
        )
        from backend.thinking_policy import (
            probe_local_runtime,
            resolve_thinking_capability,
        )

        validated_url = body.base_url
        if validated_url:
            cfg = get_config()
            validated_url = _validate_provider_url(
                validated_url, is_enterprise=cfg.is_enterprise
            )

        try:
            discovered = await get_provider_discovery_service().discover(
                body.provider,
                api_key=body.api_key,
                base_url=validated_url,
                force_refresh=body.force_refresh,
            )
        except ProviderDiscoveryError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

        is_local = body.provider.strip().lower() == "local"
        local_probe = (
            await probe_local_runtime(validated_url, [m.id for m in discovered])
            if is_local and validated_url and discovered
            else None
        )
        return {
            "provider": body.provider.strip().lower(),
            "models": [
                _serialize_catalog_entry(
                    entry,
                    resolve_thinking_capability,
                    is_local=is_local,
                    local_url=validated_url,
                    local_probe=local_probe,
                )
                for entry in discovered
            ],
        }

    @app_router.get("/api/config/ui")
    async def get_ui_config():
        """Returns UI configuration URLs for the frontend."""
        config = get_config()
        return {
            "help_faq_url": config.help_faq_url,
            "terms_of_service_url": config.terms_of_service_url,
            "privacy_policy_url": config.privacy_policy_url,
        }

    @app_router.get("/health")
    async def health_check():
        return {"status": "ok"}


def _register_admin_integrity_routes(app_router, verify_infrastructure_access):
    """Register report-only Neo4j <-> Qdrant link integrity endpoint."""

    @app_router.get("/api/admin/integrity/links")
    async def get_link_integrity_report(
        tenant_id: str = Depends(verify_infrastructure_access),
    ):
        import asyncio
        from backend.services.link_reconciler import reconcile_tenant_links

        cfg = get_config()
        qdrant = QdrantStorageClient.from_config(cfg)
        neo4j = Neo4jStorageClient.from_config(cfg)
        report = await asyncio.to_thread(
            reconcile_tenant_links,
            tenant_id=tenant_id,
            neo4j_client=neo4j,
            qdrant_client=qdrant,
            collection_name=cfg.qdrant_collection_name,
        )
        return report.to_dict()


def register_admin_routes(
    app_router, get_tenant_id, verify_infrastructure_access, limiter, config
):
    """Register all admin routes with injected auth dependencies."""
    _register_admin_stats_route(
        app_router, get_tenant_id, verify_infrastructure_access, limiter, config
    )
    _register_admin_integrity_routes(app_router, verify_infrastructure_access)
    get_models = _register_admin_models_routes(
        app_router, get_tenant_id, verify_infrastructure_access, limiter, config
    )
    _register_admin_capabilities_route(
        app_router,
        get_models,
        get_tenant_id,
        verify_infrastructure_access,
        limiter,
        config,
    )
    _register_admin_catalog_routes(
        app_router, get_tenant_id, verify_infrastructure_access, limiter, config
    )
