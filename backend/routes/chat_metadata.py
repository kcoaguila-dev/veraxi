"""Thread Code Mode metadata, effective tool settings, and thread-list builders."""

from __future__ import annotations

import json
import logging
from typing import Any

from backend.routes.chat_schemas import ChatRequest
from backend.storage.errors import SERVICE_BOUNDARY_ERRORS

logger = logging.getLogger(__name__)


def _default_code_meta() -> dict[str, Any]:
    """Code Mode metadata for a plain chat thread."""
    return {
        "workspace_mode": "chat",
        "repo_key": None,
        "branch": None,
        "selected_sources": {},
    }


def _parse_code_meta(raw: Any) -> dict[str, Any]:
    """Parse one ``thread_code_meta`` hash value (JSON) fail-soft.

    Anything missing or malformed degrades to the chat defaults —
    a thread predating Code Mode is a chat thread, never an error.
    """
    meta = _default_code_meta()
    if raw is None:
        return meta
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except SERVICE_BOUNDARY_ERRORS:
        return meta
    if not isinstance(parsed, dict):
        return meta
    if parsed.get("workspace_mode") in ("chat", "code"):
        meta["workspace_mode"] = parsed["workspace_mode"]
    if isinstance(parsed.get("repo_key"), str) and parsed["repo_key"]:
        meta["repo_key"] = parsed["repo_key"]
    if isinstance(parsed.get("branch"), str) and parsed["branch"]:
        meta["branch"] = parsed["branch"]
    if isinstance(parsed.get("selected_sources"), dict):
        meta["selected_sources"] = parsed["selected_sources"]
    return meta


def _field_explicitly_set(chat_request: Any, name: str) -> bool:
    """Whether the client actually supplied ``name`` on this request.

    ``ChatRequest.workspace_mode`` / ``execution_mode`` carry non-None
    defaults (``"chat"`` / ``"act"``) for backward compatibility, so
    the value alone cannot distinguish "client sent the default" from
    "client sent nothing" — ``model_fields_set`` can. Lightweight
    request doubles without it fall back to attribute presence.
    """
    fields_set = getattr(chat_request, "model_fields_set", None)
    if isinstance(fields_set, (set, frozenset)):
        return name in fields_set
    return getattr(chat_request, name, None) is not None


def _code_meta_from_request(chat_request: ChatRequest) -> dict[str, Any]:
    """Code Mode metadata carried by one chat request.

    ``source_scope`` doubles as the thread's ``selected_sources``:
    it is the client-visible selection of repos/sources the thread
    is scoped to.
    """
    return {
        "workspace_mode": getattr(chat_request, "workspace_mode", None) or "chat",
        "repo_key": getattr(chat_request, "repo_key", None),
        "branch": getattr(chat_request, "branch", None),
        "selected_sources": getattr(chat_request, "source_scope", None) or {},
    }


def _merged_code_meta(existing_raw: Any, chat_request: ChatRequest) -> dict[str, Any]:
    """Merge a request's Code Mode fields over previously stored meta.

    Follow-up turns commonly send only ``thread_id``; fields the
    client did not explicitly supply keep their stored values instead
    of being clobbered back to chat/null/empty (which made Code Mode
    threads vanish from the Code rail).
    """
    merged = _parse_code_meta(existing_raw)
    if _field_explicitly_set(chat_request, "workspace_mode"):
        merged["workspace_mode"] = (
            getattr(chat_request, "workspace_mode", None) or "chat"
        )
    if _field_explicitly_set(chat_request, "repo_key"):
        merged["repo_key"] = getattr(chat_request, "repo_key", None)
    if _field_explicitly_set(chat_request, "branch"):
        merged["branch"] = getattr(chat_request, "branch", None)
    if _field_explicitly_set(chat_request, "source_scope"):
        merged["selected_sources"] = (
            getattr(chat_request, "source_scope", None) or {}
        )
    return merged


async def _save_thread_code_meta(redis: Any, tenant_id: str, thread_id: str, meta: dict) -> None:
    """Persist code meta in the ``thread_code_meta`` Redis hash.

    Written from the same code path that writes ``thread_projects`` /
    ``thread_timestamps`` on thread create/update, so the hash always
    reflects the latest request for the thread. The durable mirror is
    the Supabase ``thread_metadata`` table (migration 008).
    """
    await redis.hset(
        f"tenant:{tenant_id}:thread_code_meta", thread_id, json.dumps(meta)
    )


def _effective_tool_settings(chat_request: ChatRequest) -> dict:
    """tool_settings plus the Code Mode fields the orchestrator reads.

    The orchestrator / tool dispatch receive everything through
    ``tool_settings`` (AgentState), so the Phase 1 fields are merged
    in here — explicitly-set request fields win over anything the
    client put in the raw tool_settings dict.
    """
    ts = dict(chat_request.tool_settings or {})
    # getattr throughout: lightweight request doubles (SimpleNamespace
    # in tests) may not carry the Code Mode fields at all.
    # workspace_mode / execution_mode only override tool_settings when
    # the client explicitly supplied them: their model defaults
    # ("chat" / "act") must not silently downgrade a plan/code mode
    # the client set through tool_settings alone.
    if _field_explicitly_set(chat_request, "workspace_mode"):
        ts["workspace_mode"] = getattr(chat_request, "workspace_mode", None) or "chat"
    elif "workspace_mode" not in ts:
        ts["workspace_mode"] = "chat"
    if _field_explicitly_set(chat_request, "execution_mode"):
        ts["execution_mode"] = getattr(chat_request, "execution_mode", None) or "act"
    elif "execution_mode" not in ts:
        ts["execution_mode"] = "act"
    if getattr(chat_request, "repo_key", None) is not None:
        ts["repo_key"] = chat_request.repo_key
    if getattr(chat_request, "branch", None) is not None:
        ts["branch"] = chat_request.branch
    if getattr(chat_request, "thinking_level", None) is not None:
        ts["thinking_level"] = chat_request.thinking_level
    if getattr(chat_request, "autonomy_mode", None) is not None:
        ts["sandbox_autonomy_mode"] = chat_request.autonomy_mode
    if getattr(chat_request, "source_scope", None) is not None:
        ts["source_scope"] = chat_request.source_scope
    if getattr(chat_request, "custom_system_prompt", None):
        ts["custom_system_prompt"] = chat_request.custom_system_prompt
    return ts


def _build_thread_list(
    threads: Any, titles: Any, pinned: Any, archived: Any, projects: Any, timestamps: Any, code_meta: Any=None
) -> Any:
    thread_list = []
    for t in threads:
        tid = t.decode("utf-8")
        title = titles.get(t, b"").decode("utf-8") or "New Chat"
        try:
            ts = float(timestamps.get(t, b"0").decode("utf-8"))
        except ValueError:
            ts = 0.0
        meta = _parse_code_meta((code_meta or {}).get(t))
        thread_list.append(
            {
                "thread_id": tid,
                "title": title,
                "is_pinned": t in pinned,
                "is_archived": t in archived,
                "project_id": projects.get(t, b"").decode("utf-8") or None,
                "workspace_mode": meta["workspace_mode"],
                "repo_key": meta["repo_key"],
                "branch": meta["branch"],
                "selected_sources": meta["selected_sources"],
                "updated_at": ts if ts > 0 else None,
            }
        )
    thread_list.sort(key=lambda x: x["updated_at"] or 0.0, reverse=True)
    return thread_list


