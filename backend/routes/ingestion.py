"""Ingestion endpoints — text, file upload, URL, schema management, and memory."""

import asyncio
import json
import logging
import os
import tempfile
import uuid
from typing import Any

import magic
import sentry_sdk
from backend.config import get_config
from backend.ingestion.document_parser import (
    convert_document_to_markdown as _convert_document_to_markdown,
)
from backend.storage.errors import SERVICE_BOUNDARY_ERRORS
from backend.storage.neo4j_client import Neo4jStorageClient
from backend.storage.qdrant_client import QdrantStorageClient
from backend.storage.quota import check_tenant_hard_cap
from backend.storage.source_registry import (
    delete_tenant_source,
    list_tenant_sources,
)
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["ingestion"])


class IngestRequest(BaseModel):
    text: str
    fast_extraction: bool = False
    language: str = "en"
    custom_stop_words: list[str] = []


class MemoryIngestRequest(BaseModel):
    content: str
    model: str | None = None
    api_key: str | None = None
    base_url: str | None = None


class UrlIngestRequest(BaseModel):
    url: str
    fast_extraction: bool = False
    language: str = "en"
    custom_stop_words: list[str] = []
    model: str = "gemini-2.5-flash-lite"
    chunk_size: int = 800
    chunk_overlap: int = 150


class SchemaDefinition(BaseModel):
    entities: list[str]
    relations: dict[str, dict[str, list[str]]]


class AutoGenerateSchemaRequest(BaseModel):
    description: str
    temperature: float = 0.3
    max_entities: int = 6
    max_relations: int = 10


class SourceReindexRequest(BaseModel):
    source_id: str
    category: str = "doc"


async def _ensure_schema_exists(redis: Any, tenant_id: str, sample_text: str) -> None:
    schema_json = await redis.get(f"tenant:{tenant_id}:schema")
    if schema_json:
        return
    logger.info(
        f"No schema found for tenant {tenant_id}. Auto-generating from ingested content..."
    )
    config = get_config()
    from backend.prompts import get_auto_ontology_prompt
    from openai import AsyncOpenAI

    client = AsyncOpenAI(**config.get_llm_client_args())
    try:
        prompt = get_auto_ontology_prompt(6, 10)
        snippet = sample_text[:3000]
        response = await client.chat.completions.create(
            model=config.llm_model_name,
            messages=[
                {"role": "system", "content": prompt},
                {
                    "role": "user",
                    "content": f"Generate a schema for the following text:\n\n{snippet}",
                },
            ],
            response_format={"type": "json_object"},
            temperature=0.3,
        )
        content = response.choices[0].message.content
        await redis.set(f"tenant:{tenant_id}:schema", content)
        logger.info(f"Auto-generated and saved schema for tenant {tenant_id}.")
    except SERVICE_BOUNDARY_ERRORS as e:
        logger.error(f"Failed to auto-generate schema: {e}")


_ALLOWED_MIMES = [
    "application/pdf",
    "text/plain",
    "text/markdown",
    "text/html",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
    "image/png",
    "image/jpeg",
    "image/tiff",
    "image/bmp",
]


_INLINE_INGESTION_SEMAPHORE = asyncio.Semaphore(2)


async def _track_active_job(
    redis: Any,
    tenant_id: str,
    job_id: str,
    source: str,
    stage: str = "Queued",
    progress: float = 0.15,
) -> None:
    """Persist active ingestion job metadata in Redis for Knowledge Hub queue UI."""
    hset = getattr(redis, "hset", None)
    if not callable(hset):
        return
    try:
        await hset(
            f"tenant:{tenant_id}:active_jobs",
            job_id,
            json.dumps(
                {
                    "job_id": job_id,
                    "source": source,
                    "stage": stage,
                    "progress": progress,
                }
            ),
        )
    except Exception:
        logger.debug("Unable to track active job %s in Redis", job_id, exc_info=True)


async def _clear_active_job(redis: Any, tenant_id: str, job_id: str) -> None:
    """Remove completed/failed ingestion job metadata from the active queue."""
    hdel = getattr(redis, "hdel", None)
    if not callable(hdel):
        return
    try:
        await hdel(f"tenant:{tenant_id}:active_jobs", job_id)
    except Exception:
        logger.debug("Unable to clear active job %s in Redis", job_id, exc_info=True)


async def _list_active_jobs(redis: Any, tenant_id: str) -> list[dict]:
    """Return all currently tracked active ingestion jobs for one tenant."""
    hgetall = getattr(redis, "hgetall", None)
    if not callable(hgetall):
        return []
    try:
        raw_map = await hgetall(f"tenant:{tenant_id}:active_jobs")
        if not isinstance(raw_map, dict):
            return []
        jobs = []
        for raw in raw_map.values():
            decoded = raw.decode("utf-8") if isinstance(raw, bytes) else raw
            jobs.append(json.loads(decoded))
        return jobs
    except Exception:
        logger.debug("Unable to list active jobs for %s", tenant_id, exc_info=True)
        return []


async def _run_inline_ingestion_task(redis: Any, job_id: str, *args: Any) -> None:
    """Execute ingestion in-process and persist job status to Redis for status polling."""
    from backend.worker import process_ingestion_task

    key = f"inline_job:{job_id}"
    tenant_id = str(args[1]) if len(args) > 1 else "default"
    source_name = str(args[8]) if len(args) > 8 and args[8] else "Text Ingestion"
    try:
        async with _INLINE_INGESTION_SEMAPHORE:
            await redis.setex(
                key, 3600, json.dumps({"status": "in_progress", "result": None})
            )
            await _track_active_job(
                redis,
                tenant_id,
                job_id,
                source_name,
                stage="Chunking + Dual-Write",
                progress=0.6,
            )
            result = await process_ingestion_task({"redis": redis}, *args)
        if isinstance(result, dict) and result.get("status") == "error":
            payload = {
                "status": "error",
                "error": result.get("message", "Unknown error"),
            }
        else:
            payload = {"status": "complete", "result": result}
        await redis.setex(key, 3600, json.dumps(payload))
    except SERVICE_BOUNDARY_ERRORS as err:
        logger.error(f"Inline ingestion job {job_id} failed: {err}")
        await redis.setex(key, 3600, json.dumps({"status": "error", "error": str(err)}))
    finally:
        await _clear_active_job(redis, tenant_id, job_id)


async def _store_encrypted_byod_ref(
    redis: Any, job_id: str, snapshot: dict[str, str | None]
) -> str:
    """Encrypt BYOD credentials via token_vault and store under a short-TTL Redis key."""
    from backend.security.token_vault import encrypt_secrets

    ref = f"byod:job:{job_id}"
    ciphertext = encrypt_secrets(snapshot)
    await redis.setex(ref, 1800, ciphertext)
    return ref


async def _dispatch_ingestion_job(request: Request, config: Any, *args: Any) -> dict:
    """Dispatch ingestion task either via in-process background task (inline) or ARQ Redis queue."""
    from backend import context as byod_context

    tenant_id = str(args[1]) if len(args) > 1 else "default"
    source_name = str(args[8]) if len(args) > 8 and args[8] else "Text Ingestion"
    redis = request.app.state.redis
    require_byod = bool(getattr(request.state, "require_byod", False))
    byod_snapshot = byod_context.snapshot_byod_context()

    if config.worker_mode == "inline":
        job_id = str(uuid.uuid4())
        await redis.setex(
            f"inline_job:{job_id}",
            3600,
            json.dumps({"status": "queued", "result": None}),
        )
        await _track_active_job(
            redis, tenant_id, job_id, source_name, stage="Queued", progress=0.15
        )
        asyncio.create_task(_run_inline_ingestion_task(redis, job_id, *args))
        return {"status": "queued", "job_id": job_id}

    byod_ref: str | None = None
    if byod_snapshot is not None:
        byod_ref = await _store_encrypted_byod_ref(
            redis, str(uuid.uuid4()), byod_snapshot
        )

    enqueue_kwargs: dict[str, Any] = {}
    if byod_ref is not None or require_byod:
        enqueue_kwargs["byod_ref"] = byod_ref
        enqueue_kwargs["require_byod"] = require_byod

    job = await redis.enqueue_job("process_ingestion_task", *args, **enqueue_kwargs)
    await _track_active_job(
        redis, tenant_id, job.job_id, source_name, stage="Queued", progress=0.15
    )
    return {"status": "queued", "job_id": job.job_id}


def _register_ingestion_data_routes(
    app_router: Any, get_tenant_id: Any, verify_infrastructure_access: Any, limiter: Any, config: Any
) -> Any:
    @app_router.post("/api/admin/ingest")
    @limiter.limit(config.rate_limit_ingest)
    async def ingest_data(
        request: Request,
        ingest_request: IngestRequest,
        tenant_id: str = Depends(verify_infrastructure_access),
    ) -> Any:
        try:
            await asyncio.to_thread(check_tenant_hard_cap, tenant_id, get_config())
            await _ensure_schema_exists(
                request.app.state.redis, tenant_id, ingest_request.text
            )
            return await _dispatch_ingestion_job(
                request,
                config,
                ingest_request.text,
                tenant_id,
                ingest_request.fast_extraction,
                ingest_request.language,
                ingest_request.custom_stop_words,
            )
        except SERVICE_BOUNDARY_ERRORS as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error during ingestion: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @app_router.post("/api/memory/ingest")
    @limiter.limit(config.rate_limit_ingest)
    async def ingest_memory(
        request: Request,
        memory_request: MemoryIngestRequest,
        tenant_id: str = Depends(verify_infrastructure_access),
    ) -> Any:
        try:
            await asyncio.to_thread(check_tenant_hard_cap, tenant_id, get_config())
            content_with_tag = f"The following is a verified long-term memory fact to be saved about the user:\n{memory_request.content}"
            await _ensure_schema_exists(
                request.app.state.redis, tenant_id, content_with_tag
            )
            model_name = memory_request.model or "gemini-2.5-flash-lite"
            return await _dispatch_ingestion_job(
                request,
                config,
                content_with_tag,
                tenant_id,
                False,
                "en",
                None,
                model_name,
            )
        except SERVICE_BOUNDARY_ERRORS as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error during memory ingestion: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @app_router.post("/api/admin/ingest/upload")
    @limiter.limit(config.rate_limit_ingest)
    async def ingest_upload(
        request: Request,
        file: UploadFile = File(...),  # noqa: B008
        fast_extraction: bool = Form(False),
        language: str = Form("en"),
        custom_stop_words: str = Form(""),
        model: str = Form("gemini-2.5-flash-lite"),
        chunk_size: int = Form(800),
        chunk_overlap: int = Form(150),
        tenant_id: str = Depends(verify_infrastructure_access),
    ) -> Any:
        try:
            await asyncio.to_thread(check_tenant_hard_cap, tenant_id, get_config())
            MAX_FILE_SIZE = 50 * 1024 * 1024
            size = 0
            _, file_extension = os.path.splitext(file.filename or "")
            with tempfile.NamedTemporaryFile(
                delete=False, suffix=file_extension
            ) as tmp_file:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_FILE_SIZE:
                        os.unlink(tmp_file.name)
                        raise HTTPException(
                            status_code=413,
                            detail="File exceeds the 50MB maximum upload limit. Please upload a smaller file.",
                        )
                    tmp_file.write(chunk)
                tmp_path = tmp_file.name
            mime_type = magic.from_file(tmp_path, mime=True)
            if mime_type not in _ALLOWED_MIMES:
                os.unlink(tmp_path)
                logger.warning(
                    f"File upload blocked. Invalid magic bytes detected: {mime_type} for file {file.filename}"
                )
                raise HTTPException(
                    status_code=400,
                    detail="Invalid file type. Supported formats: PDF, Word, PowerPoint, Excel, HTML, Text, and Images (PNG/JPG).",
                )
            logger.info(
                f"Converting file {file.filename} with {config.document_parser}..."
            )
            markdown_text = await asyncio.to_thread(
                _convert_document_to_markdown, tmp_path, parser=config.document_parser
            )
            os.unlink(tmp_path)
            logger.info(
                f"Enqueueing {len(markdown_text)} bytes of markdown from {file.filename}"
            )
            parsed_stop_words = (
                [w.strip() for w in custom_stop_words.split(",")]
                if custom_stop_words
                else []
            )
            await _ensure_schema_exists(
                request.app.state.redis, tenant_id, markdown_text
            )
            return await _dispatch_ingestion_job(
                request,
                config,
                markdown_text,
                tenant_id,
                fast_extraction,
                language,
                parsed_stop_words,
                model,
                chunk_size,
                chunk_overlap,
                file.filename or "uploaded_file",
            )
        except HTTPException:
            raise
        except SERVICE_BOUNDARY_ERRORS as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error during file ingestion: {e}")
            raise HTTPException(status_code=500, detail=str(e))


def _register_ingestion_url_route(
    app_router: Any, get_tenant_id: Any, verify_infrastructure_access: Any, limiter: Any, config: Any
) -> Any:
    @app_router.post("/api/admin/ingest/url")
    @limiter.limit(config.rate_limit_ingest)
    async def ingest_url(
        request: Request,
        url_request: UrlIngestRequest,
        tenant_id: str = Depends(verify_infrastructure_access),
    ) -> Any:
        from backend.security.ssrf import (
            SsrfBlockedError,
            fetch_external_url_safe,
            validate_external_url,
        )

        try:
            validate_external_url(url_request.url)
        except SsrfBlockedError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        tmp_path: str | None = None
        try:
            await asyncio.to_thread(check_tenant_hard_cap, tenant_id, get_config())
            logger.info(
                f"Fetching URL {url_request.url} safely for {config.document_parser}..."
            )
            body, _content_type, final_url = await asyncio.to_thread(
                fetch_external_url_safe,
                url_request.url,
                max_bytes=50 * 1024 * 1024,
            )
            _, ext = os.path.splitext(final_url.split("?", 1)[0])
            suffix = ext if ext and len(ext) <= 10 else ".html"
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp_file:
                tmp_file.write(body)
                tmp_path = tmp_file.name

            mime_type = magic.from_file(tmp_path, mime=True)
            if mime_type not in _ALLOWED_MIMES:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported remote content type: {mime_type}",
                )

            markdown_text = await asyncio.to_thread(
                _convert_document_to_markdown,
                tmp_path,
                parser=config.document_parser,
            )
            logger.info(
                f"Enqueueing {len(markdown_text)} bytes of markdown from {final_url}"
            )
            await _ensure_schema_exists(
                request.app.state.redis, tenant_id, markdown_text
            )
            return await _dispatch_ingestion_job(
                request,
                config,
                markdown_text,
                tenant_id,
                url_request.fast_extraction,
                url_request.language,
                url_request.custom_stop_words,
                url_request.model,
                url_request.chunk_size,
                url_request.chunk_overlap,
                final_url,
            )
        except SsrfBlockedError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except HTTPException:
            raise
        except SERVICE_BOUNDARY_ERRORS as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error during URL ingestion: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        finally:
            if tmp_path is not None and await asyncio.to_thread(
                os.path.exists, tmp_path
            ):
                await asyncio.to_thread(os.unlink, tmp_path)


def _register_ingestion_status_and_schema_routes(
    app_router: Any, get_tenant_id: Any, verify_infrastructure_access: Any, limiter: Any, config: Any
) -> Any:
    @app_router.get("/api/admin/ingest/status/{job_id}")
    async def get_ingest_status(
        request: Request,
        job_id: str,
        tenant_id: str = Depends(verify_infrastructure_access),
    ) -> Any:
        from arq.jobs import Job, JobStatus

        redis = request.app.state.redis
        inline_raw = await redis.get(f"inline_job:{job_id}")
        if inline_raw:
            return json.loads(inline_raw)

        job = Job(job_id, redis)
        status = await job.status()
        if status == JobStatus.not_found:
            raise HTTPException(status_code=404, detail="Job not found")
        result_data = None
        if status == JobStatus.complete:
            await _clear_active_job(redis, tenant_id, job_id)
            info = await job.result_info()
            if info and not info.success:
                return {"status": "error", "error": str(info.result)}
            if info and info.success:
                result_data = info.result
                if (
                    isinstance(result_data, dict)
                    and result_data.get("status") == "error"
                ):
                    return {
                        "status": "error",
                        "error": result_data.get("message", "Unknown error"),
                    }
        return {
            "status": status.value if hasattr(status, "value") else str(status),
            "result": result_data,
        }

    @app_router.get("/api/admin/schema")
    async def get_schema(
        request: Request, tenant_id: str = Depends(verify_infrastructure_access)
    ) -> Any:
        schema = await request.app.state.redis.get(f"tenant:{tenant_id}:schema")
        if schema:
            return json.loads(schema)
        raise HTTPException(
            status_code=404, detail="No schema defined for this tenant."
        )

    @app_router.post("/api/admin/schema")
    async def set_schema(
        request: Request,
        schema: SchemaDefinition,
        tenant_id: str = Depends(verify_infrastructure_access),
    ) -> Any:
        await request.app.state.redis.set(
            f"tenant:{tenant_id}:schema", schema.model_dump_json()
        )
        return {"status": "success"}

    @app_router.post("/api/admin/schema/auto-generate")
    @limiter.limit(config.rate_limit_ingest)
    async def auto_generate_schema(
        request: Request,
        data: AutoGenerateSchemaRequest,
        tenant_id: str = Depends(verify_infrastructure_access),
    ) -> Any:
        if len(data.description) > 20_000:
            raise HTTPException(
                status_code=400, detail="Description exceeds maximum allowed length"
            )
        config = get_config()
        from backend.prompts import get_auto_ontology_prompt
        from openai import AsyncOpenAI

        client = AsyncOpenAI(**config.get_llm_client_args())
        try:
            prompt = get_auto_ontology_prompt(data.max_entities, data.max_relations)
            response = await client.chat.completions.create(
                model=config.llm_model_name,
                messages=[
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": data.description},
                ],
                response_format={"type": "json_object"},
                temperature=data.temperature,
            )
            return json.loads(response.choices[0].message.content or "{}")
        except SERVICE_BOUNDARY_ERRORS as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail=f"Failed to generate valid schema: {e!s}"
            )


def _register_ingestion_source_routes(
    app_router: Any, get_tenant_id: Any, verify_infrastructure_access: Any, limiter: Any, config: Any
) -> Any:
    @app_router.get("/api/admin/sources")
    async def list_sources(
        request: Request,
        tenant_id: str = Depends(verify_infrastructure_access),
    ) -> Any:
        """Return unified indexed sources inventory and active ingestion queue."""
        cfg = get_config()

        def _list_sync() -> Any:
            neo4j = Neo4jStorageClient.from_config(cfg)
            qdrant = QdrantStorageClient.from_config(cfg)
            try:
                return list_tenant_sources(
                    tenant_id,
                    neo4j,
                    qdrant,
                    cfg.qdrant_collection_name,
                )
            finally:
                neo4j.close()

        try:
            sources = await asyncio.to_thread(_list_sync)
            queue = await _list_active_jobs(request.app.state.redis, tenant_id)
            return {"sources": sources, "queue": queue}
        except Exception as exc:
            sentry_sdk.capture_exception(exc)
            logger.error("Failed to list sources: %s", exc)
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app_router.delete("/api/admin/sources")
    async def delete_source(
        source_id: str,
        category: str = "doc",
        tenant_id: str = Depends(verify_infrastructure_access),
    ) -> Any:
        """Delete a source from both Neo4j and Qdrant for the current tenant."""
        if not source_id:
            raise HTTPException(status_code=400, detail="source_id required")
        cfg = get_config()

        def _delete_sync() -> Any:
            neo4j = Neo4jStorageClient.from_config(cfg)
            qdrant = QdrantStorageClient.from_config(cfg)
            try:
                return delete_tenant_source(
                    tenant_id,
                    source_id,
                    category,
                    neo4j,
                    qdrant,
                    cfg.qdrant_collection_name,
                )
            finally:
                neo4j.close()

        try:
            counts = await asyncio.to_thread(_delete_sync)
            return {"status": "deleted", "source_id": source_id, **counts}
        except Exception as exc:
            sentry_sdk.capture_exception(exc)
            logger.error("Failed to delete source %s: %s", source_id, exc)
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app_router.post("/api/admin/sources/reindex")
    async def reindex_source(
        request: Request,
        body: SourceReindexRequest,
        tenant_id: str = Depends(verify_infrastructure_access),
    ) -> Any:
        """Trigger a refresh/re-index for a repo, URL, or vulnerability feed."""
        if body.category == "feed":
            from backend.ingestion.vuln_intel import fetch_and_write_vuln_intel
            from backend.storage.neo4j_client import Neo4jStorageClient

            neo4j = Neo4jStorageClient.from_config(config)
            summary = await asyncio.to_thread(
                fetch_and_write_vuln_intel, neo4j, tenant_id=tenant_id
            )
            return {"status": "ok", "source_id": body.source_id, **summary}

        if body.category == "repo":
            from backend.ingestion.code_graph import update_repo_code_graph
            from backend.routes.code_intel import _validate_repo_path

            cfg = get_config()

            def _lookup_repo_root() -> list[dict]:
                neo4j = Neo4jStorageClient.from_config(cfg)
                try:
                    return neo4j.execute_read(
                        """
                        MATCH (m:CodeIndexMeta {tenant_id: $tenant_id, repo_key: $repo_key})
                        RETURN m.repo_root AS repo_root
                        LIMIT 1
                        """,
                        {"tenant_id": tenant_id, "repo_key": body.source_id},
                    )
                finally:
                    neo4j.close()

            rows = await asyncio.to_thread(_lookup_repo_root)
            raw_root = (
                rows[0].get("repo_root")
                if rows and rows[0].get("repo_root")
                else body.source_id
            )
            resolved = _validate_repo_path(str(raw_root))
            counts = await asyncio.to_thread(
                update_repo_code_graph, resolved, tenant_id=tenant_id
            )
            return {"status": "ok", "source_id": body.source_id, **counts}

        if body.source_id.startswith(("http://", "https://")):
            markdown_text = await asyncio.to_thread(
                _convert_document_to_markdown,
                body.source_id,
                parser=config.document_parser,
            )
            await _ensure_schema_exists(
                request.app.state.redis, tenant_id, markdown_text
            )
            return await _dispatch_ingestion_job(
                request,
                config,
                markdown_text,
                tenant_id,
                False,
                "en",
                [],
                "gemini-2.5-flash-lite",
                800,
                150,
                body.source_id,
            )

        return {
            "status": "ok",
            "source_id": body.source_id,
            "message": "Re-upload the local document to re-index its contents.",
        }


def register_ingestion_routes(
    app_router: Any, get_tenant_id: Any, verify_infrastructure_access: Any, limiter: Any, config: Any
) -> None:
    """Register routes via cohesive sub-registrars."""
    _register_ingestion_data_routes(app_router, get_tenant_id, verify_infrastructure_access, limiter, config)
    _register_ingestion_url_route(app_router, get_tenant_id, verify_infrastructure_access, limiter, config)
    _register_ingestion_status_and_schema_routes(app_router, get_tenant_id, verify_infrastructure_access, limiter, config)
    _register_ingestion_source_routes(app_router, get_tenant_id, verify_infrastructure_access, limiter, config)
