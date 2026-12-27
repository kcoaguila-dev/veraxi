"""Thread compaction and tool-result clearing transactions."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.routes.chat_history import (
    _attach_activity_backup,
    _load_thread_activity_entries,
    _reconcile_activities_on_restore,
    _trim_activities_after_compact,
)
from backend.routes.chat_schemas import ClearToolResultsRequest, CompactApplyRequest


async def _apply_compaction_tx(
    memory: Any,
    replace_messages: Any,
    redis_client: Any,
    tenant_id: str,
    thread_id: str,
    payload: CompactApplyRequest,
) -> dict[str, Any]:
    from backend.mcp_server.compaction import (
        CompactionError,
        apply_compaction,
        check_minimum_progress,
        count_messages_tokens,
        split_for_compaction,
    )

    state = await memory.aget_tuple({"configurable": {"thread_id": thread_id}})
    if not state:
        raise HTTPException(status_code=404, detail="Thread not found")
    raw_messages = state.checkpoint.get("channel_values", {}).get("messages", [])
    tokens_before = count_messages_tokens(raw_messages, None)
    _, prefix, _ = split_for_compaction(raw_messages, payload.keep_recent_turns)
    try:
        new_messages = apply_compaction(
            raw_messages,
            payload.summary,
            payload.keep_recent_turns,
            tokens_before,
        )
        tokens_after = count_messages_tokens(new_messages, None)
        check_minimum_progress(tokens_before, tokens_after)
    except CompactionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    activity_entries = await _load_thread_activity_entries(
        redis_client, tenant_id, thread_id
    )
    _attach_activity_backup(new_messages, activity_entries)
    await replace_messages(memory, thread_id, new_messages)
    await _trim_activities_after_compact(
        redis_client, tenant_id, thread_id, activity_entries, new_messages
    )
    return {
        "status": "ok",
        "messages_compacted": len(prefix),
        "tokens_after_estimate": tokens_after,
    }


async def _restore_compaction_tx(
    memory: Any,
    replace_messages: Any,
    redis_client: Any,
    tenant_id: str,
    thread_id: str,
) -> dict[str, Any]:
    from backend.mcp_server.compaction import (
        find_latest_compaction,
        pick_pre_compaction_messages,
    )

    config = {"configurable": {"thread_id": thread_id}}
    state = await memory.aget_tuple(config)
    if not state:
        raise HTTPException(status_code=404, detail="Thread not found")
    raw_messages = state.checkpoint.get("channel_values", {}).get("messages", [])
    found = find_latest_compaction(raw_messages)
    if found is None:
        raise HTTPException(
            status_code=409,
            detail="This conversation has not been compacted.",
        )
    index, record = found
    summary_message = raw_messages[index]
    history_lists: list[Any] = []
    async for tuple_ in memory.alist(config):
        history_lists.append(
            tuple_.checkpoint.get("channel_values", {}).get("messages", [])
        )
    restored = pick_pre_compaction_messages(history_lists, record.get("compacted_at"))
    if restored is None:
        raise HTTPException(
            status_code=409,
            detail="The pre-compaction checkpoint is no longer available.",
        )
    await replace_messages(memory, thread_id, restored)
    await _reconcile_activities_on_restore(
        redis_client, tenant_id, thread_id, summary_message, record, restored
    )
    return {
        "status": "ok",
        "messages_restored": len(restored),
    }


async def _clear_tool_results_tx(
    memory: Any,
    replace_messages: Any,
    thread_id: str,
    payload: ClearToolResultsRequest,
) -> dict[str, Any]:
    from backend.mcp_server.compaction import (
        clear_old_tool_results,
        count_messages_tokens,
    )

    state = await memory.aget_tuple({"configurable": {"thread_id": thread_id}})
    if not state:
        raise HTTPException(status_code=404, detail="Thread not found")
    raw_messages = state.checkpoint.get("channel_values", {}).get("messages", [])
    new_messages, cleared = clear_old_tool_results(
        raw_messages, payload.keep_recent_turns
    )
    if cleared == 0:
        raise HTTPException(
            status_code=400,
            detail="No old tool results to clear.",
        )
    await replace_messages(memory, thread_id, new_messages)
    return {
        "status": "ok",
        "tool_results_cleared": cleared,
        "tokens_after_estimate": count_messages_tokens(new_messages, None),
    }


