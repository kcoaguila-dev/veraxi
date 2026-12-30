"""GDPR compliance endpoints — data export and deletion."""

import asyncio
import datetime
import logging

import sentry_sdk
from fastapi import APIRouter, Depends, HTTPException, Request

from backend.config import get_config
from backend.storage.neo4j_client import Neo4jStorageClient
from backend.storage.qdrant_client import QdrantStorageClient

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["gdpr"])


def register_gdpr_routes(
    app_router, get_tenant_id, verify_infrastructure_access, limiter, config
):
    """Register all GDPR routes with injected auth dependencies."""

    @app_router.get("/api/user/export")
    async def export_user_data(
        request: Request, tenant_id: str = Depends(get_tenant_id)
    ):
        """GDPR Compliance: Export all user data as JSON."""
        try:
            from langgraph.checkpoint.redis.aio import AsyncRedisSaver

            threads = await request.app.state.redis.smembers(
                f"tenant:{tenant_id}:threads"
            )
            titles = await request.app.state.redis.hgetall(
                f"tenant:{tenant_id}:thread_titles"
            )
            export_data: dict = {
                "tenant_id": tenant_id,
                "export_date": datetime.datetime.now(datetime.UTC).isoformat(),
                "threads": [],
            }
            async with AsyncRedisSaver.from_conn_string(
                get_config().redis_url
            ) as memory:
                sem = asyncio.Semaphore(10)

                async def _fetch_thread_export(t):
                    tid = t.decode("utf-8") if isinstance(t, bytes) else str(t)
                    title_raw = titles.get(t, b"")
                    title = (
                        title_raw.decode("utf-8")
                        if isinstance(title_raw, bytes)
                        else str(title_raw)
                    )
                    async with sem:
                        state = await memory.aget_tuple(
                            {"configurable": {"thread_id": tid}}
                        )
                    messages = []
                    if state:
                        raw_messages = state.checkpoint.get("channel_values", {}).get(
                            "messages", []
                        )
                        for m in raw_messages:
                            messages.append(
                                {"type": m.__class__.__name__, "content": m.content}
                            )
                    return {"thread_id": tid, "title": title, "messages": messages}

                if threads:
                    export_data["threads"] = list(
                        await asyncio.gather(*(_fetch_thread_export(t) for t in threads))
                    )
            return export_data
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            logger.error("ERROR IN EXPORT_USER_DATA: %s", repr(e))
            sentry_sdk.capture_exception(e)
            raise HTTPException(status_code=500, detail="Failed to export data")

    @app_router.delete("/api/user/data")
    async def delete_user_data(
        request: Request, tenant_id: str = Depends(get_tenant_id)
    ):
        """GDPR Compliance: Delete all user data."""
        try:
            # 1. Delete from Neo4j
            neo4j_client = Neo4jStorageClient()
            try:
                await asyncio.to_thread(
                    neo4j_client._driver.execute_query,
                    "MATCH (n) WHERE n.tenant_id = $tenant_id DETACH DELETE n",
                    {"tenant_id": tenant_id},
                )
            except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
                logger.error(f"Error deleting Neo4j data: {e}")
            # 2. Delete from Qdrant
            qdrant_client = QdrantStorageClient()
            try:
                from qdrant_client.http import models as rest

                selector = rest.FilterSelector(
                    filter=rest.Filter(
                        must=[
                            rest.FieldCondition(
                                key="tenant_id",
                                match=rest.MatchValue(value=tenant_id),
                            )
                        ]
                    )
                )
                await asyncio.to_thread(
                    qdrant_client.client.delete,
                    collection_name=qdrant_client.collection_name,
                    points_selector=selector,
                )
            except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
                logger.error(f"Error deleting Qdrant data: {e}")
            # 3. Delete from Redis & Postgres (Chat History)
            threads = await request.app.state.redis.smembers(
                f"tenant:{tenant_id}:threads"
            )
            if threads:
                tids = [
                    t.decode("utf-8") if isinstance(t, bytes) else str(t)
                    for t in threads
                ]
                try:
                    import psycopg

                    async with await psycopg.AsyncConnection.connect(
                        get_config().postgres_url
                    ) as conn:
                        await conn.execute(
                            "DELETE FROM checkpoints WHERE thread_id = ANY(%s)",
                            (tids,),
                        )
                        await conn.execute(
                            "DELETE FROM checkpoint_writes WHERE thread_id = ANY(%s)",
                            (tids,),
                        )
                        await conn.execute(
                            "DELETE FROM checkpoint_blobs WHERE thread_id = ANY(%s)",
                            (tids,),
                        )
                        await conn.commit()
                except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
                    logger.error(f"Error deleting Postgres chat history: {e}")

            redis_keys = [
                f"tenant:{tenant_id}:threads",
                f"tenant:{tenant_id}:thread_titles",
                f"tenant:{tenant_id}:pinned_threads",
                f"tenant:{tenant_id}:archived_threads",
                f"tenant:{tenant_id}:thread_projects",
                f"tenant:{tenant_id}:thread_timestamps",
                f"tenant:{tenant_id}:thread_activities",
            ]
            await asyncio.gather(
                *(request.app.state.redis.delete(k) for k in redis_keys)
            )
            # 4. Delete GitHub App installation/repo bindings from Supabase
            try:
                from backend.storage.runtime_clients import get_supabase_client
                from backend.services.github_app_store import delete_tenant_github_app_data

                sb = get_supabase_client()
                if sb:
                    await asyncio.to_thread(delete_tenant_github_app_data, sb, tenant_id)
            except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
                logger.error(f"Error deleting GitHub App data: {e}")
            return {"status": "success", "message": "All user data deleted"}
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            logger.error("ERROR IN DELETE_USER_DATA: %s", repr(e))
            sentry_sdk.capture_exception(e)
            raise HTTPException(status_code=500, detail="Failed to delete data")
