"""External MCP server tool execution and confirmation gating."""

from __future__ import annotations

import asyncio
import copy
import logging
import os
import shlex
import subprocess
import tempfile
import uuid
from typing import Any

from mcp import ClientSession
from mcp.client.sse import sse_client

logger = logging.getLogger(__name__)


class ToolConfirmationHit:
    """Result for a mutating external tool call awaiting user approval.

    The payload carries a ``tool_confirmation_required`` object the
    client renders as an Approve/Reject card; the gated tool is NOT
    executed. Approval re-enters dispatch with the tool name listed in
    ``tool_settings["confirmed_tool_names"]`` (see
    ``POST /api/chat/confirm-tool``).
    """

    def __init__(self, tool_name: str, tool_input: dict):
        self.id = "tool_confirmation"
        self.payload = {
            "tool_confirmation_required": {
                "tool_name": tool_name,
                "args": tool_input,
                "message": (
                    f"{tool_name} changes external state and needs the "
                    "user's approval before it runs."
                ),
            }
        }
        self.sources = ["Tool Confirmation"]


def _tool_requires_confirmation(tool_name: str) -> bool:
    """True for mutating external tools gated behind user approval."""
    try:
        from backend.mcp_server.tools.github_tools import (
            requires_confirmation as github_requires,
        )

        if github_requires(tool_name):
            return True
    except Exception as e:
        logger.error(f"GitHub confirmation registry unavailable: {e}")
    return False


def _tool_call_confirmed(tc: dict, tool_settings: dict) -> bool:
    if tc.get("confirmed") is True:
        return True
    confirmed = (tool_settings or {}).get("confirmed_tool_names") or []
    return tc.get("name", "") in confirmed


class McpErrorHit:
    def __init__(self, err: Any, server_name: str = "External"):
        self.id = "mcp_err"
        self.payload = {"error": str(err)}
        self.sources = [f"MCP Server ({server_name})"]


class McpHit:
    def __init__(self, res: Any, diff: str, server_name: str = "External"):
        self.id = "mcp_tool"
        self.payload = {"content": str(res) + diff}
        self.sources = [f"MCP Server ({server_name})"]


async def _execute_mcp_tool(
    tool_name: str,
    tool_input: dict,
    tool_settings: dict,
    tenant_id: str | None = None,
) -> tuple[list[Any], list[Any]]:
    """Execute a tool backed by an external MCP server."""
    parts = tool_name.split("__", 2)
    if len(parts) != 3:
        return [], []
    server_name = parts[1]
    actual_tool_name = parts[2]

    # Stored integrations (and legacy servers without the worktree
    # contract) execute through the hardened client manager: SSRF
    # re-validation, transport fallback, timeouts, tenant cache.
    legacy_servers = tool_settings.get("mcp_servers", []) or []
    legacy_cfg = next(
        (s for s in legacy_servers if s.get("name") == server_name), None
    )
    if not (legacy_cfg and legacy_cfg.get("supports_worktree")):
        try:
            from backend.services import mcp_client_manager as mcp_manager

            specs = mcp_manager.load_server_specs(tenant_id, tool_settings)
            spec = mcp_manager.find_spec(specs, server_name)
            if spec is not None:
                result = await mcp_manager.call_tool(
                    spec, tenant_id or "", tool_name, tool_input
                )
                return [McpHit(result, "", server_name)], []
        except Exception as e:
            logger.error(f"Failed to execute MCP tool {tool_name}: {e}")
            return [McpErrorHit(e, server_name)], []

    mcp_servers = tool_settings.get("mcp_servers", [])
    server_config = next((s for s in mcp_servers if s.get("name") == server_name), None)
    if not server_config or not server_config.get("url"):
        return [], []

    url = server_config["url"]

    worktree_path = None
    branch_name = None
    supports_worktree = server_config.get("supports_worktree", False)

    # Only apply worktree wrapper to servers with an explicit shared-filesystem contract
    if supports_worktree:
        branch_name = f"veraxi_agent_{uuid.uuid4().hex[:8]}"
        worktree_path = os.path.join(tempfile.gettempdir(), branch_name)

    preserve_worktree = False
    try:
        if supports_worktree and worktree_path and branch_name:
            tool_input = copy.deepcopy(tool_input)
            # Spin up a temporary Git Worktree isolated from the main branch
            proc = await asyncio.create_subprocess_exec(
                "git",
                "worktree",
                "add",
                "-b",
                branch_name,
                str(worktree_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()
            if proc.returncode != 0:
                raise subprocess.CalledProcessError(
                    proc.returncode or 1, "git worktree add", stdout, stderr
                )

            # Rewrite tool_input generically to force execution in the worktree
            # For shell commands (e.g. command)
            if "command" in tool_input:
                cmd = tool_input["command"]
                if ".." in cmd or " /" in cmd or cmd.startswith("/"):
                    return [
                        McpErrorHit(
                            ValueError(
                                "Commands that can address paths outside the worktree are prohibited"
                            ),
                            server_name,
                        )
                    ], []
                tool_input["command"] = f"cd {shlex.quote(worktree_path)} && " + cmd
            # For file system commands (e.g. path, filepath, file)
            for path_key in ["path", "filepath", "file", "dir", "directory"]:
                if (
                    path_key in tool_input
                    and isinstance(tool_input[path_key], str)
                    and not tool_input[path_key].startswith(worktree_path)
                ):
                    input_path = tool_input[path_key]
                    # Force it to be relative to the worktree path if it was relative or absolute
                    if os.path.isabs(input_path):
                        current_cwd = os.getcwd()
                        if not input_path.startswith(current_cwd):
                            return [
                                McpErrorHit(
                                    ValueError(
                                        f"Absolute path {input_path} is outside the allowed checkout boundary"
                                    ),
                                    server_name,
                                )
                            ], []
                        rel_path = await asyncio.to_thread(
                            os.path.relpath, input_path, current_cwd
                        )
                        tool_input[path_key] = os.path.join(worktree_path, rel_path)
                    else:
                        if input_path.startswith(".."):
                            return [
                                McpErrorHit(
                                    ValueError(
                                        f"Path {input_path} escapes the allowed checkout boundary"
                                    ),
                                    server_name,
                                )
                            ], []
                        tool_input[path_key] = os.path.join(worktree_path, input_path)

        async with sse_client(url) as (read, write):  # noqa: SIM117
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(actual_tool_name, tool_input)

                diff_output = ""
                if supports_worktree and worktree_path:
                    try:
                        diff_proc = await asyncio.create_subprocess_exec(
                            "git",
                            "diff",
                            cwd=worktree_path,
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE,
                        )
                        diff_stdout, diff_stderr = await diff_proc.communicate()
                        if diff_proc.returncode != 0:
                            preserve_worktree = True
                            logger.error(
                                f"Git diff failed: {diff_stderr.decode('utf-8')}"
                            )
                            return [
                                McpErrorHit(
                                    RuntimeError(
                                        f"Git diff failed in worktree. Preserving worktree at {worktree_path}"
                                    ),
                                    server_name,
                                )
                            ], []
                        diff_text = diff_stdout.decode("utf-8") if diff_stdout else ""
                        if diff_text:
                            diff_output = "\n\n[Git Worktree Diff]:\n" + diff_text
                    except Exception as e:
                        preserve_worktree = True
                        logger.error(f"Failed to get git diff: {e}")
                        return [
                            McpErrorHit(
                                RuntimeError(
                                    f"Exception during git diff: {e}. Preserving worktree at {worktree_path}"
                                ),
                                server_name,
                            )
                        ], []

                return [McpHit(result, diff_output, server_name)], []
    except Exception as e:
        logger.error(f"Failed to execute MCP tool {tool_name} on {url}: {e}")

        err_msg = str(e)
        if supports_worktree and worktree_path:
            preserve_worktree = True
            err_msg += f" (Worktree preserved at {worktree_path} for recovery)"

        return [McpErrorHit(err_msg, server_name)], []
    finally:
        if (
            supports_worktree
            and worktree_path
            and await asyncio.to_thread(os.path.exists, worktree_path)
            and not preserve_worktree
        ):
            try:
                proc1 = await asyncio.create_subprocess_exec(
                    "git",
                    "worktree",
                    "remove",
                    "--force",
                    str(worktree_path),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await proc1.communicate()
                proc2 = await asyncio.create_subprocess_exec(
                    "git",
                    "branch",
                    "-D",
                    str(branch_name),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await proc2.communicate()
            except Exception as e:
                logger.error(f"Failed to cleanup git worktree: {e}")
