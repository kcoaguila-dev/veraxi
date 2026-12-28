"""Chat endpoints — conversations, threads, messages, and feedback."""

import asyncio
import json
import logging
import time
import uuid
from typing import Any

import sentry_sdk
from backend.mcp_server.llm_loop import (
    answer_question,
    generate_chat_title,
    setup_postgres_checkpointer_once,
    stream_answer_question,
)
from backend.mcp_server.orchestrator import _get_workflow
from backend.security.moderation import moderate_text
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["chat"])

_active_thread_generations: set[str] = set()
_thread_mutation_locks: dict[str, asyncio.Lock] = {}


def _get_thread_mutation_lock(thread_id: str) -> asyncio.Lock:
    lock = _thread_mutation_locks.get(thread_id)
    if lock is None:
        lock = asyncio.Lock()
        _thread_mutation_locks[thread_id] = lock
    return lock


def _ensure_thread_not_generating(thread_id: str) -> None:
    if thread_id in _active_thread_generations:
        raise HTTPException(
            status_code=409,
            detail="Cannot modify conversation history while a response is generating.",
        )


from backend.routes.chat_schemas import (  # noqa: F401
    ChatRequest,
    ChatResponse,
    ClearToolResultsRequest,
    CompactApplyRequest,
    CompactPreviewRequest,
    ConfirmToolRequest,
    EditRequest,
    FeedbackRequest,
    ImportedMessage,
    ImportedThread,
    ImportThreadsRequest,
    TitleRequest,
    _friendly_provider_error,
    _validate_acp_chat_request,
)


async def _generate_and_save_title(
    question,
    tenant_id,
    thread_id,
    redis,
    api_key_override=None,
    base_url_override=None,
    model_override=None,
):
    try:
        title = await generate_chat_title(
            question,
            api_key_override=api_key_override,
            base_url_override=base_url_override,
            model_override=model_override,
        )
        if not title:
            return None
        await redis.hset(f"tenant:{tenant_id}:thread_titles", thread_id, title)
        await notify_sync_event(
            redis, tenant_id, "thread_renamed", {"thread_id": thread_id, "title": title}
        )
        return title
    except Exception as e:
        sentry_sdk.capture_exception(e)
        logger.error(f"Error generating title for thread {thread_id}: {e}")
        return None


from backend.routes.chat_compaction import (
    _apply_compaction_tx,
    _clear_tool_results_tx,
    _restore_compaction_tx,
)
from backend.routes.chat_history import (  # noqa: F401
    _apply_saved_reasoning,
    _attach_activity_backup,
    _collect_turn_files_changed,
    _complete_activity,
    _count_final_ai_messages,
    _extract_messages_from_state,
    _fail_activity,
    _final_assistant_messages,
    _is_intermediate_tool_message,
    _load_thread_activity_entries,
    _merge_intermediate_tool_messages,
    _prepare_duplicated_messages,
    _process_single_message,
    _reasoning_from_kwargs,
    _reconcile_activities_on_restore,
    _record_activity_event,
    _record_reasoning_event,
    _save_activity_history,
    _store_thread_activity_entries,
    _sync_tool_results_from_activity,
    _to_imported_langchain_messages,
    _trim_activities_after_compact,
)
from backend.routes.chat_metadata import (  # noqa: F401
    _build_thread_list,
    _code_meta_from_request,
    _default_code_meta,
    _effective_tool_settings,
    _field_explicitly_set,
    _merged_code_meta,
    _parse_code_meta,
    _save_thread_code_meta,
)


async def _stream_events(
    chat_request, tenant_id, thread_id, api_key_override, title_task, redis
):
    activity: list[dict] = []
    reasoning_parts: list[str] = []
    reasoning_duration_seconds: float | None = None
    turn_id = str(uuid.uuid4())
    async with _get_thread_mutation_lock(thread_id):
        _active_thread_generations.add(thread_id)
    try:
        yield f"data: {json.dumps({'event': 'metadata', 'data': {'thread_id': thread_id}})}\n\n"
        ts = _effective_tool_settings(chat_request)

        if getattr(chat_request, "agent_runtime", "veraxi") == "antigravity_acp":
            from backend.acp.broker import get_acp_broker
            from backend.services.repo_context import resolve_active_repo_key
            from backend.services.repo_files import _resolve_local_root_dir

            acp_cwd: str | None = None
            active_repo = resolve_active_repo_key(ts)
            if active_repo:
                acp_cwd = _resolve_local_root_dir(active_repo)

            event_stream = get_acp_broker().stream_prompt(
                tenant_id=tenant_id,
                thread_id=thread_id,
                prompt_text=chat_request.question,
                cwd=acp_cwd,
                attach_veraxi_mcp=chat_request.attach_veraxi_mcp,
                model=chat_request.model,
            )
        else:
            event_stream = stream_answer_question(
                chat_request.question,
                tenant_id=tenant_id,
                thread_id=thread_id,
                is_temporary=chat_request.is_temporary,
                api_key_override=api_key_override,
                base_url_override=chat_request.base_url,
                model_override=chat_request.model,
                calculate_grounding=chat_request.calculate_grounding,
                tool_settings=ts,
            )

        async for event in event_stream:
            _record_activity_event(activity, event)
            reasoning_duration_seconds = _record_reasoning_event(
                event, reasoning_parts, reasoning_duration_seconds
            )

            def custom_encoder(obj):
                if hasattr(obj, "model_dump"):
                    return obj.model_dump()
                if hasattr(obj, "dict"):
                    return obj.dict()
                return str(obj)

            yield f"data: {json.dumps(event, default=custom_encoder)}\n\n"
        if title_task:
            try:
                title = await asyncio.wait_for(title_task, timeout=10.0)
                if title:
                    yield f"data: {json.dumps({'event': 'metadata', 'data': {'thread_title': title}})}\n\n"
            except Exception as e:
                logger.error(f"Error waiting for title task: {e}")
        _complete_activity(activity)
        files_changed = await _collect_turn_files_changed(
            tenant_id, thread_id, ts, turn_id
        )
        if files_changed:
            yield f"data: {json.dumps({'type': 'files_changed', **files_changed})}\n\n"
        await _save_activity_history(
            redis,
            tenant_id,
            thread_id,
            activity,
            reasoning="".join(reasoning_parts) or None,
            reasoning_duration_seconds=reasoning_duration_seconds,
            files_changed=files_changed,
        )
        yield "data: [DONE]\n\n"
    except Exception as e:
        sentry_sdk.capture_exception(e)
        logger.exception("Error in streaming")
        friendly_err = _friendly_provider_error(e)
        _fail_activity(activity)
        try:
            await _save_activity_history(
                redis,
                tenant_id,
                thread_id,
                activity,
                reasoning="".join(reasoning_parts) or None,
                reasoning_duration_seconds=reasoning_duration_seconds,
                error_message=friendly_err,
            )
        except Exception as save_error:
            sentry_sdk.capture_exception(save_error)
            logger.exception("Error saving activity after stream failure")
        yield f"data: {json.dumps({'error': friendly_err})}\n\n"
        yield "data: [DONE]\n\n"
    finally:
        _active_thread_generations.discard(thread_id)
        if not chat_request.is_temporary:
            await _notify_thread_message_mutation(
                redis, tenant_id, thread_id, event_type="message_added"
            )


async def _notify_thread_message_mutation(
    redis_client,
    tenant_id: str,
    thread_id: str,
    event_type: str = "message_updated",
) -> None:
    """Bump thread timestamp and emit a sync event after a message mutation."""
    if tenant_id == "local_guest" or redis_client is None:
        return
    try:
        await redis_client.hset(
            f"tenant:{tenant_id}:thread_timestamps",
            thread_id,
            str(time.time()),
        )
        await notify_sync_event(
            redis_client,
            tenant_id,
            event_type,
            {"thread_id": thread_id},
        )
    except Exception as sync_err:
        logger.debug(f"Thread message mutation sync notify failed: {sync_err}")


async def notify_sync_event(
    redis_client, tenant_id: str, event_type: str, data: dict | None = None
):
    if tenant_id == "local_guest" or redis_client is None:
        return
    version_str = "0"
    try:
        new_ver = await redis_client.incr(f"tenant:{tenant_id}:threads_version")
        version_str = str(new_ver)
    except Exception as e:
        logger.debug(f"Failed to increment threads_version: {e}")

    payload = {
        "event": event_type,
        "version": version_str,
        "data": data or {},
    }
    try:
        await redis_client.publish(
            f"tenant:{tenant_id}:sync_events", json.dumps(payload)
        )
    except Exception as e:
        logger.error(f"Failed to publish sync event: {e}")


async def _delete_postgres_checkpoints(thread_ids: list[str]) -> None:
    if not thread_ids:
        return
    try:
        from backend.config import get_config as _get_config

        config_obj = _get_config()
        if not config_obj.postgres_url:
            return
        import psycopg

        async with await psycopg.AsyncConnection.connect(
            config_obj.postgres_url
        ) as conn:
            await conn.execute(
                "DELETE FROM checkpoints WHERE thread_id = ANY(%s)", (thread_ids,)
            )
            await conn.execute(
                "DELETE FROM checkpoint_writes WHERE thread_id = ANY(%s)", (thread_ids,)
            )
            await conn.execute(
                "DELETE FROM checkpoint_blobs WHERE thread_id = ANY(%s)", (thread_ids,)
            )
            await conn.commit()
    except Exception as e:
        logger.debug(
            f"Failed to delete Postgres checkpoints for threads {thread_ids}: {e}"
        )


def register_chat_routes(
    app_router, get_tenant_id, verify_infrastructure_access, limiter, config
):
    """Register all chat routes with injected auth dependencies."""

    @app_router.post("/api/chat/confirm-tool")
    async def confirm_tool(
        payload: ConfirmToolRequest,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ):
        """Approve or reject a gated external tool call.

        The chat dispatch gate (tool_dispatch) refuses mutating
        external tools (GitHub writes, non-GET OpenAPI operations) and
        surfaces a ``tool_confirmation_required`` payload instead. This
        endpoint is the human decision point: on approve it re-executes
        exactly that one tool call once, with the confirmation flag
        set; on reject it executes nothing. The result is returned to
        the caller directly — it is not re-injected into the finished
        LangGraph turn (documented limitation).
        """
        from backend.mcp_server.tool_dispatch import (
            _tool_requires_confirmation,
            execute_tools_internal,
        )

        if not payload.approve:
            return {"status": "rejected", "tool_name": payload.tool_name}
        gated = _tool_requires_confirmation(payload.tool_name)
        if not gated and payload.tool_name.startswith("api__"):
            from backend.services.openapi_importer import (
                openapi_requires_confirmation,
            )

            gated = await openapi_requires_confirmation(
                tenant_id, payload.tool_name
            )
        if not gated:
            raise HTTPException(
                status_code=400,
                detail="Tool does not require confirmation or is unknown",
            )
        context_str, _merged = await execute_tools_internal(
            [{"name": payload.tool_name, "args": payload.args, "confirmed": True}],
            tenant_id,
            {"confirmed_tool_names": [payload.tool_name]},
        )
        return {
            "status": "executed",
            "tool_name": payload.tool_name,
            "result": context_str,
        }

    @app_router.get("/api/chat/sync")
    async def chat_sync_stream(
        request: Request, tenant_id: str = Depends(get_tenant_id)
    ):
        if not getattr(config, "chat_live_sync_sse", True):
            return Response(status_code=204)
        if tenant_id == "local_guest":
            return StreamingResponse(iter([]), media_type="text/event-stream")

        async def event_generator():
            pubsub = request.app.state.redis.pubsub()
            await pubsub.subscribe(f"tenant:{tenant_id}:sync_events")
            last_ping = time.monotonic()
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    message = await pubsub.get_message(
                        ignore_subscribe_messages=True, timeout=1.0
                    )
                    if message and message.get("type") == "message":
                        raw = message.get("data")
                        data = (
                            raw.decode("utf-8")
                            if isinstance(raw, (bytes, bytearray))
                            else str(raw)
                        )
                        yield f"data: {data}\n\n"
                        last_ping = time.monotonic()
                    elif time.monotonic() - last_ping >= 25.0:
                        yield ": ping\n\n"
                        last_ping = time.monotonic()
            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.error(f"SSE error: {e}")
            finally:
                try:
                    await pubsub.unsubscribe(f"tenant:{tenant_id}:sync_events")
                except Exception as exc:
                    logger.debug("SSE pubsub unsubscribe failed: %s", exc)
                aclose = getattr(pubsub, "aclose", None)
                if callable(aclose):
                    try:
                        await aclose()
                    except Exception as exc:
                        logger.debug("SSE pubsub aclose failed: %s", exc)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app_router.post("/api/chat/threads/import")
    async def import_threads(
        payload: ImportThreadsRequest,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ):
        """Merge device-local threads into the authenticated tenant.

        Existing tenant threads are never overwritten. A checkpoint already
        present for a thread makes retries idempotent after partial failures.
        """
        if tenant_id == "local_guest":
            raise HTTPException(status_code=401, detail="Authentication required")

        from backend.config import get_config as _get_config
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        config_obj = _get_config()
        if not config_obj.postgres_url:
            raise HTTPException(
                status_code=503, detail="Chat migration is temporarily unavailable"
            )

        imported_count = 0
        skipped_count = 0
        async with AsyncPostgresSaver.from_conn_string(
            config_obj.postgres_url
        ) as memory:
            await setup_postgres_checkpointer_once(memory, config_obj.postgres_url)
            workflow = _get_workflow()
            app = workflow.compile(checkpointer=memory)
            for thread in payload.threads:
                thread_key = f"tenant:{tenant_id}:threads"
                if await request.app.state.redis.sismember(
                    thread_key, thread.thread_id
                ):
                    skipped_count += 1
                    continue

                checkpoint = await memory.aget_tuple(
                    {"configurable": {"thread_id": thread.thread_id}}
                )
                if checkpoint:
                    skipped_count += 1
                    continue

                await app.aupdate_state(
                    {"configurable": {"thread_id": thread.thread_id}},
                    {"messages": _to_imported_langchain_messages(thread.messages)},
                )
                await request.app.state.redis.sadd(thread_key, thread.thread_id)
                await request.app.state.redis.hset(
                    f"tenant:{tenant_id}:thread_titles",
                    thread.thread_id,
                    thread.title[:200] or "Imported Chat",
                )
                await request.app.state.redis.hset(
                    f"tenant:{tenant_id}:thread_timestamps",
                    thread.thread_id,
                    str(thread.timestamp or time.time()),
                )
                for message in thread.messages:
                    if message.feedback:
                        await request.app.state.redis.hset(
                            f"tenant:{tenant_id}:message_feedback",
                            message.id,
                            message.feedback,
                        )
                if thread.is_pinned:
                    await request.app.state.redis.sadd(
                        f"tenant:{tenant_id}:pinned_threads", thread.thread_id
                    )
                if thread.is_archived:
                    await request.app.state.redis.sadd(
                        f"tenant:{tenant_id}:archived_threads", thread.thread_id
                    )
                project_exists = False
                if thread.project_id:
                    project_exists = (
                        await request.app.state.redis.hget(
                            f"tenant:{tenant_id}:projects", thread.project_id
                        )
                        is not None
                    )
                if project_exists:
                    await request.app.state.redis.hset(
                        f"tenant:{tenant_id}:thread_projects",
                        thread.thread_id,
                        thread.project_id,
                    )
                imported_count += 1

        if imported_count > 0:
            await notify_sync_event(
                request.app.state.redis,
                tenant_id,
                "thread_created",
                {"imported": imported_count},
            )

        return {"imported": imported_count, "skipped": skipped_count}

    @app_router.post("/api/chat", response_model=ChatResponse)
    @limiter.limit(config.rate_limit_chat)
    async def chat_endpoint(
        request: Request,
        chat_request: ChatRequest,
        tenant_id: str = Depends(get_tenant_id),
    ):
        logger.debug(
            "Received chat request for tenant: %s (tool_settings keys: %s)",
            tenant_id,
            sorted(chat_request.tool_settings.keys())
            if isinstance(chat_request.tool_settings, dict)
            else [],
        )
        is_acp_runtime = chat_request.agent_runtime == "antigravity_acp"
        if is_acp_runtime:
            _validate_acp_chat_request(chat_request)
            if not chat_request.model:
                chat_request.model = "antigravity-acp"

        if not chat_request.model:
            raise HTTPException(status_code=400, detail="No AI model selected")

        if chat_request.calculate_grounding:
            await verify_infrastructure_access(request, tenant_id)

        # Override the base_url if a local model is chosen and a local url is provided
        from backend.routes.admin import _models_cache

        local_url_header = request.headers.get("x-byod-local-url")
        if local_url_header and chat_request.model in _models_cache.get("Local", []):
            chat_request.base_url = local_url_header
            # Local endpoints don't need a real API key, but we provide a dummy one to pass checks
            chat_request.api_key = "dummy"

        # This is a pure Bring Your Own Key (BYOK) service for Veraxi-managed
        # inference. External ACP runtimes authenticate via the user's local CLI.
        if not is_acp_runtime and not chat_request.api_key:
            raise HTTPException(
                status_code=403,
                detail="You must provide your own LLM API key. Add your key in Settings → API Keys.",
            )

        requested_thinking = chat_request.thinking_level or (
            chat_request.tool_settings.get("thinking_level")
            if isinstance(chat_request.tool_settings, dict)
            else None
        )
        if not is_acp_runtime and requested_thinking is not None:
            from backend.thinking_policy import (
                UnsupportedThinkingLevelError,
                build_litellm_thinking_params,
                get_cached_local_probe,
                probe_local_runtime,
            )

            if (
                chat_request.base_url
                and get_cached_local_probe(chat_request.base_url) is None
            ):
                await probe_local_runtime(
                    chat_request.base_url, [chat_request.model]
                )
            try:
                build_litellm_thinking_params(
                    chat_request.model,
                    requested_thinking,
                    base_url=chat_request.base_url,
                )
            except UnsupportedThinkingLevelError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        api_key_override = chat_request.api_key or None
        is_flagged = (
            False
            if is_acp_runtime and not api_key_override
            else await moderate_text(chat_request.question, api_key=api_key_override)
        )
        if is_flagged:
            raise HTTPException(
                status_code=400, detail="Message flagged by content moderation policy."
            )
        try:
            thread_id = chat_request.thread_id or str(uuid.uuid4())
            title_task = None
            if not chat_request.is_temporary:
                added = await request.app.state.redis.sadd(
                    f"tenant:{tenant_id}:threads", thread_id
                )
                await request.app.state.redis.hset(
                    f"tenant:{tenant_id}:thread_timestamps", thread_id, str(time.time())
                )
                # Serialize read-merge-write per thread so overlapping
                # requests cannot clobber each other's Code Mode fields.
                async with _get_thread_mutation_lock(thread_id):
                    # Fail-soft: a Redis double without hget (unit-test
                    # fakes) simply means "no stored meta to merge".
                    _hget = getattr(request.app.state.redis, "hget", None)
                    existing_meta_raw = (
                        await _hget(
                            f"tenant:{tenant_id}:thread_code_meta", thread_id
                        )
                        if _hget is not None
                        else None
                    )
                    merged_meta = _merged_code_meta(existing_meta_raw, chat_request)
                    # Hydrate omitted Code Mode fields from the stored
                    # meta so a follow-up turn that only repeats the
                    # thread_id still runs in the thread's workspace,
                    # without overriding explicit tool_settings values.
                    if existing_meta_raw is not None:
                        raw_ts = chat_request.tool_settings or {}
                        if (
                            not _field_explicitly_set(chat_request, "workspace_mode")
                            and "workspace_mode" not in raw_ts
                        ):
                            chat_request.workspace_mode = merged_meta["workspace_mode"]
                        if (
                            not _field_explicitly_set(chat_request, "repo_key")
                            and "repo_key" not in raw_ts
                        ):
                            chat_request.repo_key = merged_meta["repo_key"]
                        if (
                            not _field_explicitly_set(chat_request, "branch")
                            and "branch" not in raw_ts
                        ):
                            chat_request.branch = merged_meta["branch"]
                        if (
                            not _field_explicitly_set(chat_request, "source_scope")
                            and "source_scope" not in raw_ts
                        ):
                            chat_request.source_scope = (
                                merged_meta["selected_sources"] or None
                            )
                    await _save_thread_code_meta(
                        request.app.state.redis,
                        tenant_id,
                        thread_id,
                        merged_meta,
                    )
                if added == 1:
                    initial_title = (
                        chat_request.question[:40] + "..."
                        if len(chat_request.question) > 40
                        else chat_request.question
                    )
                    await request.app.state.redis.hset(
                        f"tenant:{tenant_id}:thread_titles", thread_id, initial_title
                    )
                    await notify_sync_event(
                        request.app.state.redis,
                        tenant_id,
                        "thread_created",
                        {"thread_id": thread_id, "title": initial_title},
                    )
                    if not is_acp_runtime or api_key_override:
                        title_task = asyncio.create_task(
                            _generate_and_save_title(
                                chat_request.question,
                                tenant_id,
                                thread_id,
                                request.app.state.redis,
                                api_key_override=api_key_override,
                                base_url_override=chat_request.base_url,
                                model_override=chat_request.model,
                            )
                        )
                else:
                    await notify_sync_event(
                        request.app.state.redis,
                        tenant_id,
                        "thread_updated",
                        {"thread_id": thread_id},
                    )
            if chat_request.stream:
                return StreamingResponse(
                    _stream_events(
                        chat_request,
                        tenant_id,
                        thread_id,
                        api_key_override,
                        title_task,
                        request.app.state.redis,
                    ),
                    media_type="text/event-stream",
                )
            # Inject custom_system_prompt + Code Mode fields into tool_settings
            ts = _effective_tool_settings(chat_request)

            async with _get_thread_mutation_lock(thread_id):
                _active_thread_generations.add(thread_id)
            try:
                answer, context, metrics = await answer_question(
                    chat_request.question,
                    tenant_id=tenant_id,
                    thread_id=thread_id,
                    return_context=True,
                    return_metrics=True,
                    is_temporary=chat_request.is_temporary,
                    api_key_override=api_key_override,
                    base_url_override=chat_request.base_url,
                    model_override=chat_request.model,
                    calculate_grounding=chat_request.calculate_grounding,
                    tool_settings=ts,
                )
            finally:
                _active_thread_generations.discard(thread_id)
            if not chat_request.is_temporary:
                await _notify_thread_message_mutation(
                    request.app.state.redis,
                    tenant_id,
                    thread_id,
                    event_type="message_added",
                )
            return ChatResponse(
                answer=answer,
                context=context,
                grounding_score=metrics.get("grounding_score") if metrics else None,
                metrics=metrics or None,
                thread_id=thread_id,
            )
        except HTTPException:
            raise  # Re-raise FastAPI errors with their original details
        except TimeoutError as e:
            sentry_sdk.capture_exception(e)
            logger.exception("Timeout error processing question")
            raise HTTPException(status_code=504, detail="Request timeout. Please try again later.")
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.exception("Error processing question")
            raise HTTPException(
                status_code=500,
                detail=_friendly_provider_error(e),
            )

    @app_router.get("/api/chat/threads")
    async def list_threads(
        request: Request,
        workspace_mode: str | None = None,
        repo_key: str | None = None,
        tenant_id: str = Depends(get_tenant_id),
    ):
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

    @app_router.get("/api/chat/threads/{thread_id}")
    async def get_thread_history(
        thread_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ):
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
                await setup_postgres_checkpointer_once(memory, config_obj.postgres_url)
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
            except Exception as e:
                sentry_sdk.capture_exception(e)
                logger.error(f"Failed to fetch feedback: {e}")
            activity_history = []
            reasoning_history: list[dict | None] = []
            files_changed_history: list[dict | None] = []
            error_history: list[str | None] = []
            try:
                activity_raw = await request.app.state.redis.hget(
                    f"tenant:{tenant_id}:thread_activities", thread_id
                )
                if activity_raw:
                    decoded = json.loads(activity_raw.decode("utf-8"))
                    if isinstance(decoded, list):
                        activity_history = [
                            item.get("activity", [])
                            if isinstance(item, dict)
                            else item
                            for item in decoded
                            if isinstance(item, (dict, list))
                        ]
                        reasoning_history = [
                            {
                                "reasoning": item.get("reasoning"),
                                "reasoning_duration_seconds": item.get(
                                    "reasoning_duration_seconds"
                                ),
                            }
                            if isinstance(item, dict)
                            else None
                            for item in decoded
                            if isinstance(item, (dict, list))
                        ]
                        files_changed_history = [
                            item.get("files_changed")
                            if isinstance(item, dict)
                            else None
                            for item in decoded
                            if isinstance(item, (dict, list))
                        ]
                        error_history = [
                            item.get("error") if isinstance(item, dict) else None
                            for item in decoded
                            if isinstance(item, (dict, list))
                        ]
                        response_times = [
                            item.get("response_at") if isinstance(item, dict) else None
                            for item in decoded
                            if isinstance(item, (dict, list))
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
                                    message.additional_kwargs.setdefault(
                                        "metrics", {}
                                    )["response_at"] = response_at
            except Exception as e:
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

    @app_router.post("/api/chat/threads/{thread_id}/share")
    async def share_thread(
        thread_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ):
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
                    await setup_postgres_checkpointer_once(memory, config_obj.postgres_url)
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
    async def get_shared_thread(share_id: str, request: Request):
        data = await request.app.state.redis.get(f"share:{share_id}")
        if not data:
            raise HTTPException(
                status_code=404, detail="Shared link not found or expired"
            )
        return json.loads(data)

    @app_router.get("/shared/threads/{thread_id}")
    async def get_shared_thread_history(thread_id: str, request: Request):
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

    @app_router.post("/api/chat/messages/{message_id}/feedback")
    async def submit_feedback(
        message_id: str,
        payload: FeedbackRequest,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ):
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
    ):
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
                    await setup_postgres_checkpointer_once(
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
                    from backend.mcp_server.orchestrator import _get_workflow

                    workflow = _get_workflow()
                    app = workflow.compile(checkpointer=memory)
                    await app.aupdate_state(
                        {"configurable": {"thread_id": payload.thread_id}},
                        {"messages": [target_msg]},
                    )
            await _notify_thread_message_mutation(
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

    async def _compaction_saver(request: Request, tenant_id: str, thread_id: str):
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

    async def _replace_thread_messages(memory, thread_id: str, new_messages: list):
        """Replace a thread's full message list in the checkpointer."""
        from langchain_core.messages import RemoveMessage
        from langgraph.graph.message import REMOVE_ALL_MESSAGES

        from backend.mcp_server.orchestrator import _get_workflow

        workflow = _get_workflow()
        app = workflow.compile(checkpointer=memory)
        await app.aupdate_state(
            {"configurable": {"thread_id": thread_id}},
            {"messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES), *new_messages]},
        )

    @app_router.post("/api/chat/threads/{thread_id}/compact/preview")
    async def compact_preview(
        thread_id: str,
        payload: CompactPreviewRequest,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ):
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
                    await setup_postgres_checkpointer_once(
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
    ):
        """Apply a user-accepted (possibly edited) compaction summary."""
        try:
            config_obj, saver_ctx = await _compaction_saver(
                request, tenant_id, thread_id
            )
            _ensure_thread_not_generating(thread_id)
            async with _get_thread_mutation_lock(thread_id):
                _ensure_thread_not_generating(thread_id)
                async with saver_ctx as memory:
                    if config_obj.postgres_url:
                        await setup_postgres_checkpointer_once(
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
                    await _notify_thread_message_mutation(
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

    @app_router.post("/api/chat/threads/{thread_id}/compact/restore")
    async def compact_restore(
        thread_id: str,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ):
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
            _ensure_thread_not_generating(thread_id)
            async with _get_thread_mutation_lock(thread_id):
                _ensure_thread_not_generating(thread_id)
                async with saver_ctx as memory:
                    if config_obj.postgres_url:
                        await setup_postgres_checkpointer_once(
                            memory, config_obj.postgres_url
                        )
                    result = await _restore_compaction_tx(
                        memory,
                        _replace_thread_messages,
                        request.app.state.redis,
                        tenant_id,
                        thread_id,
                    )
                    await _notify_thread_message_mutation(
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
    ):
        """Stage 0: replace old tool-result bodies with placeholders.

        Deterministic, no LLM call — the cheap context-recovery step
        that runs before summarization is even considered."""
        try:
            config_obj, saver_ctx = await _compaction_saver(
                request, tenant_id, thread_id
            )
            _ensure_thread_not_generating(thread_id)
            async with _get_thread_mutation_lock(thread_id):
                _ensure_thread_not_generating(thread_id)
                async with saver_ctx as memory:
                    if config_obj.postgres_url:
                        await setup_postgres_checkpointer_once(
                            memory, config_obj.postgres_url
                        )
                    result = await _clear_tool_results_tx(
                        memory,
                        _replace_thread_messages,
                        thread_id,
                        payload,
                    )
                    await _notify_thread_message_mutation(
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
    ):
        return {"status": "ok", "message": "Regenerate triggered (mock)"}

    @app_router.put("/api/chat/threads/{thread_id}/title")
    async def rename_thread(
        thread_id: str,
        payload: TitleRequest,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ):
        if tenant_id != "local_guest":
            is_owner = await request.app.state.redis.sismember(
                f"tenant:{tenant_id}:threads", thread_id
            )
            if not is_owner:
                raise HTTPException(status_code=404, detail="Thread not found")
        await request.app.state.redis.hset(
            f"tenant:{tenant_id}:thread_titles", thread_id, payload.title
        )
        await notify_sync_event(
            request.app.state.redis,
            tenant_id,
            "thread_renamed",
            {"thread_id": thread_id, "title": payload.title},
        )
        return {"status": "ok"}

    @app_router.post("/api/chat/threads/{thread_id}/pin")
    async def toggle_pin_thread(
        thread_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ):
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
            await notify_sync_event(
                request.app.state.redis,
                tenant_id,
                "thread_updated",
                {"thread_id": thread_id},
            )
            return {"status": "unpinned"}
        await request.app.state.redis.sadd(
            f"tenant:{tenant_id}:pinned_threads", thread_id
        )
        await notify_sync_event(
            request.app.state.redis,
            tenant_id,
            "thread_updated",
            {"thread_id": thread_id},
        )
        return {"status": "pinned"}

    @app_router.post("/api/chat/threads/{thread_id}/archive")
    async def toggle_archive_thread(
        thread_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ):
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
            await notify_sync_event(
                request.app.state.redis,
                tenant_id,
                "thread_updated",
                {"thread_id": thread_id},
            )
            return {"status": "unarchived"}
        await request.app.state.redis.sadd(
            f"tenant:{tenant_id}:archived_threads", thread_id
        )
        await notify_sync_event(
            request.app.state.redis,
            tenant_id,
            "thread_updated",
            {"thread_id": thread_id},
        )
        return {"status": "archived"}

    @app_router.delete("/api/chat/threads/{thread_id}")
    async def delete_thread(
        thread_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ):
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
        await _delete_postgres_checkpoints([thread_id])
        await notify_sync_event(
            request.app.state.redis,
            tenant_id,
            "thread_deleted",
            {"thread_id": thread_id},
        )
        return {"status": "deleted"}

    @app_router.delete("/api/chat/threads")
    async def delete_all_threads(
        request: Request, tenant_id: str = Depends(get_tenant_id)
    ):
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
            await _delete_postgres_checkpoints(tids)
        await notify_sync_event(
            request.app.state.redis,
            tenant_id,
            "thread_deleted",
            {"all": True},
        )
        return {"status": "all_deleted"}

    @app_router.post("/api/chat/threads/{thread_id}/duplicate")
    async def duplicate_thread(
        thread_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ):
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
        await notify_sync_event(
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
                    await setup_postgres_checkpointer_once(memory, config_obj.postgres_url)
                    state = await memory.aget_tuple(
                        {"configurable": {"thread_id": thread_id}}
                    )
                    if state:
                        raw_messages = state.checkpoint.get("channel_values", {}).get(
                            "messages", []
                        )
                        if raw_messages:
                            copied_messages = _prepare_duplicated_messages(raw_messages)
                            from backend.mcp_server.orchestrator import _get_workflow

                            workflow = _get_workflow()
                            app = workflow.compile(checkpointer=memory)
                            await app.aupdate_state(
                                {"configurable": {"thread_id": new_thread_id}},
                                {"messages": copied_messages},
                            )
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error duplicating LangGraph state: {e}")
        return {"status": "ok", "new_thread_id": new_thread_id}
