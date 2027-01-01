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
from backend.storage.errors import POSTGRES_ERRORS, SERVICE_BOUNDARY_ERRORS
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from openai import OpenAIError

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


from backend.routes.chat_schemas import (  # noqa: E402, F401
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
    question: Any,
    tenant_id: Any,
    thread_id: Any,
    redis: Any,
    api_key_override: Any=None,
    base_url_override: Any=None,
    model_override: Any=None,
) -> Any:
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
    except (OpenAIError,) + SERVICE_BOUNDARY_ERRORS as e:
        sentry_sdk.capture_exception(e)
        logger.error(f"Error generating title for thread {thread_id}: {e}")
        return None


from backend.routes.chat_history import (  # noqa: E402, F401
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
from backend.routes.chat_metadata import (  # noqa: E402, F401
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
    chat_request: Any, tenant_id: Any, thread_id: Any, api_key_override: Any, title_task: Any, redis: Any
) -> Any:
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

            def custom_encoder(obj: Any) -> Any:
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
            except (OpenAIError,) + SERVICE_BOUNDARY_ERRORS as e:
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
    redis_client: Any,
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
    except SERVICE_BOUNDARY_ERRORS as sync_err:
        logger.debug(f"Thread message mutation sync notify failed: {sync_err}")


async def notify_sync_event(
    redis_client: Any, tenant_id: str, event_type: str, data: dict | None = None
) -> None:
    if tenant_id == "local_guest" or redis_client is None:
        return
    version_str = "0"
    if hasattr(redis_client, "incr"):
        try:
            new_ver = await redis_client.incr(f"tenant:{tenant_id}:threads_version")
            version_str = str(new_ver)
        except SERVICE_BOUNDARY_ERRORS as e:
            logger.debug(f"Failed to increment threads_version: {e}")

    payload = {
        "event": event_type,
        "version": version_str,
        "data": data or {},
    }
    if hasattr(redis_client, "publish"):
        try:
            await redis_client.publish(
                f"tenant:{tenant_id}:sync_events", json.dumps(payload)
            )
        except SERVICE_BOUNDARY_ERRORS as e:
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
    except (ImportError, OSError, RuntimeError, ValueError) as e:
        logger.debug(
            f"Failed to prepare Postgres checkpoint cleanup for threads {thread_ids}: {e}"
        )
        return
    try:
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
    except POSTGRES_ERRORS + (RuntimeError, ValueError) as e:
        logger.debug(
            f"Failed to delete Postgres checkpoints for threads {thread_ids}: {e}"
        )


async def _validate_and_prepare_chat_request(
    request: Request,
    chat_request: ChatRequest,
    tenant_id: str,
    verify_infrastructure_access: Any,
) -> tuple[bool, str | None]:
    """Validate chat request parameters, thinking policy, and content moderation."""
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
            await probe_local_runtime(chat_request.base_url, [chat_request.model])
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
    return is_acp_runtime, api_key_override


async def _persist_chat_thread_metadata(
    redis: Any,
    tenant_id: str,
    thread_id: str,
    chat_request: ChatRequest,
    is_acp_runtime: bool,
    api_key_override: str | None,
) -> Any:
    """Register thread ownership, merge Code Mode metadata, and schedule title generation."""
    added = await redis.sadd(f"tenant:{tenant_id}:threads", thread_id)
    await redis.hset(f"tenant:{tenant_id}:thread_timestamps", thread_id, str(time.time()))
    # Serialize read-merge-write per thread so overlapping
    # requests cannot clobber each other's Code Mode fields.
    async with _get_thread_mutation_lock(thread_id):
        # Fail-soft: a Redis double without hget (unit-test
        # fakes) simply means "no stored meta to merge".
        _hget = getattr(redis, "hget", None)
        existing_meta_raw = (
            await _hget(f"tenant:{tenant_id}:thread_code_meta", thread_id)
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
                chat_request.source_scope = merged_meta["selected_sources"] or None
        await _save_thread_code_meta(redis, tenant_id, thread_id, merged_meta)

    title_task = None
    if added == 1:
        initial_title = (
            chat_request.question[:40] + "..."
            if len(chat_request.question) > 40
            else chat_request.question
        )
        await redis.hset(f"tenant:{tenant_id}:thread_titles", thread_id, initial_title)
        await notify_sync_event(
            redis,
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
                    redis,
                    api_key_override=api_key_override,
                    base_url_override=chat_request.base_url,
                    model_override=chat_request.model,
                )
            )
    else:
        await notify_sync_event(
            redis,
            tenant_id,
            "thread_updated",
            {"thread_id": thread_id},
        )
    return title_task


def _register_chat_confirm_route(app_router: Any, get_tenant_id: Any) -> Any:
    """Register tool confirmation endpoint."""

    @app_router.post("/api/chat/confirm-tool")
    async def confirm_tool(
        payload: ConfirmToolRequest,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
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

def _register_chat_sync_route(app_router: Any, get_tenant_id: Any, config: Any) -> Any:
    """Register cross-device chat sync SSE endpoint."""

    @app_router.get("/api/chat/sync")
    async def chat_sync_stream(
        request: Request, tenant_id: str = Depends(get_tenant_id)
    ) -> Any:
        if not getattr(config, "chat_live_sync_sse", True):
            return Response(status_code=204)
        if tenant_id == "local_guest":
            return StreamingResponse(iter([]), media_type="text/event-stream")

        async def event_generator() -> Any:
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
            except SERVICE_BOUNDARY_ERRORS as e:
                logger.error(f"SSE error: {e}")
            finally:
                try:
                    await pubsub.unsubscribe(f"tenant:{tenant_id}:sync_events")
                except SERVICE_BOUNDARY_ERRORS as exc:
                    logger.debug("SSE pubsub unsubscribe failed: %s", exc)
                aclose = getattr(pubsub, "aclose", None)
                if callable(aclose):
                    try:
                        await aclose()
                    except SERVICE_BOUNDARY_ERRORS as exc:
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

def _register_chat_import_route(app_router: Any, get_tenant_id: Any) -> Any:
    """Register local guest thread import endpoint."""

    @app_router.post("/api/chat/threads/import")
    async def import_threads(
        payload: ImportThreadsRequest,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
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

def _register_chat_completion_route(
    app_router: Any, get_tenant_id: Any, verify_infrastructure_access: Any, limiter: Any, config: Any
) -> Any:
    """Register main /api/chat completion and streaming endpoint."""

    @app_router.post("/api/chat", response_model=ChatResponse)
    @limiter.limit(config.rate_limit_chat)
    async def chat_endpoint(
        request: Request,
        chat_request: ChatRequest,
        tenant_id: str = Depends(get_tenant_id),
    ) -> Any:
        logger.debug(
            "Received chat request for tenant: %s (tool_settings keys: %s)",
            tenant_id,
            sorted(chat_request.tool_settings.keys())
            if isinstance(chat_request.tool_settings, dict)
            else [],
        )
        is_acp_runtime, api_key_override = await _validate_and_prepare_chat_request(
            request, chat_request, tenant_id, verify_infrastructure_access
        )
        try:
            thread_id = chat_request.thread_id or str(uuid.uuid4())
            title_task = None
            if not chat_request.is_temporary:
                title_task = await _persist_chat_thread_metadata(
                    request.app.state.redis,
                    tenant_id,
                    thread_id,
                    chat_request,
                    is_acp_runtime,
                    api_key_override,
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
                answer_result: Any = await answer_question(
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
                answer, context, metrics = answer_result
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


def register_chat_routes(
    app_router: Any, get_tenant_id: Any, verify_infrastructure_access: Any, limiter: Any, config: Any
) -> None:
    """Register all chat routes with injected auth dependencies."""
    _register_chat_confirm_route(app_router, get_tenant_id)
    _register_chat_sync_route(app_router, get_tenant_id, config)
    _register_chat_import_route(app_router, get_tenant_id)
    _register_chat_completion_route(
        app_router, get_tenant_id, verify_infrastructure_access, limiter, config
    )

    from backend.routes.chat_interactions import register_chat_interaction_routes
    from backend.routes.chat_threads import register_chat_thread_routes

    register_chat_thread_routes(
        app_router, get_tenant_id, verify_infrastructure_access, limiter, config
    )
    register_chat_interaction_routes(
        app_router, get_tenant_id, verify_infrastructure_access, limiter, config
    )
