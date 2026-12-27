"""ACP Session Broker — local stdio transport for self-hosted/desktop mode."""

from __future__ import annotations

import logging
import os
import subprocess
from collections.abc import AsyncGenerator
from typing import Any

import sentry_sdk

from backend.acp.driver import AcpDriverError, LocalAcpDriver
from backend.acp.protocol import (
    build_friendly_acp_error,
    friendly_acp_exception_error,
)
from backend.acp.usage_reader import read_local_usage_summary
from backend.config import get_config

logger = logging.getLogger(__name__)

DEFAULT_ANTIGRAVITY_MODELS: list[str] = [
    "gemini-4-neon-high",
    "gemini-4-neon-xhigh",
    "gemini-4-neon-medium",
    "gemini-4-neon-low",
    "gemini-4-carbon-high",
    "gemini-4-carbon-medium",
    "gemini-4-carbon-low",
    "gemini-4-argon-high",
    "gemini-4-argon-medium",
    "gemini-4-argon-low",
    "gemini-4-hydrogen-high",
    "gemini-4-hydrogen-xhigh",
    "gemini-4-hydrogen-medium",
    "gemini-4-hydrogen-low",
    "gemini-pro-orchestrator-neon",
    "gemini-pro-orchestrator",
    "gemini-pro-orchestrator-argon",
    "gemini-3.8-flash-high",
    "gemini-3.8-flash-medium",
    "gemini-3.8-flash-low",
    "claude-opus-5-5-high",
    "claude-opus-5-5-medium",
    "claude-opus-5-5-low",
    "claude-sonnet-5-5-high",
    "claude-sonnet-5-5-medium",
    "claude-sonnet-5-5-low",
    "gpt-oss-120b-medium",
]


class AcpSessionBroker:
    """Unified entry point for external ACP agent sessions."""

    def __init__(self, local_driver: LocalAcpDriver | None = None):
        cfg = get_config()
        self.local_driver = local_driver or LocalAcpDriver(
            binary=cfg.antigravity_acp_bin,
            idle_timeout_sec=cfg.acp_idle_timeout_sec,
            max_sessions_per_tenant=cfg.acp_max_sessions_per_tenant,
        )
        self._session_tenants: dict[str, str] = {}
        self._session_tokens: dict[str, tuple[str, float]] = {}

    def get_status(self, tenant_id: str) -> dict[str, Any]:
        """Report ACP availability and read-only local usage summary."""
        del tenant_id
        cfg = get_config()
        local_ok, local_bin = self.local_driver.is_available()
        usage = read_local_usage_summary(cfg.antigravity_data_dir)

        available = bool(cfg.acp_enabled and local_ok)
        transport = "local_stdio" if available else "unavailable"

        return {
            "available": available,
            "acp_enabled": cfg.acp_enabled,
            "transport": transport,
            "binary": local_bin or cfg.antigravity_acp_bin,
            "models": self._list_local_models(local_bin) if local_ok else list(DEFAULT_ANTIGRAVITY_MODELS),
            "usage": usage,
        }

    def _list_local_models(self, binary: str | None) -> list[str]:
        if not binary:
            return list(DEFAULT_ANTIGRAVITY_MODELS)
        try:
            proc = subprocess.run(
                [binary, "models"],
                capture_output=True,
                text=True,
                timeout=4.0,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout:
                return list(DEFAULT_ANTIGRAVITY_MODELS)
            parsed: list[str] = []
            for line in proc.stdout.splitlines():
                token = line.strip().split(" ", 1)[0]
                if token and not token.startswith(("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")):
                    parsed.append(token)
            return parsed or list(DEFAULT_ANTIGRAVITY_MODELS)
        except (OSError, subprocess.SubprocessError):
            return list(DEFAULT_ANTIGRAVITY_MODELS)

    def _build_veraxi_mcp_servers(
        self, tenant_id: str, attach_veraxi_mcp: bool
    ) -> list[dict[str, Any]]:
        servers, _ = self._build_veraxi_mcp_servers_with_meta(
            tenant_id, attach_veraxi_mcp
        )
        return servers

    def _build_veraxi_mcp_servers_with_meta(
        self, tenant_id: str, attach_veraxi_mcp: bool
    ) -> tuple[list[dict[str, Any]], tuple[str, float] | None]:
        if not attach_veraxi_mcp:
            return [], None
        cfg = get_config()
        base = cfg.internal_api_url.rstrip("/").removesuffix("/api")
        token_meta: tuple[str, float] | None = None
        if cfg.auth_enabled:
            from backend.security.scoped_tokens import mint_mcp_scoped_token

            ttl_sec = max(min(cfg.acp_idle_timeout_sec + 300, 3600), 300)
            token, jti, exp = mint_mcp_scoped_token(tenant_id, ttl_sec=ttl_sec)
            headers = {"Authorization": f"Bearer {token}"}
            token_meta = (jti, exp)
        else:
            headers = {"x-tenant-id": tenant_id}
        return (
            [
                {
                    "name": "veraxi",
                    "type": "http",
                    "url": f"{base}/mcp",
                    "headers": headers,
                }
            ],
            token_meta,
        )

    async def stream_prompt(
        self,
        tenant_id: str,
        thread_id: str,
        prompt_text: str,
        cwd: str | None = None,
        attach_veraxi_mcp: bool = True,
        model: str | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Stream a single interactive prompt turn over the active ACP transport."""
        cfg = get_config()
        effective_cwd = cwd or os.getcwd()
        mcp_servers, token_meta = self._build_veraxi_mcp_servers_with_meta(
            tenant_id, attach_veraxi_mcp
        )

        if not cfg.acp_enabled:
            yield build_friendly_acp_error(
                "Local ACP runtime is disabled on this server. "
                "Use the Veraxi Desktop app for direct local Antigravity ACP sessions."
            )
            return

        try:
            async for evt in self.local_driver.stream_prompt(
                tenant_id=tenant_id,
                thread_id=thread_id,
                prompt_text=prompt_text,
                cwd=effective_cwd,
                mcp_servers=mcp_servers,
                model=model,
            ):
                if evt.get("session_id"):
                    sid = str(evt["session_id"])
                    self._session_tenants[sid] = tenant_id
                    if token_meta is not None:
                        self._session_tokens[sid] = token_meta
                yield evt
        except AcpDriverError as exc:
            sentry_sdk.capture_exception(exc)
            logger.exception("ACP broker error during prompt turn")
            yield friendly_acp_exception_error(exc)

    async def resolve_permission(
        self, tenant_id: str, session_id: str, request_id: str, outcome: str
    ) -> bool:
        if self._session_tenants.get(session_id) != tenant_id:
            return False
        return await self.local_driver.resolve_permission(session_id, request_id, outcome)

    async def cancel_session(self, tenant_id: str, session_id: str) -> bool:
        if self._session_tenants.get(session_id) != tenant_id:
            return False
        return await self.local_driver.cancel_session_turn(session_id)

    async def close_session(
        self, session_id: str, tenant_id: str | None = None
    ) -> bool:
        if tenant_id is not None and self._session_tenants.get(session_id) != tenant_id:
            return False
        self._session_tenants.pop(session_id, None)
        token_meta = self._session_tokens.pop(session_id, None)
        if token_meta is not None:
            from backend.security.scoped_tokens import revoke_mcp_scoped_token

            revoke_mcp_scoped_token(token_meta[0], token_meta[1])
        await self.local_driver.close_session(session_id)
        return True


_GLOBAL_BROKER: AcpSessionBroker | None = None


def get_acp_broker() -> AcpSessionBroker:
    """Return the process-wide AcpSessionBroker singleton."""
    global _GLOBAL_BROKER
    if _GLOBAL_BROKER is None:
        _GLOBAL_BROKER = AcpSessionBroker()
    return _GLOBAL_BROKER


def set_acp_broker(broker: AcpSessionBroker | None) -> None:
    """Override the global AcpSessionBroker (test seam)."""
    global _GLOBAL_BROKER
    _GLOBAL_BROKER = broker
