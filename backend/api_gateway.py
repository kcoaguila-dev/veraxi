"""Veraxi API Gateway — app factory, auth, middleware, and router registration.

This module is the FastAPI entrypoint. All endpoint logic lives in
``backend.routes.*`` sub-modules; this file wires them together and
provides shared auth dependencies.
"""

import asyncio
import hmac
import logging
import os
import sys
from contextlib import asynccontextmanager
from typing import Any

import jwt
import sentry_sdk
from arq import create_pool
from arq.connections import RedisSettings
from backend import context as byod_context
from backend.config import get_config
from backend.mcp_server.llm_loop import (
    answer_question,
    generate_chat_title,
    stream_answer_question,
)
from backend.models_config import DEFAULT_PROVIDER_MODELS
from backend.security.api_keys import resolve_api_key
from backend.security.moderation import moderate_text
from backend.storage.errors import SERVICE_BOUNDARY_ERRORS
from backend.storage.neo4j_client import Neo4jStorageClient
from backend.storage.qdrant_client import QdrantStorageClient
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from supabase import Client
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

# ---------------------------------------------------------------------------
# Logging & Sentry
# ---------------------------------------------------------------------------
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

from sentry_sdk.integrations.fastapi import FastApiIntegration  # noqa: E402

config = get_config()
if config.sentry_dsn:
    sentry_sdk.init(
        dsn=config.sentry_dsn,
        traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0.05")),
        profile_session_sample_rate=float(
            os.environ.get("SENTRY_PROFILES_SAMPLE_RATE", "0.0")
        ),
        integrations=[FastApiIntegration()],
    )

# ---------------------------------------------------------------------------
# JWKS (Supabase JWT validation)
# ---------------------------------------------------------------------------
jwks_url = f"{config.supabase_url}/auth/v1/.well-known/jwks.json"
jwks_client = PyJWKClient(jwks_url)

# ---------------------------------------------------------------------------
# Lifespan — Redis pool
# ---------------------------------------------------------------------------


async def _verify_github_app_startup(config: Any) -> None:
    """Non-blocking startup check for GitHub App credentials."""
    try:
        from backend.services import github_app_client as gh_client

        if not gh_client.is_configured(config):
            return
        ok, detail = await gh_client.verify_app_credentials(config)
        if ok:
            logger.info("%s", detail)
        else:
            # Do not log ``detail``: it is built from credential-verification
            # failures (JWT minting / GitHub /app diagnostics) and may embed
            # exception text or configured credential identifiers.
            logger.error("GitHub App credential preflight failed")
    except (ImportError,) + SERVICE_BOUNDARY_ERRORS as exc:
        logger.warning("GitHub App startup verification error: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI) -> Any:
    config = get_config()
    if config.redis_url.startswith("memory://"):
        from backend.storage.memory_redis import InMemoryRedisPool

        app.state.redis = InMemoryRedisPool()
    else:
        from backend.worker import _json_job_deserializer, _json_job_serializer

        app.state.redis = await create_pool(
            RedisSettings.from_dsn(config.redis_url),
            job_serializer=_json_job_serializer,
            job_deserializer=_json_job_deserializer,
        )

    verify_task: asyncio.Task[None] | None = None
    if "pytest" not in sys.modules:
        verify_task = asyncio.create_task(_verify_github_app_startup(config))

    from backend.routes.mcp_transport import reset_streamable_session_manager
    from backend.storage.runtime_clients import set_runtime_redis

    set_runtime_redis(app.state.redis)
    session_manager = reset_streamable_session_manager()
    try:
        async with session_manager.run():
            yield
    finally:
        if verify_task is not None and not verify_task.done():
            verify_task.cancel()
        if hasattr(app.state.redis, "aclose"):
            await app.state.redis.aclose()
        else:
            await app.state.redis.close()


app = FastAPI(
    title="Veraxi Intelligence Engine",
    description="Sovereign Hybrid GraphRAG & MCP Intelligence Platform",
    version="1.0.0",
    lifespan=lifespan,
)

# ---------------------------------------------------------------------------
# Rate Limiter
# ---------------------------------------------------------------------------


def get_auth_token_key(request: Request) -> str:
    auth = request.headers.get("Authorization")
    if auth and auth.startswith("Bearer "):
        import hashlib

        digest = hashlib.sha256(auth[7:].encode("utf-8")).hexdigest()
        return f"bearer:{digest}"
    return get_remote_address(request)


test_storage = "memory://" if "pytest" in sys.modules else config.redis_url
limiter = Limiter(key_func=get_auth_token_key, storage_uri=test_storage)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]

# ---------------------------------------------------------------------------
# CORS
# ---------------------------------------------------------------------------
_cors_origins = [o.strip() for o in config.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials="*" not in _cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# BYOD Context Middleware
# ---------------------------------------------------------------------------


from backend.security.byod_verify import (  # noqa: E402
    ByodVerificationError,
    verify_byod_endpoints,
)
from backend.security.ssrf import (  # noqa: E402
    SsrfBlockedError,
    validate_byod_neo4j_uri,
    validate_byod_qdrant_url,
)
from fastapi.responses import JSONResponse  # noqa: E402


class ByodContextMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> Any:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))

        def get_header(key: str) -> str | None:
            val = headers.get(key.encode("latin-1"))
            return val.decode("latin-1") if val else None

        neo4j_uri = get_header("x-byod-neo4j-uri")
        qdrant_url = get_header("x-byod-qdrant-url")
        allow_private = not bool(getattr(get_config(), "is_enterprise", False))

        try:
            if neo4j_uri:
                neo4j_uri = validate_byod_neo4j_uri(
                    neo4j_uri, allow_private=allow_private, resolve_dns=False
                )
            if qdrant_url:
                qdrant_url = validate_byod_qdrant_url(
                    qdrant_url, allow_private=allow_private, resolve_dns=False
                )
        except SsrfBlockedError:
            response = JSONResponse(
                status_code=400,
                content={"detail": "Disallowed BYOD database URI."},
            )
            await response(scope, receive, send)
            return

        tokens = (
            (byod_context.request_neo4j_uri, byod_context.request_neo4j_uri.set(neo4j_uri)),
            (
                byod_context.request_neo4j_user,
                byod_context.request_neo4j_user.set(get_header("x-byod-neo4j-user")),
            ),
            (
                byod_context.request_neo4j_pass,
                byod_context.request_neo4j_pass.set(get_header("x-byod-neo4j-pass")),
            ),
            (byod_context.request_qdrant_url, byod_context.request_qdrant_url.set(qdrant_url)),
            (
                byod_context.request_qdrant_key,
                byod_context.request_qdrant_key.set(get_header("x-byod-qdrant-key")),
            ),
            (
                byod_context.request_browserbase_key,
                byod_context.request_browserbase_key.set(
                    get_header("x-byod-browserbase-key")
                ),
            ),
        )
        try:
            await self.app(scope, receive, send)
        finally:
            for ctx_var, token in tokens:
                ctx_var.reset(token)


app.add_middleware(ByodContextMiddleware)
_trusted_proxy_hosts: str | list[str] = (
    "*"
    if config.trusted_proxy_hosts.strip() == "*"
    else [h.strip() for h in config.trusted_proxy_hosts.split(",") if h.strip()]
)
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=_trusted_proxy_hosts)


# ---------------------------------------------------------------------------
# Auth Dependencies (shared across routers)
# ---------------------------------------------------------------------------
security = HTTPBearer(auto_error=False)


def _get_jwt_payload(token: str) -> dict:
    try:
        signing_key = jwks_client.get_signing_key_from_jwt(token)
        issuer = (
            f"{config.supabase_url.rstrip('/')}/auth/v1"
            if config.supabase_url
            else None
        )
        return jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256", "ES256"],
            audience="authenticated",
            issuer=issuer,
        )
    except jwt.ExpiredSignatureError as e:
        logger.warning(f"JWT Expired: {e}")
        raise HTTPException(status_code=401, detail="Token has expired")
    except jwt.InvalidAudienceError as e:
        logger.warning(f"JWT Invalid Audience: {e}")
        raise HTTPException(
            status_code=401, detail="Invalid audience. Expected 'authenticated'."
        )
    except jwt.InvalidTokenError as e:
        logger.warning(f"JWT Validation Error: {e}")
        raise HTTPException(status_code=401, detail="Invalid token")


def _decode_and_validate_jwt(token: str) -> str:
    payload = _get_jwt_payload(token)
    tenant_id = payload.get("sub")
    if not tenant_id:
        raise HTTPException(
            status_code=401, detail="Invalid token: missing sub (user ID) claim"
        )
    return tenant_id


# Lazy Supabase service-role client — used for API key lookups.
_supabase_client: "Client | None" = None


def _get_supabase() -> "Client | None":
    """Return a cached Supabase service-role client, or None if not configured."""
    global _supabase_client
    if _supabase_client is not None:
        return _supabase_client
    from backend.storage.runtime_clients import get_supabase_client

    _supabase_client = get_supabase_client()
    return _supabase_client


def _is_valid_internal_token(request: Request) -> bool:
    internal_token = request.headers.get("x-internal-token")
    return bool(
        internal_token
        and config.internal_service_key
        and hmac.compare_digest(internal_token, config.internal_service_key)
    )


def _resolve_authenticated_tenant_id(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
) -> str:
    active_config = get_config()
    if not active_config.auth_enabled:
        header_tenant = request.headers.get("x-tenant-id")
        if header_tenant:
            return header_tenant
        return "local_personal_user"

    # Allow authenticated internal loopback/service calls
    if _is_valid_internal_token(request):
        header_tenant = request.headers.get("x-tenant-id")
        if header_tenant:
            return header_tenant
        return "internal_admin"

    if not credentials:
        logger.warning(
            "No credentials provided in request headers (Authorization header missing or invalid)"
        )
        raise HTTPException(status_code=401, detail="Not authenticated")
    token = credentials.credentials
    if token.startswith("vx-"):
        sb = _get_supabase()
        if not sb:
            raise HTTPException(
                status_code=500, detail="Supabase not configured for API keys"
            )
        return resolve_api_key(token, sb)
    return _decode_and_validate_jwt(token)


_GUEST_ALLOWED_PREFIXES = ("/api/chat", "/api/artifacts", "/api/models/discover")
_GUEST_BLOCKED_PREFIXES = ("/api/chat/files", "/api/chat/upload_attachment")


def _path_allows_guest(path: str) -> bool:
    import posixpath
    import re

    collapsed = re.sub(r"/+", "/", path)
    if ".." in collapsed.split("/"):
        return False
    normalized = posixpath.normpath(collapsed)
    if not normalized.startswith("/"):
        normalized = "/" + normalized
    if any(normalized.startswith(b) for b in _GUEST_BLOCKED_PREFIXES):
        return False
    return any(normalized.startswith(p) for p in _GUEST_ALLOWED_PREFIXES)


def get_tenant_id(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(security),  # noqa: B008
) -> str:
    """Authenticate caller; allow BYOK guest header only on guest-aware routes."""
    is_guest_request = (
        request.headers.get("x-guest") == "true"
        or request.query_params.get("guest") == "true"
    )
    if is_guest_request and not credentials and _path_allows_guest(request.url.path):
        return "local_guest"
    return _resolve_authenticated_tenant_id(request, credentials)


async def is_tenant_subscribed(request: Request, tenant_id: str) -> bool:
    cache_key = f"tenant:{tenant_id}:subscription_status"
    cached = await request.app.state.redis.get(cache_key)
    if cached is not None:
        is_subscribed = cached.decode("utf-8") == "true"
    else:
        import asyncio

        def _fetch_sub() -> Any:
            sb = _get_supabase()
            if not sb:
                return False
            try:
                res = (
                    sb.table("users")
                    .select("is_subscribed")
                    .eq("id", tenant_id)
                    .execute()
                )
                if res.data and len(res.data) > 0:
                    first_row = res.data[0]
                    if isinstance(first_row, dict):
                        return bool(first_row.get("is_subscribed", False))
            except Exception as e:  # noqa: BLE001 — PostgREST/Supabase SDK raises APIError (Exception subclass)
                logger.error(f"Failed to check subscription status: {e}")
            return False

        is_subscribed = await asyncio.to_thread(_fetch_sub)
        await request.app.state.redis.setex(
            cache_key, 86400, "true" if is_subscribed else "false"
        )
    return is_subscribed


async def verify_infrastructure_access(
    request: Request,
    tenant_id: str = Depends(get_tenant_id),
) -> str:
    if tenant_id == "local_guest":
        return tenant_id

    # Internal service token or ephemeral namespaces bypass subscription checks
    if _is_valid_internal_token(request):
        return tenant_id

    if tenant_id.startswith("ephemeral_"):
        return tenant_id

    active_config = get_config()
    if not active_config.is_enterprise or not active_config.auth_enabled:
        return tenant_id
    admin_ids = active_config.admin_tenant_ids
    if (
        tenant_id in admin_ids
        or tenant_id.replace("user_", "") in admin_ids
        or f"user_{tenant_id}" in admin_ids
    ):
        return tenant_id
    uri = byod_context.request_neo4j_uri.get()
    qdrant = byod_context.request_qdrant_url.get()
    if uri and qdrant:
        redis_client = getattr(request.app.state, "redis", None)
        try:
            await verify_byod_endpoints(
                redis_client,
                tenant_id,
                uri,
                byod_context.request_neo4j_user.get(),
                byod_context.request_neo4j_pass.get(),
                qdrant,
                byod_context.request_qdrant_key.get(),
                allow_private=not bool(active_config.is_enterprise),
            )
        except ByodVerificationError as exc:
            raise HTTPException(status_code=402, detail=str(exc)) from exc
        request.state.require_byod = True
        return tenant_id

    is_subscribed = await is_tenant_subscribed(request, tenant_id)
    if is_subscribed:
        return tenant_id
    raise HTTPException(
        status_code=402,
        detail="Payment Required: Free tier users must configure Bring Your Own Database (BYOD) infrastructure in Settings.",
    )


# ---------------------------------------------------------------------------
# Register all route modules
# ---------------------------------------------------------------------------
from backend.routes.acp import register_acp_routes  # noqa: E402
from backend.routes.admin import register_admin_routes  # noqa: E402
from backend.routes.api_keys import register_api_key_routes  # noqa: E402
from backend.routes.artifacts import register_artifact_routes  # noqa: E402
from backend.routes.chat import register_chat_routes  # noqa: E402
from backend.routes.code_intel import register_code_intel_routes  # noqa: E402
from backend.routes.corpus_insights import register_corpus_insights_routes  # noqa: E402
from backend.routes.evals import register_eval_routes  # noqa: E402
from backend.routes.files import register_file_routes  # noqa: E402
from backend.routes.gdpr import register_gdpr_routes  # noqa: E402
from backend.routes.github_app import register_github_app_routes  # noqa: E402
from backend.routes.ingestion import register_ingestion_routes  # noqa: E402
from backend.routes.integrations import register_integration_routes  # noqa: E402
from backend.routes.mcp_transport import register_mcp_transport_routes  # noqa: E402
from backend.routes.memories import register_memory_routes  # noqa: E402
from backend.routes.payments import register_payment_routes  # noqa: E402
from backend.routes.projects import register_project_routes  # noqa: E402
from backend.routes.sandboxes import register_sandbox_routes  # noqa: E402
from backend.routes.sync import register_sync_routes  # noqa: E402
from backend.routes.tts import register_tts_routes  # noqa: E402
from backend.routes.usage import register_usage_routes  # noqa: E402

register_chat_routes(
    app, get_tenant_id, verify_infrastructure_access, limiter, config
)
register_ingestion_routes(
    app, get_tenant_id, verify_infrastructure_access, limiter, config
)
register_tts_routes(app, get_tenant_id, verify_infrastructure_access, limiter, config)
register_payment_routes(
    app, get_tenant_id, verify_infrastructure_access, limiter, config
)
register_admin_routes(app, get_tenant_id, verify_infrastructure_access, limiter, config)
register_project_routes(
    app, get_tenant_id, verify_infrastructure_access, limiter, config
)
register_file_routes(app, get_tenant_id, verify_infrastructure_access, limiter, config)
register_artifact_routes(
    app, get_tenant_id, verify_infrastructure_access, limiter, config
)
register_api_key_routes(app, get_tenant_id, _get_supabase)
register_integration_routes(app, get_tenant_id, _get_supabase, config)
register_sandbox_routes(
    app,
    get_tenant_id,
    _get_supabase,
    config,
    verify_infrastructure_access=verify_infrastructure_access,
    limiter=limiter,
)
register_memory_routes(app, get_tenant_id, _get_supabase, config)
register_usage_routes(app, get_tenant_id, _get_supabase, config)
register_acp_routes(app, get_tenant_id, _get_supabase, config, limiter=limiter)
register_corpus_insights_routes(
    app,
    get_tenant_id,
    _get_supabase,
    config,
    verify_infrastructure_access=verify_infrastructure_access,
    limiter=limiter,
)
register_code_intel_routes(
    app,
    get_tenant_id,
    _get_supabase,
    config,
    verify_infrastructure_access=verify_infrastructure_access,
    limiter=limiter,
)
register_github_app_routes(
    app,
    get_tenant_id,
    _get_supabase,
    config,
    verify_infrastructure_access=verify_infrastructure_access,
    limiter=limiter,
)
register_eval_routes(app, get_tenant_id, _get_supabase, config, limiter=limiter)
register_sync_routes(app, get_tenant_id, _get_supabase, config)
register_gdpr_routes(app, get_tenant_id, verify_infrastructure_access, limiter, config)
register_mcp_transport_routes(
    app, get_tenant_id, verify_infrastructure_access, limiter, config
)


# ---------------------------------------------------------------------------
# Backward-compatible re-exports for existing tests.
# Tests import e.g. ``from backend.api_gateway import app, get_tenant_id``
# and patch ``backend.api_gateway.moderate_text``.  These re-exports keep
# those paths working without requiring test modifications.
# ---------------------------------------------------------------------------
from backend.routes.ingestion import _ensure_schema_exists  # noqa: E402
from backend.storage.quota import check_tenant_hard_cap  # noqa: E402

__all__ = [
    "DEFAULT_PROVIDER_MODELS",
    "Neo4jStorageClient",
    "QdrantStorageClient",
    "_ensure_schema_exists",
    "answer_question",
    "app",
    "check_tenant_hard_cap",
    "config",
    "generate_chat_title",
    "get_tenant_id",
    "limiter",
    "moderate_text",
    "stream_answer_question",
    "verify_infrastructure_access",
]
