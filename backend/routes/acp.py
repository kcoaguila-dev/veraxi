"""External ACP Agent Runtime routes (status, permission gate, cancel, close)."""

from __future__ import annotations

from typing import Any, Literal

from backend.acp.broker import get_acp_broker
from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel


class AcpPermissionRequest(BaseModel):
    request_id: str
    outcome: Literal["allow_once", "allow_session", "deny"] = "deny"


def register_acp_routes(
    app_router: Any, get_tenant_id: Any, _get_supabase: Any=None, config: Any=None, limiter: Any=None
) -> Any:
    """Register ACP runtime control routes with injected auth dependencies."""
    limit_dec = (
        limiter.limit(getattr(config, "rate_limit_chat", "60/minute"))
        if limiter is not None
        else (lambda fn: fn)
    )

    @app_router.get("/api/acp/status")
    async def acp_status(tenant_id: str = Depends(get_tenant_id)) -> Any:
        """Return ACP transport availability and read-only local usage summary."""
        return get_acp_broker().get_status(tenant_id)

    @app_router.post("/api/acp/sessions/{session_id}/permission")
    @limit_dec
    async def acp_resolve_permission(
        request: Request,
        session_id: str,
        payload: AcpPermissionRequest,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Resolve an interactive ``session/request_permission`` prompt."""
        ok = await get_acp_broker().resolve_permission(
            tenant_id=tenant_id,
            session_id=session_id,
            request_id=payload.request_id,
            outcome=payload.outcome,
        )
        if not ok:
            raise HTTPException(
                status_code=404,
                detail="ACP permission request not found or already resolved.",
            )
        return {"resolved": True, "outcome": payload.outcome}

    @app_router.post("/api/acp/sessions/{session_id}/cancel")
    @limit_dec
    async def acp_cancel_turn(
        request: Request,
        session_id: str,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Cancel an in-flight ACP prompt turn."""
        cancelled = await get_acp_broker().cancel_session(
            tenant_id=tenant_id,
            session_id=session_id,
        )
        return {"cancelled": cancelled}

    @app_router.delete("/api/acp/sessions/{session_id}")
    @limit_dec
    async def acp_close_session(
        request: Request,
        session_id: str,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Terminate an ACP session subprocess."""
        closed = await get_acp_broker().close_session(session_id, tenant_id=tenant_id)
        if not closed:
            raise HTTPException(status_code=404, detail="ACP session not found.")
        return {"closed": True}
