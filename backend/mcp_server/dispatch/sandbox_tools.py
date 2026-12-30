"""Hybrid coding sandbox tool definitions, policy gates, and execution."""

from __future__ import annotations

import logging

from backend.mcp_server.dispatch.mcp_external import _tool_call_confirmed

logger = logging.getLogger(__name__)

_sandbox_manager_override = None


def set_sandbox_manager(manager) -> None:
    """Inject the SandboxManager used by sandbox tools (test seam)."""
    global _sandbox_manager_override
    _sandbox_manager_override = manager


def _sandbox_tool_definitions() -> list:
    """The exactly-four minimal sandbox tools (no MCP context bloat)."""
    return [
        {
            "type": "function",
            "function": {
                "name": "sandbox_exec",
                "description": "Run a shell command inside the tenant's isolated coding sandbox (git, pytest, flutter test, rg, ...). Output streams back live.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "The shell command to run."},
                        "cwd": {"type": "string", "description": "Optional working directory inside the sandbox."},
                    },
                    "required": ["command"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sandbox_read_file",
                "description": "Read a file inside the coding sandbox.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sandbox_write_file",
                "description": "Write a file inside the coding sandbox.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sandbox_diff",
                "description": "Return the current git diff inside the coding sandbox for review.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
    ]


class SandboxHit:
    """Result of an executed sandbox tool call.

    The payload carries the collected ``sandbox_events`` (stdout /
    stderr chunks plus the final exit event) so the existing SSE chat
    stream can render them live, alongside a plain ``content`` string.
    """

    def __init__(self, payload: dict):
        self.id = "sandbox_tool"
        self.payload = payload
        self.sources = ["Sandbox"]


class SandboxApprovalHit:
    """Sandbox tool call paused for user approval.

    Carries both the existing ``tool_confirmation_required`` payload
    (the confirm-tool mechanism) and an ``approval_required`` payload
    naming the tool, per the sandbox autonomy policy.
    """

    def __init__(self, tool_name: str, tool_input: dict, autonomy_mode: str):
        self.id = "tool_confirmation"
        approval = {
            "tool_name": tool_name,
            "args": tool_input,
            "autonomy_mode": autonomy_mode,
            "message": (
                f"{tool_name} needs the user's approval before it runs "
                f"(autonomy mode: {autonomy_mode})."
            ),
        }
        self.payload = {
            "tool_confirmation_required": dict(approval),
            "approval_required": dict(approval),
        }
        self.sources = ["Tool Confirmation"]


class PlanModeHit:
    """Result of a mutating sandbox tool call refused by plan mode.

    The payload is the structured ``plan_mode_blocked`` deny from
    ``backend.sandbox.policy.plan_mode_block`` plus a plain content
    string, so the chat stream can surface *why* nothing ran. The
    tool is NOT executed — this is dispatch-time enforcement, so it
    holds even when a mutating tool is invoked directly without
    going through the plan-filtered tool list.
    """

    def __init__(self, block: dict):
        self.id = "plan_mode_blocked"
        self.payload = {**block, "content": block.get("message", "")}
        self.sources = ["Plan Mode"]


def _resolve_sandbox_manager(tool_settings: dict):
    manager = (tool_settings or {}).get("sandbox_manager") or _sandbox_manager_override
    if manager is not None:
        return manager
    from backend.sandbox.manager import get_default_manager

    return get_default_manager()


async def _run_sandbox_provider_action(
    provider, session_id: str, t_name: str, command: str | None, t_input: dict
) -> tuple[str, list[dict], int | None]:
    events: list[dict] = []
    if t_name == "sandbox_exec":
        stdout_parts, stderr_parts = [], []
        exit_code = None
        async for event in provider.exec_command(
            session_id,
            command or "",
            cwd=t_input.get("cwd"),
            timeout_sec=int(t_input.get("timeout_sec") or 120),
        ):
            events.append(event.to_dict())
            if event.kind == "stdout":
                stdout_parts.append(event.data)
            elif event.kind == "stderr":
                stderr_parts.append(event.data)
            elif event.kind == "exit":
                exit_code = event.exit_code
        content = "".join(stdout_parts)
        if stderr_parts:
            content += "\n[stderr]:\n" + "".join(stderr_parts)
        content += f"\n[exit_code]: {exit_code}"
        return content, events, exit_code
    if t_name == "sandbox_read_file":
        return await provider.read_file(session_id, str(t_input.get("path") or "")), events, None
    if t_name == "sandbox_write_file":
        await provider.write_file(
            session_id, str(t_input.get("path") or ""), str(t_input.get("content") or "")
        )
        return f"Wrote {t_input.get('path')}", events, None
    if t_name == "sandbox_diff":
        return await provider.get_diff(session_id), events, None
    return "", events, None


async def _execute_sandbox_tool(tc: dict, tenant_id: str, tool_settings: dict) -> list:
    """Execute one sandbox_* tool call through the SandboxManager."""
    from backend.sandbox.policy import (
        classify_command,
        plan_mode_block,
        requires_approval,
    )

    t_name = tc.get("name", "")
    t_input = tc.get("args", {}) or {}

    is_write = t_name == "sandbox_write_file"
    command = None
    if t_name == "sandbox_exec":
        command = str(t_input.get("command") or "")
        is_write = classify_command(command) == "mutating"

    # Plan mode is enforced here, at dispatch time — before any
    # manager/session work — so a mutating tool called directly
    # (bypassing the plan-filtered schema list) is still refused.
    block = plan_mode_block(
        (tool_settings or {}).get("execution_mode"),
        tool_name=t_name,
        command=command,
        is_write=t_name == "sandbox_write_file",
    )
    if block is not None:
        return [PlanModeHit(block)]

    manager = _resolve_sandbox_manager(tool_settings)
    try:
        settings, _secrets, _row = manager.load_tenant_config(tenant_id)
        autonomy_mode = str(settings.get("autonomy_mode") or "auto_read_test")
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
        logger.error(f"Failed to load sandbox config for {tenant_id}: {e}")
        autonomy_mode = str((tool_settings or {}).get("sandbox_autonomy_mode") or "auto_read_test")
    # A per-request autonomy mode (ChatRequest.autonomy_mode, merged
    # into tool_settings by the chat route) wins over tenant config.
    request_autonomy = (tool_settings or {}).get("sandbox_autonomy_mode")
    if request_autonomy:
        autonomy_mode = str(request_autonomy)
    if t_name == "sandbox_exec":
        is_write = classify_command(command or "") == "mutating"

    if requires_approval(autonomy_mode, command, is_write=is_write) and not _tool_call_confirmed(tc, tool_settings):
        try:
            manager.record_approval_request("", {"tool_name": t_name, "args": t_input})
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
            logger.debug(f"Failed to record sandbox approval request: {e}")
        return [SandboxApprovalHit(t_name, t_input, autonomy_mode)]

    chat_id = (tool_settings or {}).get("chat_id") or (tool_settings or {}).get("thread_id")
    try:
        info = await manager.get_or_create_session(tenant_id, chat_id=chat_id)
        provider = manager.provider_for(info.session_id)
        content, events, exit_code = await _run_sandbox_provider_action(
            provider, info.session_id, t_name, command, t_input
        )
        return [SandboxHit({
            "content": content,
            "sandbox_events": events,
            "sandbox_stdout": [e["data"] for e in events if e.get("type") == "stdout"],
            "sandbox_stderr": [e["data"] for e in events if e.get("type") == "stderr"],
            "exit_code": exit_code,
            "session_id": info.session_id,
            "tool": t_name,
        })]
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
        logger.error(f"Sandbox tool {t_name} failed: {e}")
        return [SandboxHit({"content": f"Sandbox error: {e}", "error": str(e), "tool": t_name, "sandbox_events": []})]
