"""Chat thread listing, retrieval, sharing, and lifecycle routes."""

import asyncio
import json
import logging
import uuid
from typing import Any

import sentry_sdk
from backend.routes.chat_history import (
    _extract_messages_from_state,
    _prepare_duplicated_messages,
)
from backend.routes.chat_metadata import _build_thread_list
from backend.routes.chat_schemas import TitleRequest
from backend.storage.errors import POSTGRES_ERRORS, SERVICE_BOUNDARY_ERRORS
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

logger = logging.getLogger(__name__)


def _parse_thread_activity_history(
    decoded: Any, raw_messages: list[Any]
) -> tuple[list[Any], list[dict | None], list[dict | None], list[str | None]]:
    if not isinstance(decoded, list):
        return [], [], [], []
    valid = [item for item in decoded if isinstance(item, (dict, list))]
    activity_history = [
        item.get("activity", []) if isinstance(item, dict) else item for item in valid
    ]
    reasoning_history: list[dict | None] = [
        {
            "reasoning": item.get("reasoning"),
            "reasoning_duration_seconds": item.get("reasoning_duration_seconds"),
        }
        if isinstance(item, dict)
        else None
        for item in valid
    ]
    files_changed_history: list[dict | None] = [
        item.get("files_changed") if isinstance(item, dict) else None for item in valid
    ]
    error_history: list[str | None] = [
        item.get("error") if isinstance(item, dict) else None for item in valid
    ]
    response_times = [
        item.get("response_at") if isinstance(item, dict) else None for item in valid
    ]
    assistant_messages = [
        message
        for message in raw_messages
        if message.__class__.__name__ == "AIMessage"
        and not getattr(message, "tool_calls", None)
    ]
    if assistant_messages and response_times:
        for message, response_at in zip(
            assistant_messages[-len(response_times) :],
            response_times[-len(assistant_messages) :],
        ):
            if response_at is not None:
                message.additional_kwargs.setdefault("metrics", {})["response_at"] = (
                    response_at
                )
    return activity_history, reasoning_history, files_changed_history, error_history


def _register_chat_thread_read_routes(app_router: Any, get_tenant_id: Any, chat_mod: Any) -> Any:
    """Register thread listing and history read endpoints."""

    @app_router.get("/api/chat/threads")
    async def list_threads(
        request: Request,
        workspace_mode: str | None = None,
        repo_key: str | None = None,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        """Returns a list of all thread IDs belonging to the tenant.

        ``workspace_mode`` ('chat' / 'code') and ``repo_key`` query
        params optionally filter by the thread's Code Mode metadata.
        """
        logger.info(f"LIST THREADS CALLED FOR TENANT: {tenant_id}")
        # Guest users store threads locally on-device — nothing to return from the server.
        if tenant_id == "local_guest":
            return {"threads": []}
        try:
            redis_get = getattr(request.app.state.redis, "get", None)
            raw_ver = (
                await redis_get(f"tenant:{tenant_id}:threads_version")
                if callable(redis_get)
                else None
            )
            ver = (
                raw_ver.decode("utf-8")
                if isinstance(raw_ver, (bytes, bytearray))
                else str(raw_ver or "0")
            )
            filter_suffix = f":{workspace_mode or ''}:{repo_key or ''}"
            etag = f'W/"{ver}{filter_suffix}"'
            if request.headers.get("if-none-match") == etag:
                return Response(
                    status_code=304,
                    headers={"ETag": etag, "Cache-Control": "no-cache"},
                )
            (
                threads,
                titles,
                pinned,
                archived,
                projects,
                timestamps,
                code_meta,
            ) = await asyncio.gather(
                request.app.state.redis.smembers(f"tenant:{tenant_id}:threads"),
                request.app.state.redis.hgetall(f"tenant:{tenant_id}:thread_titles"),
                request.app.state.redis.smembers(f"tenant:{tenant_id}:pinned_threads"),
                request.app.state.redis.smembers(f"tenant:{tenant_id}:archived_threads"),
                request.app.state.redis.hgetall(f"tenant:{tenant_id}:thread_projects"),
                request.app.state.redis.hgetall(f"tenant:{tenant_id}:thread_timestamps"),
                request.app.state.redis.hgetall(f"tenant:{tenant_id}:thread_code_meta"),
            )
            thread_list = _build_thread_list(
                threads, titles, pinned, archived, projects, timestamps, code_meta
            )
            if workspace_mode is not None:
                thread_list = [
                    t for t in thread_list if t["workspace_mode"] == workspace_mode
                ]
            if repo_key is not None:
                thread_list = [
                    t for t in thread_list if t["repo_key"] == repo_key
                ]
            return JSONResponse(
                content={"threads": thread_list, "version": ver},
                headers={"ETag": etag, "Cache-Control": "no-cache"},
            )
        except HTTPException:
            raise
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.exception("Error listing threads")
            raise HTTPException(
                status_code=500,
                detail="Internal server error. Please try again later.",
            )

def _register_chat_thread_history_route(app_router: Any, get_tenant_id: Any, chat_mod: Any) -> Any:
    """Register thread history read endpoint."""

    @app_router.get("/api/chat/threads/{thread_id}")
    async def get_thread_history(
        thread_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ) -> Any:
        """Returns the message history for a specific thread."""
        try:
            if tenant_id == "local_guest":
                return {"messages": []}

            is_owner = await request.app.state.redis.sismember(
                f"tenant:{tenant_id}:threads", thread_id
            )
            if not is_owner:
                raise HTTPException(
                    status_code=403, detail="Thread not found or access denied."
                )

            from backend.config import get_config as _get_config

            config_obj = _get_config()

            if not config_obj.postgres_url:
                return {"messages": []}

            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

            async with AsyncPostgresSaver.from_conn_string(
                config_obj.postgres_url
            ) as memory:
                await chat_mod.setup_postgres_checkpointer_once(memory, config_obj.postgres_url)
                state = await memory.aget_tuple(
                    {"configurable": {"thread_id": thread_id}}
                )
            if not state:
                return {"messages": []}
            raw_messages = state.checkpoint.get("channel_values", {}).get(
                "messages", []
            )
            feedback_dict = {}
            try:
                feedbacks_raw = await request.app.state.redis.hgetall(
                    f"tenant:{tenant_id}:message_feedback"
                )
                for k, v in feedbacks_raw.items():
                    feedback_dict[k.decode("utf-8")] = int(v.decode("utf-8"))
            except SERVICE_BOUNDARY_ERRORS as e:
                sentry_sdk.capture_exception(e)
                logger.error(f"Failed to fetch feedback: {e}")
            activity_history: list[Any] = []
            reasoning_history: list[dict | None] = []
            files_changed_history: list[dict | None] = []
            error_history: list[str | None] = []
            try:
                activity_raw = await request.app.state.redis.hget(
                    f"tenant:{tenant_id}:thread_activities", thread_id
                )
                if activity_raw:
                    decoded = json.loads(activity_raw.decode("utf-8"))
                    (
                        activity_history,
                        reasoning_history,
                        files_changed_history,
                        error_history,
                    ) = _parse_thread_activity_history(decoded, raw_messages)
            except SERVICE_BOUNDARY_ERRORS as e:
                sentry_sdk.capture_exception(e)
                logger.error(f"Failed to fetch activity history: {e}")
            return {
                "messages": _extract_messages_from_state(
                    raw_messages,
                    feedback_dict,
                    activity_history,
                    reasoning_history=reasoning_history,
                    files_changed_history=files_changed_history,
                    error_history=error_history,
                )
            }
        except HTTPException:
            raise
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.exception(f"Error fetching thread {thread_id}")
            raise HTTPException(
                status_code=500,
                detail="Internal server error. Please try again later.",
            )

def _register_chat_thread_share_routes(app_router: Any, get_tenant_id: Any, chat_mod: Any) -> Any:
    """Register thread sharing and public shared-thread read endpoints."""

    @app_router.post("/api/chat/threads/{thread_id}/share")
    async def share_thread(
        thread_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ) -> Any:
        if tenant_id == "local_guest":
            raise HTTPException(
                status_code=501, detail="Sharing not supported in stateless mode"
            )

        is_owner = await request.app.state.redis.sismember(
            f"tenant:{tenant_id}:threads", thread_id
        )
        if not is_owner:
            raise HTTPException(status_code=403, detail="Access denied")
        try:
            messages_out = []
            from backend.config import get_config as _get_config

            config_obj = _get_config()
            if config_obj.postgres_url:
                from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

                async with AsyncPostgresSaver.from_conn_string(
                    config_obj.postgres_url
                ) as memory:
                    await chat_mod.setup_postgres_checkpointer_once(memory, config_obj.postgres_url)
                    state = await memory.aget_tuple(
                        {"configurable": {"thread_id": thread_id}}
                    )
                if state:
                    raw_messages = state.checkpoint.get("channel_values", {}).get(
                        "messages", []
                    )
                    messages_out = _extract_messages_from_state(raw_messages)
            share_id = str(uuid.uuid4())
            titles = await request.app.state.redis.hgetall(
                f"tenant:{tenant_id}:thread_titles"
            )
            title = titles.get(thread_id.encode(), b"").decode("utf-8")
            share_data = {"title": title or "Shared Chat", "messages": messages_out}
            await request.app.state.redis.set(
                f"share:{share_id}", json.dumps(share_data)
            )
            await request.app.state.redis.expire(f"share:{share_id}", 30 * 24 * 60 * 60)
            return {"share_id": share_id}
        except HTTPException:
            raise
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.exception("Error sharing thread")
            raise HTTPException(
                status_code=500,
                detail="Internal server error. Please try again later.",
            )

    @app_router.get("/share/{share_id}")
    async def get_shared_thread(share_id: str, request: Request) -> Any:
        data = await request.app.state.redis.get(f"share:{share_id}")
        if not data:
            raise HTTPException(
                status_code=404, detail="Shared link not found or expired"
            )
        return json.loads(data)

    @app_router.get("/shared/threads/{thread_id}")
    async def get_shared_thread_history(thread_id: str, request: Request) -> Any:
        try:
            is_shared = await request.app.state.redis.get(f"shared_thread:{thread_id}")
            if not is_shared:
                raise HTTPException(status_code=404, detail="Shared thread not found.")
            from backend.config import get_config as _get_config
            from langgraph.checkpoint.redis.aio import AsyncRedisSaver

            config_obj = _get_config()
            async with AsyncRedisSaver.from_conn_string(config_obj.redis_url) as memory:
                state = await memory.aget_tuple(
                    {"configurable": {"thread_id": thread_id}}
                )
            if not state:
                return {"messages": []}
            raw_messages = state.checkpoint.get("channel_values", {}).get(
                "messages", []
            )
            return {"messages": _extract_messages_from_state(raw_messages, {})}
        except HTTPException:
            raise
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.exception("Error")
            raise HTTPException(
                status_code=500,
                detail="Internal server error. Please try again later.",
            )


def _register_chat_thread_state_routes(app_router: Any, get_tenant_id: Any, chat_mod: Any) -> Any:
    """Register thread rename, pin, and archive endpoints."""

    @app_router.put("/api/chat/threads/{thread_id}/title")
    async def rename_thread(
        thread_id: str,
        payload: TitleRequest,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        if tenant_id != "local_guest":
            is_owner = await request.app.state.redis.sismember(
                f"tenant:{tenant_id}:threads", thread_id
            )
            if not is_owner:
                raise HTTPException(status_code=404, detail="Thread not found")
        await request.app.state.redis.hset(
            f"tenant:{tenant_id}:thread_titles", thread_id, payload.title
        )
        await chat_mod.notify_sync_event(
            request.app.state.redis,
            tenant_id,
            "thread_renamed",
            {"thread_id": thread_id, "title": payload.title},
        )
        return {"status": "ok"}

    @app_router.post("/api/chat/threads/{thread_id}/pin")
    async def toggle_pin_thread(
        thread_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ) -> Any:
        if tenant_id != "local_guest":
            is_owner = await request.app.state.redis.sismember(
                f"tenant:{tenant_id}:threads", thread_id
            )
            if not is_owner:
                raise HTTPException(status_code=404, detail="Thread not found")
        is_pinned = await request.app.state.redis.sismember(
            f"tenant:{tenant_id}:pinned_threads", thread_id
        )
        if is_pinned:
            await request.app.state.redis.srem(
                f"tenant:{tenant_id}:pinned_threads", thread_id
            )
            await chat_mod.notify_sync_event(
                request.app.state.redis,
                tenant_id,
                "thread_updated",
                {"thread_id": thread_id},
            )
            return {"status": "unpinned"}
        await request.app.state.redis.sadd(
            f"tenant:{tenant_id}:pinned_threads", thread_id
        )
        await chat_mod.notify_sync_event(
            request.app.state.redis,
            tenant_id,
            "thread_updated",
            {"thread_id": thread_id},
        )
        return {"status": "pinned"}

    @app_router.post("/api/chat/threads/{thread_id}/archive")
    async def toggle_archive_thread(
        thread_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ) -> Any:
        if tenant_id != "local_guest":
            is_owner = await request.app.state.redis.sismember(
                f"tenant:{tenant_id}:threads", thread_id
            )
            if not is_owner:
                raise HTTPException(status_code=404, detail="Thread not found")
        is_archived = await request.app.state.redis.sismember(
            f"tenant:{tenant_id}:archived_threads", thread_id
        )
        if is_archived:
            await request.app.state.redis.srem(
                f"tenant:{tenant_id}:archived_threads", thread_id
            )
            await chat_mod.notify_sync_event(
                request.app.state.redis,
                tenant_id,
                "thread_updated",
                {"thread_id": thread_id},
            )
            return {"status": "unarchived"}
        await request.app.state.redis.sadd(
            f"tenant:{tenant_id}:archived_threads", thread_id
        )
        await chat_mod.notify_sync_event(
            request.app.state.redis,
            tenant_id,
            "thread_updated",
            {"thread_id": thread_id},
        )
        return {"status": "archived"}

def _register_chat_thread_lifecycle_routes(app_router: Any, get_tenant_id: Any, chat_mod: Any) -> Any:
    """Register thread delete and duplicate endpoints."""

    @app_router.delete("/api/chat/threads/{thread_id}")
    async def delete_thread(
        thread_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ) -> Any:
        is_owner = await request.app.state.redis.sismember(
            f"tenant:{tenant_id}:threads", thread_id
        )
        if not is_owner:
            raise HTTPException(status_code=404, detail="Thread not found")
        await asyncio.gather(
            request.app.state.redis.srem(f"tenant:{tenant_id}:threads", thread_id),
            request.app.state.redis.hdel(f"tenant:{tenant_id}:thread_titles", thread_id),
            request.app.state.redis.srem(f"tenant:{tenant_id}:pinned_threads", thread_id),
            request.app.state.redis.srem(f"tenant:{tenant_id}:archived_threads", thread_id),
            request.app.state.redis.hdel(f"tenant:{tenant_id}:thread_projects", thread_id),
            request.app.state.redis.hdel(f"tenant:{tenant_id}:thread_timestamps", thread_id),
            request.app.state.redis.hdel(f"tenant:{tenant_id}:thread_activities", thread_id),
            request.app.state.redis.hdel(f"tenant:{tenant_id}:thread_code_meta", thread_id),
        )
        await chat_mod._delete_postgres_checkpoints([thread_id])
        await chat_mod.notify_sync_event(
            request.app.state.redis,
            tenant_id,
            "thread_deleted",
            {"thread_id": thread_id},
        )
        return {"status": "deleted"}

    @app_router.delete("/api/chat/threads")
    async def delete_all_threads(
        request: Request, tenant_id: str = Depends(get_tenant_id)
    ) -> Any:
        threads = await request.app.state.redis.smembers(f"tenant:{tenant_id}:threads")
        tids = [
            t.decode("utf-8") if isinstance(t, bytes) else str(t)
            for t in (threads or [])
        ]
        await asyncio.gather(
            request.app.state.redis.delete(f"tenant:{tenant_id}:threads"),
            request.app.state.redis.delete(f"tenant:{tenant_id}:thread_titles"),
            request.app.state.redis.delete(f"tenant:{tenant_id}:pinned_threads"),
            request.app.state.redis.delete(f"tenant:{tenant_id}:archived_threads"),
            request.app.state.redis.delete(f"tenant:{tenant_id}:thread_projects"),
            request.app.state.redis.delete(f"tenant:{tenant_id}:thread_timestamps"),
            request.app.state.redis.delete(f"tenant:{tenant_id}:thread_activities"),
            request.app.state.redis.delete(f"tenant:{tenant_id}:thread_code_meta"),
        )
        if tids:
            await chat_mod._delete_postgres_checkpoints(tids)
        await chat_mod.notify_sync_event(
            request.app.state.redis,
            tenant_id,
            "thread_deleted",
            {"all": True},
        )
        return {"status": "all_deleted"}

    @app_router.post("/api/chat/threads/{thread_id}/duplicate")
    async def duplicate_thread(
        thread_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ) -> Any:
        new_thread_id = str(uuid.uuid4())

        if tenant_id == "local_guest":
            return {"status": "ok", "new_thread_id": new_thread_id}

        is_owner = await request.app.state.redis.sismember(
            f"tenant:{tenant_id}:threads", thread_id
        )
        if not is_owner:
            raise HTTPException(
                status_code=403, detail="Thread not found or access denied."
            )

        titles = await request.app.state.redis.hgetall(
            f"tenant:{tenant_id}:thread_titles"
        )
        old_title = titles.get(thread_id.encode(), b"").decode("utf-8")
        new_title = f"{old_title} (Copy)" if old_title else "New Chat (Copy)"
        await request.app.state.redis.hset(
            f"tenant:{tenant_id}:thread_titles", new_thread_id, new_title
        )
        await request.app.state.redis.sadd(f"tenant:{tenant_id}:threads", new_thread_id)
        await chat_mod.notify_sync_event(
            request.app.state.redis,
            tenant_id,
            "thread_created",
            {"thread_id": new_thread_id, "title": new_title},
        )

        try:
            from backend.config import get_config as _get_config

            config_obj = _get_config()

            if config_obj.postgres_url:
                from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

                async with AsyncPostgresSaver.from_conn_string(
                    config_obj.postgres_url
                ) as memory:
                    await chat_mod.setup_postgres_checkpointer_once(memory, config_obj.postgres_url)
                    state = await memory.aget_tuple(
                        {"configurable": {"thread_id": thread_id}}
                    )
                    if state:
                        raw_messages = state.checkpoint.get("channel_values", {}).get(
                            "messages", []
                        )
                        if raw_messages:
                            copied_messages = _prepare_duplicated_messages(raw_messages)

                            workflow = chat_mod._get_workflow()
                            app = workflow.compile(checkpointer=memory)
                            await app.aupdate_state(
                                {"configurable": {"thread_id": new_thread_id}},
                                {"messages": copied_messages},
                            )
        except POSTGRES_ERRORS + (RuntimeError, ValueError) as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error duplicating LangGraph state: {e}")
        return {"status": "ok", "new_thread_id": new_thread_id}


def register_chat_thread_routes(
    app_router: Any, get_tenant_id: Any, verify_infrastructure_access: Any, limiter: Any, config: Any
) -> None:
    """Register thread CRUD, listing, sharing, and duplication endpoints."""
    import backend.routes.chat as chat_mod

    _register_chat_thread_read_routes(app_router, get_tenant_id, chat_mod)
    _register_chat_thread_history_route(app_router, get_tenant_id, chat_mod)
    _register_chat_thread_share_routes(app_router, get_tenant_id, chat_mod)
    _register_chat_thread_state_routes(app_router, get_tenant_id, chat_mod)
    _register_chat_thread_lifecycle_routes(app_router, get_tenant_id, chat_mod)
