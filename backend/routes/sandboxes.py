"""Hybrid sandbox endpoints (cloud / remote MCP / local runner).

Follows the ``routes/integrations.py`` registration pattern: routes
are registered with injected auth dependencies and reach Supabase
through the gateway's ``_get_supabase``. When Supabase is unavailable
(stateless local mode) the config/session endpoints return 501.

Secrets are never returned: config responses go through
:func:`backend.services.sandbox_store.public_view`, which exposes
only ``has_secrets``. The runner WebSocket authenticates with the
per-tenant runner token stored (Fernet-encrypted) in the tenant's
sandbox config secrets.
"""

import asyncio
import logging
import time
from typing import Any

import sentry_sdk
from backend.sandbox.base import normalize_settings
from backend.sandbox.git_diff import (
    GitError,
    NotGitRepoError,
    PathValidationError,
    collect_session_diff,
    get_repo_root,
    git_add_paths,
    git_apply_hunk_patch,
    git_commit,
    git_revert_paths,
    validate_repo_paths,
)
from backend.sandbox.manager import SandboxManager
from backend.sandbox.ws_runner_provider import GLOBAL_REGISTRY, WsRunnerProvider
from backend.services import sandbox_store as store
from backend.storage.errors import SERVICE_BOUNDARY_ERRORS
from fastapi import Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

logger = logging.getLogger(__name__)

_manager_override: SandboxManager | None = None


def set_sandbox_manager(manager: SandboxManager | None) -> None:
    """Inject the SandboxManager used by the routes (test seam)."""
    global _manager_override
    _manager_override = manager


def _require_supabase(_get_supabase: Any) -> Any:
    sb = _get_supabase()
    if not sb:
        raise HTTPException(
            status_code=501,
            detail="Sandboxes are not supported in stateless local mode",
        )
    return sb


class SandboxConfigPutRequest(BaseModel):
    provider: str | None = None
    display_name: str | None = None
    base_image: str | None = None
    cpu_cores: int | None = None
    memory_mb: int | None = None
    disk_gb: int | None = None
    idle_timeout_sec: int | None = None
    max_session_sec: int | None = None
    autonomy_mode: str | None = None
    egress_mode: str | None = None
    allowed_domains: list[str] | None = None
    isolate_git_branch: bool | None = None
    config: dict | None = None
    is_active: bool | None = None
    secrets: dict | None = None


class SandboxTestRequest(BaseModel):
    repo_url: str | None = None


class SandboxApproveRequest(BaseModel):
    approve: bool = True
    tool_name: str | None = None


class SandboxPathsRequest(BaseModel):
    paths: list[str] = []


class SandboxCommitRequest(BaseModel):
    message: str = ""


def _session_provider(mgr: Any, tenant_id: str, session_id: str) -> Any:
    """Resolve a live session's provider, fail-closed on tenant mismatch."""
    entry = mgr.get_session(session_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Sandbox session not found")
    provider, info = entry
    session_tenant = getattr(info, "tenant_id", None)
    if not session_tenant or session_tenant != tenant_id:
        raise HTTPException(status_code=404, detail="Sandbox session not found")
    return provider


async def _validated_paths(mgr: Any, tenant_id: Any, session_id: Any, paths: Any) -> Any:
    provider = _session_provider(mgr, tenant_id, session_id)
    try:
        root = await get_repo_root(provider, session_id)
    except NotGitRepoError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    try:
        return provider, validate_repo_paths(paths, root)
    except PathValidationError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


class SandboxHunkRequest(BaseModel):
    path: str
    lines: list[str]
    accept: bool = True


def _register_sandbox_config_routes(
    app_router: Any, get_tenant_id: Any, infra_dep: Any, ingest_limit: Any, _get_supabase: Any, config: Any, _manager: Any
) -> Any:
    """Register sandbox config and smoke-test endpoints."""

    @app_router.get("/api/v1/sandboxes/config")
    async def get_sandbox_config(tenant_id: str = Depends(get_tenant_id)) -> Any:
        """Return the tenant's sandbox config (secrets masked)."""
        sb = _require_supabase(_get_supabase)
        try:
            row = await asyncio.to_thread(store.get_config, sb, tenant_id)
            if row is None:
                defaults = normalize_settings(None, config)
                defaults["tenant_id"] = tenant_id
                return store.public_view(defaults)
            return store.public_view(row)
        except HTTPException:
            raise
        except Exception as e:
            store.report_error(e)
            raise HTTPException(status_code=500, detail="Failed to load sandbox config") from e

    @app_router.put("/api/v1/sandboxes/config")
    async def put_sandbox_config(
        payload: SandboxConfigPutRequest,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Create/update the tenant's sandbox config.

        Provided ``secrets`` are merged over the stored set and
        Fernet-encrypted; they are never returned.
        """
        sb = _require_supabase(_get_supabase)
        try:
            data = payload.model_dump(exclude={"secrets"}, exclude_none=True)
            try:
                store.validate_config_fields(data)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e)) from e
            merged_secrets = None
            if payload.secrets is not None:
                existing = await asyncio.to_thread(store.get_config, sb, tenant_id)
                current = store.decrypt_row_secrets(existing) if existing else {}
                merged_secrets = {**current, **payload.secrets}
            row = await asyncio.to_thread(
                store.upsert_config, sb, tenant_id, data, merged_secrets
            )
            return store.public_view(row)
        except HTTPException:
            raise
        except Exception as e:
            store.report_error(e)
            raise HTTPException(status_code=500, detail="Failed to save sandbox config") from e

def _register_sandbox_test_route(
    app_router: Any, infra_dep: Any, ingest_limit: Any, _get_supabase: Any, _manager: Any
) -> Any:
    """Register sandbox smoke-test endpoint."""

    @app_router.post("/api/v1/sandboxes/test")
    @ingest_limit
    async def test_sandbox(
        request: Request,
        payload: SandboxTestRequest | None = None,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Boot a sandbox, run a smoke command, report latency, tear down."""
        sb = _get_supabase()
        mgr = _manager(sb)
        started = time.monotonic()
        session_id = None
        try:
            info = await mgr.start_session(
                tenant_id, repo_url=(payload.repo_url if payload else None)
            )
            session_id = info.session_id
            provider = mgr.provider_for(session_id)
            output_parts: list[str] = []
            exit_code = None
            async for event in provider.exec_command(
                session_id, "uname -a && git --version", timeout_sec=60
            ):
                if event.kind in ("stdout", "stderr"):
                    output_parts.append(event.data)
                elif event.kind == "exit":
                    exit_code = event.exit_code
            latency_ms = int((time.monotonic() - started) * 1000)
            return {
                "status": "running" if exit_code in (0, None) else "error",
                "provider": info.provider,
                "session_id": session_id,
                "latency_ms": latency_ms,
                "output": "".join(output_parts),
                "exit_code": exit_code,
            }
        except HTTPException:
            raise
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(status_code=502, detail=f"Sandbox test failed: {e}") from e
        finally:
            if session_id:
                try:
                    await mgr.stop_session(session_id)
                except Exception as e:  # noqa: BLE001 — Teardown must not mask the result.
                    sentry_sdk.capture_exception(e)
                    logger.warning("Sandbox test teardown failed: %s", e)

def _register_sandbox_session_routes(app_router: Any, get_tenant_id: Any, _get_supabase: Any, _manager: Any) -> Any:
    """Register sandbox session listing, pause, delete, and approval endpoints."""

    @app_router.get("/api/v1/sandboxes/sessions")
    async def list_sandbox_sessions(tenant_id: str = Depends(get_tenant_id)) -> Any:
        """List the tenant's sandbox sessions."""
        sb = _get_supabase()
        mgr = _manager(sb)
        try:
            sessions: dict[str, dict] = {}
            if sb is not None:
                rows = await asyncio.to_thread(store.list_sessions, sb, tenant_id)
                for row in rows:
                    sessions[str(row.get("id"))] = store.session_public_view(row)
            for info in mgr.list_session_infos(tenant_id):
                sessions[info.session_id] = info.public_view()
            return {"sessions": list(sessions.values())}
        except Exception as e:
            store.report_error(e)
            raise HTTPException(status_code=500, detail="Failed to list sandbox sessions") from e

    @app_router.post("/api/v1/sandboxes/sessions/{session_id}/pause")
    async def pause_sandbox_session(
        session_id: str, tenant_id: str = Depends(get_tenant_id)
    ) -> Any:
        sb = _get_supabase()
        mgr = _manager(sb)
        entry = mgr.get_session(session_id)
        if entry is not None and getattr(entry[1], "tenant_id", None) != tenant_id:
            entry = None
        row = None
        if sb is not None:
            row = await asyncio.to_thread(store.get_session, sb, tenant_id, session_id)
        if entry is None and row is None:
            raise HTTPException(status_code=404, detail="Sandbox session not found")
        try:
            if entry is not None:
                info = await mgr.pause_session(session_id)
                return info.public_view()
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(status_code=502, detail=f"Failed to pause sandbox: {e}") from e
        await asyncio.to_thread(
            store.update_session, sb, tenant_id, session_id, {"status": "paused"}
        )
        row = await asyncio.to_thread(store.get_session, sb, tenant_id, session_id)
        return store.session_public_view(row or {})

def _register_sandbox_session_control_routes(
    app_router: Any, get_tenant_id: Any, _get_supabase: Any, _manager: Any
) -> Any:
    """Register sandbox session delete and tool-approval endpoints."""

    @app_router.delete("/api/v1/sandboxes/sessions/{session_id}")
    async def delete_sandbox_session(
        session_id: str, tenant_id: str = Depends(get_tenant_id)
    ) -> Any:
        sb = _get_supabase()
        mgr = _manager(sb)
        entry = mgr.get_session(session_id)
        if entry is not None and getattr(entry[1], "tenant_id", None) != tenant_id:
            entry = None
        row = None
        if sb is not None:
            row = await asyncio.to_thread(store.get_session, sb, tenant_id, session_id)
        if entry is None and row is None:
            raise HTTPException(status_code=404, detail="Sandbox session not found")
        if entry is not None:
            await mgr.stop_session(session_id)
        if sb is not None and row is not None:
            await asyncio.to_thread(store.delete_session, sb, tenant_id, session_id)
        return {"status": "stopped", "session_id": session_id}

    @app_router.post("/api/v1/sandboxes/sessions/{session_id}/approve")
    async def approve_sandbox_session(
        session_id: str,
        payload: SandboxApproveRequest,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Resolve a pending ``approval_required`` sandbox tool call."""
        sb = _get_supabase()
        mgr = _manager(sb)
        entry = mgr.get_session(session_id)
        if entry is not None and getattr(entry[1], "tenant_id", None) != tenant_id:
            entry = None
        row = None
        if sb is not None:
            row = await asyncio.to_thread(store.get_session, sb, tenant_id, session_id)
        if entry is None and row is None:
            raise HTTPException(status_code=404, detail="Sandbox session not found")
        result = mgr.approve_session(session_id, payload.approve, payload.tool_name)
        return {"status": "approved" if payload.approve else "rejected", **result}

def _register_sandbox_diff_routes(app_router: Any, get_tenant_id: Any, _get_supabase: Any, _manager: Any) -> Any:
    """Register sandbox diff, accept, and revert endpoints."""

    @app_router.get("/api/v1/sandboxes/sessions/{session_id}/diff")
    async def get_sandbox_diff(
        session_id: str,
        turn_id: str = "",
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Read-only git diff summary for one session (Code Mode Phase 2)."""
        sb = _get_supabase()
        mgr = _manager(sb)
        provider = _session_provider(mgr, tenant_id, session_id)
        try:
            return await collect_session_diff(provider, session_id, turn_id=turn_id)
        except NotGitRepoError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except GitError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(status_code=502, detail=f"Sandbox diff failed: {e}") from e

    @app_router.post("/api/v1/sandboxes/sessions/{session_id}/files/accept")
    async def accept_sandbox_files(
        session_id: str,
        payload: SandboxPathsRequest,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Stage the given files (``git add -- <path>`` per file)."""
        sb = _get_supabase()
        mgr = _manager(sb)
        provider, rel_paths = await _validated_paths(
            mgr, tenant_id, session_id, payload.paths
        )
        try:
            await git_add_paths(provider, session_id, rel_paths)
        except GitError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(status_code=502, detail=f"Sandbox accept failed: {e}") from e
        return {"session_id": session_id, "accepted": rel_paths}

    @app_router.post("/api/v1/sandboxes/sessions/{session_id}/files/revert")
    async def revert_sandbox_files(
        session_id: str,
        payload: SandboxPathsRequest,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Revert the given files: checkout tracked, remove untracked."""
        sb = _get_supabase()
        mgr = _manager(sb)
        provider, rel_paths = await _validated_paths(
            mgr, tenant_id, session_id, payload.paths
        )
        try:
            await git_revert_paths(provider, session_id, rel_paths)
        except GitError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(status_code=502, detail=f"Sandbox revert failed: {e}") from e
        return {"session_id": session_id, "reverted": rel_paths}

def _register_sandbox_commit_and_ws_routes(
    app_router: Any, get_tenant_id: Any, _get_supabase: Any, _manager: Any
) -> Any:
    """Register sandbox hunk-apply and commit endpoints."""

    @app_router.post("/api/v1/sandboxes/sessions/{session_id}/hunks/apply")
    async def apply_sandbox_hunk(
        session_id: str,
        payload: SandboxHunkRequest,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Stage or revert a single unified-diff hunk for one validated path."""
        sb = _get_supabase()
        mgr = _manager(sb)
        provider, rel_paths = await _validated_paths(
            mgr, tenant_id, session_id, [payload.path]
        )
        try:
            await git_apply_hunk_patch(
                provider,
                session_id,
                rel_paths[0],
                payload.lines,
                accept=payload.accept,
            )
        except GitError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=502, detail=f"Sandbox hunk apply failed: {e}"
            ) from e
        return {
            "session_id": session_id,
            "path": rel_paths[0],
            "accepted": payload.accept,
        }

    @app_router.post("/api/v1/sandboxes/sessions/{session_id}/commit")
    async def commit_sandbox_files(
        session_id: str,
        payload: SandboxCommitRequest,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Commit staged files with the user's message. NEVER pushes."""
        if not payload.message or not payload.message.strip():
            raise HTTPException(status_code=400, detail="Commit message must not be empty")
        sb = _get_supabase()
        mgr = _manager(sb)
        provider = _session_provider(mgr, tenant_id, session_id)
        try:
            await get_repo_root(provider, session_id)
        except NotGitRepoError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(status_code=502, detail=f"Sandbox commit failed: {e}") from e
        try:
            await git_commit(provider, session_id, payload.message.strip())
        except GitError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(status_code=502, detail=f"Sandbox commit failed: {e}") from e
        return {"session_id": session_id, "committed": True, "message": payload.message.strip()}

def _register_sandbox_ws_route(app_router: Any, _get_supabase: Any, _manager: Any) -> None:
    """Register local sandbox runner WebSocket endpoint."""

    @app_router.websocket("/api/v1/sandboxes/runner/ws")
    async def runner_websocket(websocket: WebSocket) -> None:
        """Outbound runner tunnel: one socket per tenant, token-auth'd."""
        tenant_id = websocket.query_params.get("tenant_id") or ""
        token = websocket.query_params.get("token") or ""
        if not token:
            auth = websocket.headers.get("authorization") or ""
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
        sb = _get_supabase()
        mgr = _manager(sb)
        if not tenant_id or not mgr.validate_runner_token(tenant_id, token):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        provider = WsRunnerProvider({}, {}, registry=GLOBAL_REGISTRY)
        GLOBAL_REGISTRY.register(tenant_id, websocket)
        logger.info("veraxi-runner connected for tenant %s", tenant_id)
        try:
            while True:
                raw = await websocket.receive_text()
                await provider.handle_message(tenant_id, raw)
        except WebSocketDisconnect:
            logger.info("veraxi-runner disconnected for tenant %s", tenant_id)
        except SERVICE_BOUNDARY_ERRORS as e:
            sentry_sdk.capture_exception(e)
            logger.warning("Runner websocket error for tenant %s: %s", tenant_id, e)
        finally:
            GLOBAL_REGISTRY.unregister(tenant_id, websocket)


def register_sandbox_routes(
    app_router: Any,
    get_tenant_id: Any,
    _get_supabase: Any,
    config: Any=None,
    manager: Any=None,
    verify_infrastructure_access: Any=None,
    limiter: Any=None,
) -> Any:
    """Register all sandbox routes with injected auth dependencies."""
    injected_manager = manager
    infra_dep = verify_infrastructure_access or get_tenant_id
    ingest_limit = (
        limiter.limit(getattr(config, "rate_limit_ingest", "20/minute"))
        if limiter is not None
        else (lambda fn: fn)
    )

    def _manager(sb: Any=None) -> SandboxManager:
        mgr = injected_manager or _manager_override
        if mgr is not None:
            if sb is not None:
                mgr.set_supabase(sb)
            return mgr
        return SandboxManager(supabase=sb, config=config)

    _register_sandbox_config_routes(
        app_router, get_tenant_id, infra_dep, ingest_limit, _get_supabase, config, _manager
    )
    _register_sandbox_test_route(
        app_router, infra_dep, ingest_limit, _get_supabase, _manager
    )
    _register_sandbox_session_routes(app_router, get_tenant_id, _get_supabase, _manager)
    _register_sandbox_session_control_routes(
        app_router, get_tenant_id, _get_supabase, _manager
    )
    _register_sandbox_diff_routes(app_router, get_tenant_id, _get_supabase, _manager)
    _register_sandbox_commit_and_ws_routes(
        app_router, get_tenant_id, _get_supabase, _manager
    )
    _register_sandbox_ws_route(app_router, _get_supabase, _manager)
