"""File attachment endpoints — upload, list, delete."""

import asyncio
import hashlib
import json
import logging
import os
import re
import uuid
from pathlib import Path

import magic
import sentry_sdk
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from urllib.parse import quote as url_quote

_optional_bearer = HTTPBearer(auto_error=False)


class SignDocumentRequest(BaseModel):
    path: str
    ttl_sec: int = Field(default=900, ge=60, le=900)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["files"])

MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024  # 25 MB


from backend.ingestion.document_parser import (
    extract_attachment_text as _extract_attachment_text,
)


def _is_traversal_attempt(raw_path: str) -> bool:
    """Detects traversal intent in an unresolved document path.

    Used only to choose 403 (forbidden) over 404 for paths that try to
    escape the approved directories: ".." segments, encoded separators,
    null bytes, or any absolute path (an absolute path that resolved
    inside an approved directory would already have been served).
    """
    if "\x00" in raw_path or os.path.isabs(raw_path):
        return True
    lowered = raw_path.lower()
    if "%2f" in lowered or "%5c" in lowered:
        return True
    parts = raw_path.replace("\\", "/").split("/")
    return ".." in parts


def _detect_pdf_content(file_path: str) -> bool:
    """Checks if a file is a PDF via extension or magic bytes."""
    if file_path.lower().endswith(".pdf"):
        return True
    try:
        with open(file_path, "rb") as f:
            header = f.read(5)
            return header.startswith(b"%PDF-")
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError):
        return False


def _safe_tenant_dir(tenant_id: str) -> str:
    """Map a tenant_id to a traversal-safe single directory segment."""
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", tenant_id or "").strip("_")
    if not cleaned or cleaned in (".", ".."):
        return hashlib.sha256((tenant_id or "").encode("utf-8")).hexdigest()[:24]
    return cleaned[:64]


def _is_under_dir(path: str, base_dir: str) -> bool:
    try:
        real_base = os.path.realpath(base_dir)
        real_target = os.path.realpath(path)
        return os.path.commonpath([real_base, real_target]) == real_base
    except ValueError:
        return False


def _raw_doc_source_candidates(
    resolved_path: str, allowed_dirs: list[str]
) -> list[str]:
    """Build exact source/document_id candidates for an approved on-disk file."""
    real_target = os.path.realpath(resolved_path)
    basename = os.path.basename(real_target)
    candidates: list[str] = [basename, real_target]
    if basename.lower().endswith(".pdf"):
        candidates.append(basename[:-4])
    for base_dir in allowed_dirs:
        if not base_dir or not _is_under_dir(real_target, base_dir):
            continue
        rel = os.path.relpath(real_target, os.path.realpath(base_dir))
        if rel and rel != ".":
            candidates.append(rel)
            if rel.lower().endswith(".pdf"):
                candidates.append(rel[:-4])
    return list(dict.fromkeys(c for c in candidates if c))


def _tenant_owns_ingested_source(
    tenant_id: str, source_candidates: list[str], config
) -> bool:
    """Check whether ``tenant_id`` owns an ingested document matching ``source_candidates``."""
    if not source_candidates:
        return False
    try:
        from backend.storage.qdrant_client import QdrantStorageClient

        qdrant = QdrantStorageClient.from_config(config)
        collection = getattr(config, "qdrant_collection_name", "veraxi_docs")
        return bool(
            qdrant.tenant_owns_source(collection, tenant_id, source_candidates)
        )
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as exc:
        logger.debug("Qdrant ownership check failed for %s: %s", tenant_id, exc)
        return False


async def _is_raw_doc_authorized_for_tenant(
    resolved_path: str,
    tenant_id: str,
    request: Request,
    config,
    allowed_dirs: list[str] | None = None,
) -> bool:
    """Enforce tenant ownership on /api/documents/raw when AUTH_ENABLED=true."""
    if not getattr(config, "auth_enabled", True):
        return True

    uploads_root = os.path.join(os.getcwd(), "uploads")
    tenant_uploads = os.path.join(uploads_root, _safe_tenant_dir(tenant_id))
    if _is_under_dir(resolved_path, tenant_uploads):
        return True
    if _is_under_dir(resolved_path, uploads_root):
        return False

    if not getattr(config, "is_enterprise", False):
        seed_dir = os.path.join(os.getcwd(), "seed")
        if _is_under_dir(resolved_path, seed_dir):
            return True

    redis = getattr(request.app.state, "redis", None)
    if redis is not None:
        try:
            files_map = await redis.hgetall(f"tenant:{tenant_id}:files")
            real_resolved = await asyncio.to_thread(os.path.realpath, resolved_path)
            for raw_meta in (files_map or {}).values():
                decoded = (
                    raw_meta.decode("utf-8")
                    if isinstance(raw_meta, bytes)
                    else str(raw_meta)
                )
                meta = json.loads(decoded)
                meta_path = meta.get("path")
                if (
                    meta_path
                    and await asyncio.to_thread(os.path.realpath, meta_path)
                    == real_resolved
                ):
                    return True
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as exc:
            logger.debug("Redis ownership check failed for %s: %s", tenant_id, exc)

    candidates = _raw_doc_source_candidates(resolved_path, allowed_dirs or [])
    return await asyncio.to_thread(
        _tenant_owns_ingested_source, tenant_id, candidates, config
    )


def _resolve_raw_doc_tenant(
    get_tenant_id,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
) -> str:
    override = request.app.dependency_overrides.get(get_tenant_id)
    if override is not None:
        return override()
    return get_tenant_id(request, credentials)


def _register_document_sign_route(
    app_router, get_tenant_id, verify_infrastructure_access, limiter, config
):
    @app_router.post("/api/documents/sign")
    @limiter.limit(config.rate_limit_ingest)
    async def sign_document_citation(
        request: Request,
        payload: SignDocumentRequest,
        tenant_id: str = Depends(get_tenant_id),
    ):
        """Mint a short-lived signed citation token (vxd_*) for an authorized document."""
        if not payload.path:
            raise HTTPException(status_code=400, detail="Document path required")

        allowed_candidates = [
            os.path.join(os.getcwd(), "uploads"),
            os.path.join(os.getcwd(), "seed"),
            "/app/data",
        ]
        custom_dir = os.environ.get("DOCUMENTS_DIR")
        if custom_dir:
            allowed_candidates.append(custom_dir)

        from backend.mcp_server.handlers.tool_registry import (
            _resolve_inside_allowed_dirs,
        )

        resolved_path = _resolve_inside_allowed_dirs(payload.path, allowed_candidates)
        if resolved_path is None:
            if _is_traversal_attempt(payload.path):
                raise HTTPException(
                    status_code=403, detail="Access to specified path is forbidden"
                )
            raise HTTPException(status_code=404, detail="Document not found")

        if not await _is_raw_doc_authorized_for_tenant(
            resolved_path, tenant_id, request, config, allowed_dirs=allowed_candidates
        ):
            raise HTTPException(status_code=404, detail="Document not found")

        from backend.security.scoped_tokens import mint_document_citation_token

        token = mint_document_citation_token(
            tenant_id, resolved_path, ttl_sec=payload.ttl_sec
        )
        encoded_path = url_quote(payload.path)
        return {
            "doc_token": token,
            "path": payload.path,
            "url": f"/api/documents/raw?path={encoded_path}&doc_token={token}",
            "expires_in": payload.ttl_sec,
        }


def _register_raw_document_route(
    app_router, get_tenant_id, verify_infrastructure_access, limiter, config
):
    @app_router.api_route("/api/documents/raw", methods=["GET", "HEAD"])
    @limiter.limit(config.rate_limit_chat)
    async def view_raw_document(
        path: str,
        request: Request,
        doc_token: str | None = None,
        credentials: HTTPAuthorizationCredentials | None = Depends(_optional_bearer),  # noqa: B008
    ):
        """Streams an on-disk document for inline browser/webview viewing.

        Enforces directory whitelisting, detects PDF headers for extensionless files,
        and sets Content-Disposition inline so browsers render with #page=N support.
        """
        if not path:
            raise HTTPException(status_code=400, detail="Document path required")

        # Resolve strictly inside the approved document directories via
        # scandir-based resolution: the path that reaches FileResponse is
        # built from directory entries under a server-controlled base dir,
        # never from the raw request string, and outside files are never
        # probed (no file-existence oracle).
        allowed_candidates = [
            os.path.join(os.getcwd(), "uploads"),
            os.path.join(os.getcwd(), "seed"),
            "/app/data",
        ]
        custom_dir = os.environ.get("DOCUMENTS_DIR")
        if custom_dir:
            allowed_candidates.append(custom_dir)

        resolved_path = None
        try:
            from backend.mcp_server.handlers.tool_registry import (
                _resolve_inside_allowed_dirs,
            )

            resolved_path = _resolve_inside_allowed_dirs(path, allowed_candidates)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            logger.debug(f"Document resolution failed for {path}: {e}")

        if doc_token:
            if resolved_path is None:
                if _is_traversal_attempt(path):
                    raise HTTPException(
                        status_code=403, detail="Access to specified path is forbidden"
                    )
                raise HTTPException(status_code=404, detail="Document not found")

            from backend.security.scoped_tokens import (
                ScopedTokenError,
                verify_document_citation_token,
            )

            try:
                token_tenant_id = verify_document_citation_token(
                    doc_token, resolved_path
                )
            except ScopedTokenError:
                raise HTTPException(status_code=404, detail="Document not found")

            if credentials is not None:
                header_tenant_id = _resolve_raw_doc_tenant(
                    get_tenant_id, request, credentials
                )
                if header_tenant_id != token_tenant_id:
                    raise HTTPException(status_code=404, detail="Document not found")
        else:
            tenant_id = _resolve_raw_doc_tenant(get_tenant_id, request, credentials)
            if resolved_path is None:
                if _is_traversal_attempt(path):
                    raise HTTPException(
                        status_code=403, detail="Access to specified path is forbidden"
                    )
                raise HTTPException(status_code=404, detail="Document not found")
            if not await _is_raw_doc_authorized_for_tenant(
                resolved_path,
                tenant_id,
                request,
                config,
                allowed_dirs=allowed_candidates,
            ):
                raise HTTPException(status_code=404, detail="Document not found")

        is_pdf = _detect_pdf_content(resolved_path)
        media_type = "application/pdf" if is_pdf else "application/octet-stream"
        filename = os.path.basename(resolved_path)
        # Strip characters that could break out of the quoted
        # Content-Disposition filename or inject extra headers.
        filename = filename.translate(str.maketrans("", "", '"\r\n;'))
        if is_pdf and not filename.lower().endswith(".pdf"):
            filename = f"{filename}.pdf"

        return FileResponse(
            path=resolved_path,
            media_type=media_type,
            headers={
                "Content-Disposition": f'inline; filename="{filename}"',
            },
        )


def _register_attachment_routes(
    app_router, get_tenant_id, verify_infrastructure_access, limiter, config
):
    @app_router.post("/api/chat/upload_attachment")
    async def upload_attachment(
        request: Request,
        file: UploadFile = File(...),  # noqa: B008
        tenant_id: str = Depends(get_tenant_id),
    ):
        try:
            tenant_dir = os.path.join("uploads", _safe_tenant_dir(tenant_id))
            os.makedirs(tenant_dir, exist_ok=True)
            file_id = str(uuid.uuid4())
            _, file_extension = os.path.splitext(file.filename or "")
            file_path = os.path.join(tenant_dir, f"{file_id}{file_extension}")

            chunks = []
            total_size = 0
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_size += len(chunk)
                if total_size > MAX_ATTACHMENT_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File too large (max {MAX_ATTACHMENT_BYTES // (1024 * 1024)}MB)",
                    )
                chunks.append(chunk)
            content = b"".join(chunks)

            await asyncio.to_thread(Path(file_path).write_bytes, content)
            file_size = len(content)
            import time

            file_metadata = {
                "id": file_id,
                "filename": file.filename,
                "size": file_size,
                "date": int(time.time()),
                "path": file_path,
            }
            await request.app.state.redis.hset(
                f"tenant:{tenant_id}:files", file_id, json.dumps(file_metadata)
            )
            mime_type = await asyncio.to_thread(magic.from_file, file_path, mime=True)
            extracted_text = await asyncio.to_thread(
                _extract_attachment_text,
                file_path,
                file.filename,
                content,
                mime_type,
                parser=config.document_parser,
            )
            return {"text": extracted_text, "file_id": file_id}
        except HTTPException:
            raise
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error uploading attachment: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @app_router.get("/api/chat/files")
    async def get_files(request: Request, tenant_id: str = Depends(get_tenant_id)):
        try:
            files_dict = await request.app.state.redis.hgetall(
                f"tenant:{tenant_id}:files"
            )
            return {
                "files": [
                    json.loads(fmeta.decode("utf-8")) for fmeta in files_dict.values()
                ]
            }
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            logger.error(f"Error getting files: {e}")
            return {"files": []}

    @app_router.delete("/api/chat/files/{file_id}")
    async def delete_file(
        file_id: str, request: Request, tenant_id: str = Depends(get_tenant_id)
    ):
        try:
            file_meta_raw = await request.app.state.redis.hget(
                f"tenant:{tenant_id}:files", file_id
            )
            if file_meta_raw:
                file_meta = json.loads(file_meta_raw.decode("utf-8"))
                target_path = file_meta.get("path")
                if target_path:
                    abs_target = await asyncio.to_thread(os.path.abspath, target_path)
                    uploads_dir = await asyncio.to_thread(os.path.abspath, "uploads")
                    if abs_target.startswith(
                        uploads_dir + os.sep
                    ) and await asyncio.to_thread(os.path.exists, abs_target):
                        await asyncio.to_thread(os.remove, abs_target)
                await request.app.state.redis.hdel(f"tenant:{tenant_id}:files", file_id)
            return {"success": True}
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            logger.error(f"Error deleting file: {e}")
            raise HTTPException(status_code=500, detail=str(e))


def register_file_routes(
    app_router, get_tenant_id, verify_infrastructure_access, limiter, config
):
    """Register all file routes with injected auth dependencies."""
    _register_document_sign_route(
        app_router, get_tenant_id, verify_infrastructure_access, limiter, config
    )
    _register_raw_document_route(
        app_router, get_tenant_id, verify_infrastructure_access, limiter, config
    )
    _register_attachment_routes(
        app_router, get_tenant_id, verify_infrastructure_access, limiter, config
    )
