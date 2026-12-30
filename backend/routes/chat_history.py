"""Chat message extraction, reasoning/tool-result syncing, and activity history helpers."""

from __future__ import annotations

import copy
import json
import logging
import time
import uuid
from typing import Any

import sentry_sdk
from langchain_core.messages import AIMessage, HumanMessage

from backend.routes.chat_schemas import ImportedMessage

logger = logging.getLogger(__name__)


def _reasoning_from_kwargs(msg) -> tuple[str | None, float | None]:
    """Read the persisted reasoning trace off a message, if it carries one."""
    kwargs = getattr(msg, "additional_kwargs", {}) or {}
    reasoning = kwargs.get("reasoning_content")
    if not isinstance(reasoning, str) or not reasoning:
        reasoning = None
    duration = kwargs.get("reasoning_duration_seconds")
    if isinstance(duration, bool) or not isinstance(duration, (int, float)):
        duration = None
    return reasoning, float(duration) if duration is not None else None


def _process_single_message(msg, tool_results, feedback_dict):
    msg_type = msg.__class__.__name__
    if msg_type not in ["HumanMessage", "AIMessage"]:
        return None
    if msg_type == "HumanMessage" and msg.content:
        content_str = str(msg.content)
        if content_str.startswith(
            (
                "Here is the context retrieved from the database:",
                "Web Search Fallback Context:",
            )
        ):
            return None
    msg_id = getattr(msg, "id", None)
    if not msg_id:
        msg_id = getattr(msg, "additional_kwargs", {}).get("id") or str(id(msg))
    metrics = getattr(msg, "additional_kwargs", {}).get("metrics")
    tool_events = []
    if hasattr(msg, "tool_calls") and msg.tool_calls:
        for tc in msg.tool_calls:
            tool_events.append(
                {
                    "id": tc.get("id", ""),
                    "name": tc.get("name", "tool"),
                    "args": tc.get("args", {}),
                    "result": tool_results.get(tc.get("id"), ""),
                    "isComplete": True,
                }
            )
    activity = []
    saved_activity = getattr(msg, "additional_kwargs", {}).get("activity")
    if isinstance(saved_activity, list):
        activity = saved_activity
    if tool_events:
        activity = [
            {
                "number": 1,
                "name": "Tool activity",
                "description": "Tools used while preparing this answer.",
                "status": "complete",
                "toolEvents": tool_events,
            }
        ] + activity
    reasoning, reasoning_duration_seconds = _reasoning_from_kwargs(msg)
    processed = {
        "id": str(msg_id),
        "role": "user" if msg_type == "HumanMessage" else "assistant",
        "content": msg.content,
        "feedback": int(feedback_dict.get(str(msg_id), 0)),
        "model_name": getattr(msg, "additional_kwargs", {}).get("model_name"),
        "metrics": metrics if isinstance(metrics, dict) else None,
        "toolEvents": tool_events,
        "activity": activity,
        "reasoning": reasoning,
        "reasoning_duration_seconds": reasoning_duration_seconds,
    }
    files_changed = getattr(msg, "additional_kwargs", {}).get("files_changed")
    if isinstance(files_changed, dict):
        processed["files_changed"] = files_changed
    return processed


def _apply_saved_reasoning(message: dict, saved: dict | None) -> None:
    """Fill reasoning from the saved per-turn record when the message
    itself does not carry a (non-empty) trace."""
    if not isinstance(saved, dict):
        return
    saved_reasoning = saved.get("reasoning")
    if (
        not message.get("reasoning")
        and isinstance(saved_reasoning, str)
        and saved_reasoning
    ):
        message["reasoning"] = saved_reasoning
    if message.get("reasoning_duration_seconds") is None:
        saved_duration = saved.get("reasoning_duration_seconds")
        if isinstance(saved_duration, (int, float)) and not isinstance(
            saved_duration, bool
        ):
            message["reasoning_duration_seconds"] = float(saved_duration)


def _sync_tool_results_from_activity(message: dict) -> None:
    """Backfill structured tool results from persisted activity when missing or raw."""
    activity = message.get("activity")
    tool_events = message.get("toolEvents")
    if not isinstance(activity, list) or not isinstance(tool_events, list):
        return

    by_id: dict[str, Any] = {}
    for step in activity:
        if not isinstance(step, dict):
            continue
        for ev in step.get("toolEvents") or []:
            if not isinstance(ev, dict):
                continue
            ev_id = ev.get("id")
            ev_result = ev.get("result")
            if ev_id and ev_result:
                by_id[ev_id] = ev_result

    if not by_id:
        return

    for te in tool_events:
        if not isinstance(te, dict):
            continue
        cur = te.get("result")
        is_raw_db_text = isinstance(cur, str) and cur.startswith(
            "Here is the context retrieved from the database:"
        )
        if (not cur or is_raw_db_text) and te.get("id") in by_id:
            te["result"] = by_id[te["id"]]


def _apply_saved_history_overlays(
    messages: list,
    activity_history: list[list[dict]] | None,
    reasoning_history: list[dict | None] | None,
    files_changed_history: list[dict | None] | None,
) -> None:
    assistant_messages = _final_assistant_messages(messages)
    if not assistant_messages:
        return
    if activity_history:
        for message, activity in zip(
            assistant_messages[-len(activity_history) :],
            activity_history[-len(assistant_messages) :],
        ):
            message["activity"] = activity
    if reasoning_history:
        for message, saved_reasoning in zip(
            assistant_messages[-len(reasoning_history) :],
            reasoning_history[-len(assistant_messages) :],
        ):
            _apply_saved_reasoning(message, saved_reasoning)
    if files_changed_history:
        for message, saved_files_changed in zip(
            assistant_messages[-len(files_changed_history) :],
            files_changed_history[-len(assistant_messages) :],
        ):
            if (
                "files_changed" not in message
                and isinstance(saved_files_changed, dict)
                and saved_files_changed
            ):
                message["files_changed"] = saved_files_changed


def _apply_saved_error_history(
    merged: list,
    error_history: list[str | None] | None,
    activity_history: list[list[dict]] | None,
) -> None:
    if not error_history:
        return
    merged_assistants = [m for m in merged if m.get("role") == "assistant"]
    for message, err in zip(
        merged_assistants[-len(error_history) :],
        error_history[-len(merged_assistants) :],
    ):
        if err and not str(message.get("content") or "").strip():
            message["content"] = f"Error: {err}"
            message["is_error"] = True
    if len(error_history) > len(merged_assistants) and error_history[-1]:
        merged.append(
            {
                "role": "assistant",
                "content": f"Error: {error_history[-1]}",
                "is_error": True,
                "activity": activity_history[-1] if activity_history else [],
            }
        )


def _extract_messages_from_state(
    raw_messages: list,
    feedback_dict: dict | None = None,
    activity_history: list[list[dict]] | None = None,
    reasoning_history: list[dict | None] | None = None,
    files_changed_history: list[dict | None] | None = None,
    error_history: list[str | None] | None = None,
) -> list:
    if feedback_dict is None:
        feedback_dict = {}
    tool_results = {}
    for msg in raw_messages:
        if (
            getattr(msg, "type", "") == "tool"
            or msg.__class__.__name__ == "ToolMessage"
        ):
            artifact = getattr(msg, "artifact", None)
            tool_results[msg.tool_call_id] = artifact if artifact else msg.content
    messages = [
        p
        for msg in raw_messages
        if (p := _process_single_message(msg, tool_results, feedback_dict))
    ]
    _apply_saved_history_overlays(
        messages, activity_history, reasoning_history, files_changed_history
    )
    merged = _merge_intermediate_tool_messages(messages)
    _apply_saved_error_history(merged, error_history, activity_history)
    for message in merged:
        if message.get("role") != "assistant":
            continue
        if not message.get("toolEvents") and isinstance(message.get("activity"), list):
            message["toolEvents"] = [
                event
                for step in message["activity"]
                if isinstance(step, dict)
                for event in (step.get("toolEvents") or [])
            ]
        _sync_tool_results_from_activity(message)
    return merged


def _is_intermediate_tool_message(message: dict) -> bool:
    return (
        message.get("role") == "assistant"
        and not str(message.get("content") or "").strip()
        and bool(message.get("toolEvents"))
    )


def _merge_intermediate_tool_messages(messages: list[dict]) -> list[dict]:
    """Fold tool-only assistant messages into the turn's final assistant reply."""
    merged: list[dict] = []
    pending_tool_msgs: list[dict] = []

    for message in messages:
        if _is_intermediate_tool_message(message):
            pending_tool_msgs.append(message)
            continue

        if message.get("role") != "assistant":
            if pending_tool_msgs:
                merged.extend(pending_tool_msgs)
                pending_tool_msgs.clear()
            merged.append(message)
            continue

        if pending_tool_msgs:
            inherited_events = [
                event
                for pending in pending_tool_msgs
                for event in (pending.get("toolEvents") or [])
            ]
            message["toolEvents"] = inherited_events + (
                message.get("toolEvents") or []
            )
            if not message.get("activity") and inherited_events:
                message["activity"] = [
                    {
                        "number": 1,
                        "name": "Tool activity",
                        "description": "Tools used while preparing this answer.",
                        "status": "complete",
                        "toolEvents": message["toolEvents"],
                    }
                ]
            pending_tool_msgs.clear()

        merged.append(message)

    if pending_tool_msgs:
        merged.extend(pending_tool_msgs)
    return merged


def _final_assistant_messages(messages: list[dict]) -> list[dict]:
    return [
        message
        for message in messages
        if message["role"] == "assistant" and not message["toolEvents"]
    ]


def _record_activity_event(
    activity: list[dict], event: dict
) -> None:
    event_type = event.get("event")
    if event_type == "on_step_start":
        activity.append(
            {
                "number": int(event.get("step") or len(activity) + 1),
                "name": event.get("name") or "Activity",
                "description": event.get("description") or "",
                "status": "running",
                "toolEvents": [],
            }
        )
        return
    if not activity:
        return
    if event_type == "on_tool_start":
        activity[-1]["toolEvents"].append(
            {
                "id": event.get("run_id") or "",
                "name": event.get("name") or "tool",
                "args": (event.get("data") or {}).get("input") or {},
                "isComplete": False,
            }
        )
        return
    if event_type != "on_tool_end":
        return
    run_id = event.get("run_id")
    for step in activity:
        for tool in step["toolEvents"]:
            if tool["id"] != run_id:
                continue
            data = event.get("data") or {}
            tool.update(
                {
                    "isComplete": True,
                    "result": data.get("artifact") or data.get("output"),
                    "durationMs": event.get("duration_ms"),
                    "summary": event.get("summary"),
                }
            )
            if event.get("status") == "error":
                step["status"] = "error"


def _complete_activity(activity: list[dict]) -> None:
    for step in activity:
        if step["status"] == "running":
            step["status"] = "complete"


def _fail_activity(activity: list[dict]) -> None:
    for step in activity:
        if step["status"] == "running":
            step["status"] = "error"


async def _save_activity_history(
    redis,
    tenant_id: str,
    thread_id: str,
    activity: list[dict],
    reasoning: str | None = None,
    reasoning_duration_seconds: float | None = None,
    files_changed: dict | None = None,
    error_message: str | None = None,
) -> None:
    if tenant_id == "local_guest":
        return
    key = f"tenant:{tenant_id}:thread_activities"
    existing = await redis.hget(key, thread_id)
    history = json.loads(existing.decode("utf-8")) if existing else []
    entry: dict[str, Any] = {
        "activity": activity,
        "response_at": time.time(),
    }
    if reasoning:
        entry["reasoning"] = reasoning
    if reasoning_duration_seconds is not None:
        entry["reasoning_duration_seconds"] = float(reasoning_duration_seconds)
    if files_changed:
        # Code Mode Phase 2: the per-turn files_changed summary lives
        # in the same per-turn record as activity/reasoning, so the
        # thread-history reload path can re-attach it to the turn's
        # assistant message (see _extract_messages_from_state).
        entry["files_changed"] = files_changed
    if error_message:
        entry["error"] = error_message
    history.append(entry)
    await redis.hset(key, thread_id, json.dumps(history))


async def _collect_turn_files_changed(
    tenant_id: str, thread_id: str, tool_settings: dict, turn_id: str
) -> dict | None:
    """Diff summary for a finished Code Mode turn, or None.

    Returns None — emitting nothing — when the turn is not Code Mode,
    when no sandbox session is bound to this thread, or when the
    session has no file edits. Never fabricates a summary: any
    failure resolves to None (and is reported to Sentry).
    """
    if (tool_settings or {}).get("workspace_mode") != "code":
        return None
    try:
        from backend.mcp_server.tool_dispatch import _resolve_sandbox_manager
        from backend.sandbox.git_diff import collect_session_diff

        manager = _resolve_sandbox_manager(tool_settings or {})
        if manager is None:
            return None
        session_id = None
        session_for_chat = getattr(manager, "session_id_for_chat", None)
        if callable(session_for_chat):
            session_id = session_for_chat(tenant_id, thread_id)
        if not session_id:
            for info in manager.list_session_infos(tenant_id):
                if getattr(info, "chat_id", None) == thread_id:
                    session_id = info.session_id
                    break
        if not session_id:
            return None
        provider = manager.provider_for(session_id)
        if provider is None:
            return None
        summary = await collect_session_diff(provider, session_id, turn_id=turn_id)
        if not summary.get("files"):
            return None
        return summary
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
        sentry_sdk.capture_exception(e)
        logger.warning(f"Failed to collect files_changed for thread {thread_id}: {e}")
        return None


def _count_final_ai_messages(raw_messages: list[Any]) -> int:
    return sum(
        1
        for m in raw_messages
        if (getattr(m, "type", "") == "ai" or m.__class__.__name__ == "AIMessage")
        and not getattr(m, "tool_calls", None)
    )


async def _load_thread_activity_entries(
    redis_client: Any, tenant_id: str, thread_id: str
) -> list[Any]:
    if not redis_client:
        return []
    raw = await redis_client.hget(f"tenant:{tenant_id}:thread_activities", thread_id)
    if not raw:
        return []
    decoded = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    loaded = json.loads(decoded)
    return loaded if isinstance(loaded, list) else []


async def _store_thread_activity_entries(
    redis_client: Any, tenant_id: str, thread_id: str, entries: list[Any]
) -> None:
    if not redis_client:
        return
    if hasattr(redis_client, "sismember") and not await redis_client.sismember(
        f"tenant:{tenant_id}:threads", thread_id
    ):
        return
    await redis_client.hset(
        f"tenant:{tenant_id}:thread_activities",
        thread_id,
        json.dumps(entries),
    )


def _attach_activity_backup(
    new_messages: list[Any], activity_entries: list[Any]
) -> None:
    from backend.mcp_server.compaction import find_latest_compaction

    found = find_latest_compaction(new_messages)
    if found is None:
        return
    index, _ = found
    kwargs = dict(getattr(new_messages[index], "additional_kwargs", None) or {})
    kwargs["activity_backup"] = activity_entries
    new_messages[index].additional_kwargs = kwargs


async def _trim_activities_after_compact(
    redis_client: Any,
    tenant_id: str,
    thread_id: str,
    entries: list[Any],
    new_messages: list[Any],
) -> None:
    try:
        kept_ai = _count_final_ai_messages(new_messages)
        trimmed = entries[-kept_ai:] if kept_ai > 0 else []
        await _store_thread_activity_entries(
            redis_client, tenant_id, thread_id, trimmed
        )
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
        sentry_sdk.capture_exception(e)
        logger.warning(f"Failed to reconcile thread_activities on compact: {e}")


async def _reconcile_activities_on_restore(
    redis_client: Any,
    tenant_id: str,
    thread_id: str,
    summary_message: Any,
    record: dict[str, Any],
    restored_messages: list[Any],
) -> None:
    try:
        kwargs = getattr(summary_message, "additional_kwargs", None) or {}
        backup = kwargs.get("activity_backup")
        if not isinstance(backup, list):
            backup = record.get("activity_backup")
        if isinstance(backup, list):
            await _store_thread_activity_entries(
                redis_client, tenant_id, thread_id, backup
            )
            return
        entries = await _load_thread_activity_entries(
            redis_client, tenant_id, thread_id
        )
        restored_ai = _count_final_ai_messages(restored_messages)
        trimmed = entries[:restored_ai] if restored_ai > 0 else []
        await _store_thread_activity_entries(
            redis_client, tenant_id, thread_id, trimmed
        )
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
        sentry_sdk.capture_exception(e)
        logger.warning(f"Failed to reconcile thread_activities on restore: {e}")



def _prepare_duplicated_messages(raw_messages: list[Any]) -> list[Any]:
    copied_messages = copy.deepcopy(raw_messages)
    for msg in copied_messages:
        msg.id = str(uuid.uuid4())
        kwargs = getattr(msg, "additional_kwargs", None)
        if not isinstance(kwargs, dict):
            continue
        if "id" in kwargs:
            kwargs["id"] = msg.id
        kwargs.pop("activity_backup", None)
        metrics = kwargs.get("metrics")
        if isinstance(metrics, dict) and isinstance(metrics.get("compaction"), dict):
            metrics["compaction"]["restorable"] = False
    return copied_messages



def _to_imported_langchain_messages(messages: list[ImportedMessage]):
    imported = []
    for message in messages:
        message_kwargs: dict[str, Any] = {"id": message.id}
        if message.model_name:
            message_kwargs["model_name"] = message.model_name
        if message.metrics:
            message_kwargs["metrics"] = message.metrics
        if message.activity:
            message_kwargs["activity"] = message.activity
        if message.reasoning:
            message_kwargs["reasoning_content"] = message.reasoning
        if message.reasoning_duration_seconds is not None:
            message_kwargs["reasoning_duration_seconds"] = (
                message.reasoning_duration_seconds
            )
        message_type = HumanMessage if message.role == "user" else AIMessage
        imported.append(
            message_type(
                content=message.content,
                id=message.id,
                additional_kwargs=message_kwargs,
            )
        )
    return imported


def _record_reasoning_event(
    event: dict,
    reasoning_parts: list[str],
    reasoning_duration_seconds: float | None,
) -> float | None:
    """Accumulate the streamed reasoning trace for one turn.

    Returns the updated duration (the end event may arrive after earlier
    chunks, and a failed stream keeps whatever was captured so far).
    """
    event_type = event.get("event")
    data = event.get("data") or {}
    if event_type == "on_reasoning_stream":
        text = data.get("text")
        if isinstance(text, str) and text:
            reasoning_parts.append(text)
    elif event_type == "on_reasoning_end":
        seconds = data.get("seconds")
        if isinstance(seconds, (int, float)) and not isinstance(seconds, bool):
            return float(seconds)
    return reasoning_duration_seconds

