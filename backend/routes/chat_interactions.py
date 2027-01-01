"""Chat message feedback, editing, compaction, and regeneration routes."""

import logging
from typing import Any

import sentry_sdk
from backend.routes.chat_compaction import (
    _apply_compaction_tx,
    _clear_tool_results_tx,
    _restore_compaction_tx,
)
from backend.routes.chat_schemas import (
    ClearToolResultsRequest,
    CompactApplyRequest,
    CompactPreviewRequest,
    EditRequest,
    FeedbackRequest,
)
from fastapi import Depends, HTTPException, Request

logger = logging.getLogger(__name__)


def _register_chat_message_interaction_routes(app_router: Any, get_tenant_id: Any, chat_mod: Any) -> Any:
    """Register message feedback and edit endpoints."""

    @app_router.post("/api/chat/messages/{message_id}/feedback")
    async def submit_feedback(
        message_id: str,
        payload: FeedbackRequest,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        try:
            if payload.value == 0:
                await request.app.state.redis.hdel(
                    f"tenant:{tenant_id}:message_feedback", message_id
                )
            else:
                await request.app.state.redis.hset(
                    f"tenant:{tenant_id}:message_feedback", message_id, payload.value
                )
            return {"status": "ok"}
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.exception("Error")
            raise HTTPException(
                status_code=500,
                detail="Internal server error. Please try again later.",
            )

    @app_router.put("/api/chat/messages/{message_id}")
    async def edit_message(
        message_id: str,
        payload: EditRequest,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        try:
            is_owner = await request.app.state.redis.sismember(
                f"tenant:{tenant_id}:threads", payload.thread_id
            )
            if not is_owner:
                raise HTTPException(status_code=404, detail="Thread not found")

            from backend.config import get_config as _get_config
            from langgraph.checkpoint.redis.aio import AsyncRedisSaver

            config_obj = _get_config()
            saver_ctx: Any
            if config_obj.postgres_url:
                from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

                saver_ctx = AsyncPostgresSaver.from_conn_string(config_obj.postgres_url)
            else:
                from langgraph.checkpoint.redis.aio import AsyncRedisSaver

                saver_ctx = AsyncRedisSaver.from_conn_string(config_obj.redis_url)

            async with saver_ctx as memory:
                if config_obj.postgres_url:
                    await chat_mod.setup_postgres_checkpointer_once(
                        memory, config_obj.postgres_url
                    )
                state = await memory.aget_tuple(
                    {"configurable": {"thread_id": payload.thread_id}}
                )
                if not state:
                    raise HTTPException(status_code=404, detail="Thread not found")
                raw_messages = state.checkpoint.get("channel_values", {}).get(
                    "messages", []
                )
                target_msg = None
                for msg in raw_messages:
                    msg_id = (
                        getattr(msg, "id", None)
                        or getattr(msg, "additional_kwargs", {}).get("id")
                        or str(id(msg))
                    )
                    if str(msg_id) == message_id:
                        msg.content = payload.content
                        target_msg = msg
                        break
                if target_msg:

                    workflow = chat_mod._get_workflow()
                    app = workflow.compile(checkpointer=memory)
                    await app.aupdate_state(
                        {"configurable": {"thread_id": payload.thread_id}},
                        {"messages": [target_msg]},
                    )
            await chat_mod._notify_thread_message_mutation(
                request.app.state.redis,
                tenant_id,
                payload.thread_id,
                event_type="message_updated",
            )
            return {"status": "ok"}
        except HTTPException:
            raise
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.exception("Error")
            raise HTTPException(
                status_code=500,
                detail="Internal server error. Please try again later.",
            )

async def _compaction_saver(request: Request, tenant_id: str, thread_id: str) -> Any:
    """Ownership check + checkpointer saver for the compaction
    endpoints (same pattern as edit_message). Server threads only:
    local-guest threads live on-device and have no server state."""
    if tenant_id == "local_guest":
        raise HTTPException(
            status_code=400,
            detail="Compaction is available for synced conversations only.",
        )
    is_owner = await request.app.state.redis.sismember(
        f"tenant:{tenant_id}:threads", thread_id
    )
    if not is_owner:
        raise HTTPException(status_code=404, detail="Thread not found")
    from backend.config import get_config as _get_config

    config_obj = _get_config()
    saver_ctx: Any
    if config_obj.postgres_url:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        saver_ctx = AsyncPostgresSaver.from_conn_string(config_obj.postgres_url)
    else:
        from langgraph.checkpoint.redis.aio import AsyncRedisSaver

        saver_ctx = AsyncRedisSaver.from_conn_string(config_obj.redis_url)
    return config_obj, saver_ctx


async def _replace_thread_messages(memory: Any, thread_id: str, new_messages: list) -> None:
    """Replace a thread's full message list in the checkpointer."""
    import backend.routes.chat as chat_mod
    from langchain_core.messages import RemoveMessage
    from langgraph.graph.message import REMOVE_ALL_MESSAGES

    workflow = chat_mod._get_workflow()
    app = workflow.compile(checkpointer=memory)
    await app.aupdate_state(
        {"configurable": {"thread_id": thread_id}},
        {"messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES), *new_messages]},
    )


def _register_chat_compaction_preview_routes(app_router: Any, get_tenant_id: Any, chat_mod: Any) -> Any:
    """Register compaction preview and apply endpoints."""

    @app_router.post("/api/chat/threads/{thread_id}/compact/preview")
    async def compact_preview(
        thread_id: str,
        payload: CompactPreviewRequest,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Generate a compaction summary WITHOUT applying anything."""
        from backend.mcp_server.compaction import (
            CompactionError,
            apply_compaction,
            check_minimum_progress,
            count_messages_tokens,
            generate_summary,
            split_for_compaction,
        )

        try:
            config_obj, saver_ctx = await _compaction_saver(
                request, tenant_id, thread_id
            )
            async with saver_ctx as memory:
                if config_obj.postgres_url:
                    await chat_mod.setup_postgres_checkpointer_once(
                        memory, config_obj.postgres_url
                    )
                state = await memory.aget_tuple(
                    {"configurable": {"thread_id": thread_id}}
                )
                if not state:
                    raise HTTPException(status_code=404, detail="Thread not found")
                raw_messages = state.checkpoint.get("channel_values", {}).get(
                    "messages", []
                )
                _, prefix, _ = split_for_compaction(
                    raw_messages, payload.keep_recent_turns
                )
                if not prefix:
                    raise HTTPException(
                        status_code=400,
                        detail="Nothing old enough to compact yet.",
                    )
                if not payload.model or not payload.api_key:
                    raise HTTPException(
                        status_code=403,
                        detail="You must provide your own LLM API key. "
                        "Add your key in Settings → API Keys.",
                    )
                tokens_before = count_messages_tokens(raw_messages, payload.model)
                try:
                    summary = await generate_summary(
                        prefix,
                        payload.model,
                        payload.api_key,
                        payload.base_url,
                        focus=payload.focus,
                    )
                    new_messages = apply_compaction(
                        raw_messages,
                        summary,
                        payload.keep_recent_turns,
                        tokens_before,
                    )
                    tokens_after = count_messages_tokens(new_messages, payload.model)
                    check_minimum_progress(tokens_before, tokens_after)
                except CompactionError as e:
                    raise HTTPException(status_code=400, detail=str(e))
                return {
                    "summary": summary,
                    "messages_compacted": len(prefix),
                    "tokens_before": tokens_before,
                    "tokens_after_estimate": tokens_after,
                }
        except HTTPException:
            raise
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.exception("Error generating compaction preview")
            raise HTTPException(
                status_code=502,
                detail="The model could not generate a summary. "
                "Nothing was changed.",
            )

    @app_router.post("/api/chat/threads/{thread_id}/compact/apply")
    async def compact_apply(
        thread_id: str,
        payload: CompactApplyRequest,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Apply a user-accepted (possibly edited) compaction summary."""
        try:
            config_obj, saver_ctx = await _compaction_saver(
                request, tenant_id, thread_id
            )
            chat_mod._ensure_thread_not_generating(thread_id)
            async with chat_mod._get_thread_mutation_lock(thread_id):
                chat_mod._ensure_thread_not_generating(thread_id)
                async with saver_ctx as memory:
                    if config_obj.postgres_url:
                        await chat_mod.setup_postgres_checkpointer_once(
                            memory, config_obj.postgres_url
                        )
                    result = await _apply_compaction_tx(
                        memory,
                        _replace_thread_messages,
                        request.app.state.redis,
                        tenant_id,
                        thread_id,
                        payload,
                    )
                    await chat_mod._notify_thread_message_mutation(
                        request.app.state.redis,
                        tenant_id,
                        thread_id,
                        event_type="message_updated",
                    )
                    return result
        except HTTPException:
            raise
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.exception("Error applying compaction")
            raise HTTPException(
                status_code=500,
                detail="Internal server error. Please try again later.",
            )

def _register_chat_compaction_recovery_routes(app_router: Any, get_tenant_id: Any, chat_mod: Any) -> Any:
    """Register compaction restore, clear-tool-results, and regenerate endpoints."""

    @app_router.post("/api/chat/threads/{thread_id}/compact/restore")
    async def compact_restore(
        thread_id: str,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Undo the latest compaction: roll the thread back to the
        checkpoint just before it was applied. Messages sent after
        the compaction are removed — the app warns about exactly
        that before calling this. Prior checkpoints are retained by
        the checkpointer, so the pre-compaction state is recovered
        verbatim, never reconstructed."""
        try:
            config_obj, saver_ctx = await _compaction_saver(
                request, tenant_id, thread_id
            )
            chat_mod._ensure_thread_not_generating(thread_id)
            async with chat_mod._get_thread_mutation_lock(thread_id):
                chat_mod._ensure_thread_not_generating(thread_id)
                async with saver_ctx as memory:
                    if config_obj.postgres_url:
                        await chat_mod.setup_postgres_checkpointer_once(
                            memory, config_obj.postgres_url
                        )
                    result = await _restore_compaction_tx(
                        memory,
                        _replace_thread_messages,
                        request.app.state.redis,
                        tenant_id,
                        thread_id,
                    )
                    await chat_mod._notify_thread_message_mutation(
                        request.app.state.redis,
                        tenant_id,
                        thread_id,
                        event_type="message_updated",
                    )
                    return result
        except HTTPException:
            raise
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.exception("Error restoring compaction")
            raise HTTPException(
                status_code=500,
                detail="Internal server error. Please try again later.",
            )

    @app_router.post("/api/chat/threads/{thread_id}/clear-tool-results")
    async def clear_tool_results(
        thread_id: str,
        payload: ClearToolResultsRequest,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Stage 0: replace old tool-result bodies with placeholders.

        Deterministic, no LLM call — the cheap context-recovery step
        that runs before summarization is even considered."""
        try:
            config_obj, saver_ctx = await _compaction_saver(
                request, tenant_id, thread_id
            )
            chat_mod._ensure_thread_not_generating(thread_id)
            async with chat_mod._get_thread_mutation_lock(thread_id):
                chat_mod._ensure_thread_not_generating(thread_id)
                async with saver_ctx as memory:
                    if config_obj.postgres_url:
                        await chat_mod.setup_postgres_checkpointer_once(
                            memory, config_obj.postgres_url
                        )
                    result = await _clear_tool_results_tx(
                        memory,
                        _replace_thread_messages,
                        thread_id,
                        payload,
                    )
                    await chat_mod._notify_thread_message_mutation(
                        request.app.state.redis,
                        tenant_id,
                        thread_id,
                        event_type="message_updated",
                    )
                    return result
        except HTTPException:
            raise
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.exception("Error clearing tool results")
            raise HTTPException(
                status_code=500,
                detail="Internal server error. Please try again later.",
            )

    @app_router.post("/api/chat/threads/{thread_id}/regenerate")
    async def regenerate_response(
        thread_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ) -> Any:
        return {"status": "ok", "message": "Regenerate triggered (mock)"}


def register_chat_interaction_routes(
    app_router: Any, get_tenant_id: Any, verify_infrastructure_access: Any, limiter: Any, config: Any
) -> None:
    """Register feedback, message edit, compaction, and regenerate endpoints."""
    import backend.routes.chat as chat_mod

    _register_chat_message_interaction_routes(app_router, get_tenant_id, chat_mod)
    _register_chat_compaction_preview_routes(app_router, get_tenant_id, chat_mod)
    _register_chat_compaction_recovery_routes(app_router, get_tenant_id, chat_mod)

