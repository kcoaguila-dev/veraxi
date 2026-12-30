"""Published artifact endpoints — publish, unpublish, and the public page.

Backs the Flutter artifact panel's Share/publish flow (Claude-style):
a signed-in user publishes a code or renderable artifact, gets back a
public ``/a/{id}`` URL anyone can open, and can unpublish it again.
Records live in Redis alongside the gateway's other state (thread
activities in routes/chat.py, attachment metadata in routes/files.py).

The module also hosts the artifact-work sync endpoints
(``/api/artifacts/work/{thread_id}``): the panel's per-artifact work
(version history, current version, published link) stored per tenant
in Redis so it syncs across devices the way chat history does.
Unlike publish, work sync is private per-tenant data, so every
tenant — guests included — may use it.
"""

import json
import logging
import re
import uuid
from datetime import UTC, datetime

import sentry_sdk
from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from backend.mcp_server.llm_loop import run_single_completion

logger = logging.getLogger(__name__)

# get_tenant_id (backend/api_gateway.py) resolves unauthenticated
# "guest" requests — an x-guest header or ?guest=true with no
# credentials — to this identity. Guests may chat with their own API
# key, but publishing requires a real signed-in account, so the
# publish/delete endpoints reject it with 401.
GUEST_TENANT_ID = "local_guest"

ARTIFACT_KEY_PREFIX = "published_artifact:"
from backend.services.artifact_limits import MAX_CODE_CHARS, MAX_TITLE_CHARS
VALID_ARTIFACT_KINDS = {"html", "svg", "mermaid", "react", "markdown", "code"}

# Artifact-work sync limits: a state holds at most this many versions,
# each at most MAX_CODE_CHARS long, and the whole serialized state
# must stay under the total cap (413, like oversize published code).
MAX_WORK_VERSIONS = 200
MAX_WORK_STATE_CHARS = 1_000_000

# Artifact runtime storage limits (window.veraxiStorage scopes):
# at most this many keys per scope, each value at most this long,
# and the whole scope at most this many characters in total.
MAX_STORAGE_KEYS = 100
MAX_STORAGE_VALUE_CHARS = 100_000
MAX_STORAGE_SCOPE_CHARS = 2_000_000
MAX_STORAGE_KEY_CHARS = 500
MAX_STORAGE_SCOPE_ID_CHARS = 300

# In-artifact AI bridge limits (window.veraxi.complete): a single
# non-streaming completion with a bounded prompt, an equally bounded
# optional system prompt, and a capped token budget. Oversize text
# is a 413 (like oversize code); a bad token budget is a 400.
MAX_COMPLETE_PROMPT_CHARS = 16_000
MAX_COMPLETE_SYSTEM_CHARS = 16_000
MAX_COMPLETE_TOKENS = 2048
DEFAULT_COMPLETE_TOKENS = 1024

# Content-Security-Policy for the public artifact page. A srcdoc
# iframe's document has no URL of its own and *inherits the embedding
# page's CSP*, so this single policy governs both documents:
# - The outer page ships no scripts of its own and needs none; the
#   script-src allowance exists solely for the inherited inner
#   document, whose builders run inline bootstrap code
#   ('unsafe-inline') and load Babel, Mermaid, and marked from the CDN
#   hosts below, resolve npm imports through esm.sh (script-src for
#   the module loads, connect-src for its fetches), and pull in the
#   Tailwind Play CDN.
# - frame-src must explicitly allow the srcdoc frame ('self'/about:)
#   because default-src 'none' would otherwise block the frame itself.
# - img-src/style-src cover artifact content (inline styles throughout
#   the builders, data:/remote images); everything else falls back to
#   'none'.
PUBLIC_PAGE_CSP = (
    "default-src 'none'; "
    "script-src 'unsafe-inline' blob: https://unpkg.com https://cdn.jsdelivr.net "
    "https://esm.sh https://cdn.tailwindcss.com; "
    "connect-src https://esm.sh; "
    "img-src data: https:; "
    "style-src 'unsafe-inline'; "
    "font-src data: https:; "
    "frame-src 'self' about:; "
    "base-uri 'none'; "
    "form-action 'none'"
)


PUBLIC_STORAGE_SHIM_SCRIPT = """<script>
(function () {
  var store = {};
  var api = {
    get: function (key) {
      return Promise.resolve(
        Object.prototype.hasOwnProperty.call(store, key) ? store[key] : null);
    },
    set: function (key, value) { store[key] = String(value); return Promise.resolve(); },
    delete: function (key) { delete store[key]; return Promise.resolve(); },
    list: function (prefix) {
      prefix = prefix || '';
      return Promise.resolve(Object.keys(store).filter(function (k) {
        return k.indexOf(prefix) === 0;
      }).sort());
    }
  };
  window.veraxiStorage = api;
  window.storage = api;
  window.__veraxiStorageReply = function () {};
})();
</script>
"""


PUBLIC_AI_STUB_SCRIPT = """<script>
(function () {
  // AI calls are disabled on public artifact pages: an anonymous
  // viewer must never be able to spend the author's API quota.
  // The stub still defines the API so artifacts written against
  // window.veraxi.complete / window.claude.complete fail with a
  // clear, catchable error instead of a TypeError.
  var disabled = function () {
    return Promise.reject(new Error('AI calls are disabled on public artifacts'));
  };
  var veraxi = window.veraxi || {};
  veraxi.complete = disabled;
  window.veraxi = veraxi;
  var claude = window.claude || {};
  claude.complete = disabled;
  window.claude = claude;
})();
</script>
"""


def _inject_public_shim(document: str) -> str:
    """Insert missing public shims (storage + disabled-AI stub) before </head>."""
    parts: list[str] = []
    if "window.veraxiStorage" not in document:
        parts.append(PUBLIC_STORAGE_SHIM_SCRIPT)
    if "AI calls are disabled on public artifacts" not in document:
        parts.append(PUBLIC_AI_STUB_SCRIPT)
    if not parts:
        return document
    scripts = "".join(parts)
    idx = document.lower().find("</head>")
    if idx >= 0:
        return document[:idx] + scripts + document[idx:]
    return document + scripts


EXPORT_FORMATS = {
    "pdf": (
        "application/pdf",
        "pdf",
    ),
    "docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "docx",
    ),
    "xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "xlsx",
    ),
    "pptx": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "pptx",
    ),
}
EXPORT_CONTENT_TYPES = {"markdown", "html", "csv", "json"}


from backend.routes.artifact_export import (
    ExportArtifactRequest,
    _build_export,
    _resolve_export_spec,
    _safe_export_filename,
    _unwrap_office_envelope,
)


class PublishArtifactRequest(BaseModel):
    """Body of POST /api/artifacts/publish.

    ``kind`` is classified client-side (html/svg/mermaid/react/
    markdown/code); anything else is stored as ``code``. When ``id``
    names an existing artifact owned by the caller, the publish
    overwrites it in place (same public URL); otherwise a fresh id is
    minted server-side.
    """

    title: str = ""
    file_name: str = ""
    language: str = ""
    code: str = ""
    kind: str = "code"
    id: str | None = None


# ---------------------------------------------------------------------------
# Storage seam + record helpers
# ---------------------------------------------------------------------------


def _get_store(request: Request):
    """Return the Redis client published artifacts are stored in.

    Mirrors how routes/chat.py and routes/files.py reach Redis through
    ``request.app.state.redis`` (the gateway lifespan pool). Kept as a
    module-level seam so tests can substitute an in-memory fake without
    a live Redis.
    """
    return request.app.state.redis


def _artifact_key(artifact_id: str) -> str:
    return f"{ARTIFACT_KEY_PREFIX}{artifact_id}"


def _work_key(tenant_id: str, thread_id: str) -> str:
    """Redis hash holding one thread's synced artifact work for a
    tenant, keyed like the tenant's other chat state (routes/chat.py
    uses ``tenant:{tenant_id}:thread_titles`` and friends). Fields
    are ``"{message_index}:{artifact_index}"``."""
    return f"tenant:{tenant_id}:artifact_work:{thread_id}"


def _storage_key(tenant_id: str, scope_id: str) -> str:
    """Redis hash holding one artifact scope's runtime storage for
    a tenant. Fields are the storage keys; values are the raw
    strings. Draft scopes look like
    ``{thread_id}:{message_index}:{artifact_index}`` and published
    scopes like ``pub:{artifact_id}`` — deliberately separate from
    the published-artifact record itself, so unpublishing a public
    page never deletes the author's draft storage."""
    return f"tenant:{tenant_id}:artifact_storage:{scope_id}"


def _validate_scope_id(scope_id: str) -> None:
    if (
        not scope_id
        or len(scope_id) > MAX_STORAGE_SCOPE_ID_CHARS
        or "/" in scope_id
    ):
        raise HTTPException(status_code=400, detail="invalid scope_id")


def _decode(raw) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, bytes):
        return raw.decode("utf-8")
    return raw


async def _load_artifact(store, artifact_id: str) -> dict | None:
    raw = _decode(await store.get(_artifact_key(artifact_id)))
    if raw is None:
        return None
    try:
        record = json.loads(raw)
    except (TypeError, ValueError):
        logger.warning("Corrupt published artifact record for id %s", artifact_id)
        return None
    return record if isinstance(record, dict) else None


def _require_signed_in_tenant(tenant_id: str) -> None:
    if tenant_id == GUEST_TENANT_ID:
        raise HTTPException(
            status_code=401,
            detail="Publishing requires a signed-in account",
        )


def _normalize_kind(kind) -> str:
    return kind if kind in VALID_ARTIFACT_KINDS else "code"


def _require_non_negative_int(body: dict, name: str) -> int:
    value = body.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise HTTPException(
            status_code=400, detail=f"{name} must be an integer >= 0"
        )
    return value


def _parse_work_payload(body) -> tuple[int, int, dict]:
    """Validate a PUT /api/artifacts/work body and return
    ``(message_index, artifact_index, state)``.

    Parsed by hand rather than with a pydantic model so every
    validation failure is a 400 (a model would answer 422 for type
    errors). Only the shape is checked: ``state`` must be an object
    whose ``versions`` is a list of strings within the size limits;
    all other fields (``updatedAt``, …) are stored opaquely.
    """
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="request body must be an object")
    message_index = _require_non_negative_int(body, "message_index")
    artifact_index = _require_non_negative_int(body, "artifact_index")
    state = body.get("state")
    if not isinstance(state, dict):
        raise HTTPException(status_code=400, detail="state must be an object")
    versions = state.get("versions")
    if (
        not isinstance(versions, list)
        or len(versions) > MAX_WORK_VERSIONS
        or any(
            not isinstance(version, str) or len(version) > MAX_CODE_CHARS
            for version in versions
        )
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                f"state.versions must be a list of at most {MAX_WORK_VERSIONS} "
                f"strings, each at most {MAX_CODE_CHARS} characters"
            ),
        )
    if len(json.dumps(state)) > MAX_WORK_STATE_CHARS:
        raise HTTPException(
            status_code=413,
            detail=f"state too large (max {MAX_WORK_STATE_CHARS} characters)",
        )
    return message_index, artifact_index, state


# ---------------------------------------------------------------------------
# React source preparation — Python port of prepareReactArtifact in
# app/lib/features/chat/views/widgets/artifact_html_documents.dart.
# Keep the two in step: same import handling, same import map, same
# auto-mount snippet.
# ---------------------------------------------------------------------------

_IMPORT_STATEMENT_PATTERN = re.compile(
    r"""import\s+(?:([\s\S]*?)\s+from\s+)?['"]([^'"]+)['"];?"""
)
_DEFAULT_DECL_PATTERN = re.compile(
    r"export\s+default\s+(function|class)\s+([A-Za-z_$][\w$]*)"
)
_DEFAULT_NAME_PATTERN = re.compile(
    r"export\s+default\s+([A-Za-z_$][\w$]*)\s*;?\s*(?=\n|$)"
)
_EXPORT_PREFIX_PATTERN = re.compile(
    r"export\s+(?=(?:function|const|let|var|class)\s)"
)
_MANUAL_HOOKS_PATTERN = re.compile(r"(?:const|let|var)\s*\{([^}]*)\}\s*=\s*React\b")
_BRACES_PATTERN = re.compile(r"\{([\s\S]*)\}")

# Packages the React document's import map pins to esm.sh builds (see
# _REACT_IMPORT_MAP). Imports of these — and of their subpaths — stay
# exactly as written; the map resolves them.
_IMPORT_MAPPED_PACKAGES = {"react", "react-dom", "recharts", "lodash", "lucide-react"}

_HOOK_NAMES = [
    "useState",
    "useEffect",
    "useRef",
    "useMemo",
    "useCallback",
    "useContext",
    "useReducer",
]


from backend.routes.artifact_documents import (  # noqa: F401
    _build_artifact_document,
    _build_code_document,
    _build_html_document,
    _build_markdown_document,
    _build_mermaid_document,
    _build_react_document,
    _build_svg_document,
    _esm_url_for,
    _is_import_mapped,
    _named_bindings,
    _react_sibling_bundle,
    _render_public_page,
    _resolve_sibling,
    _sibling_bootstrap_script,
    prepare_react_artifact,
)


def _parse_complete_payload(body) -> dict:
    """Validate a POST /api/artifacts/complete body (field whitelist).

    Only the fields below are read — anything else in the body is
    ignored, so an artifact cannot smuggle extra parameters into
    the LLM call. Bad shapes are 400; oversize text is 413.
    """
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="request body must be an object")
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise HTTPException(status_code=400, detail="prompt is required")
    if len(prompt) > MAX_COMPLETE_PROMPT_CHARS:
        raise HTTPException(
            status_code=413,
            detail=f"prompt too large (max {MAX_COMPLETE_PROMPT_CHARS} characters)",
        )
    system = body.get("system")
    if system is not None:
        if not isinstance(system, str):
            raise HTTPException(status_code=400, detail="system must be a string")
        if len(system) > MAX_COMPLETE_SYSTEM_CHARS:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"system too large (max {MAX_COMPLETE_SYSTEM_CHARS} characters)"
                ),
            )
    model = body.get("model")
    if model is not None and not isinstance(model, str):
        raise HTTPException(status_code=400, detail="model must be a string")
    max_tokens = body.get("max_tokens", DEFAULT_COMPLETE_TOKENS)
    if isinstance(max_tokens, bool) or not isinstance(max_tokens, int):
        raise HTTPException(status_code=400, detail="max_tokens must be an integer")
    if max_tokens < 1 or max_tokens > MAX_COMPLETE_TOKENS:
        raise HTTPException(
            status_code=400,
            detail=f"max_tokens must be between 1 and {MAX_COMPLETE_TOKENS}",
        )
    api_key = body.get("api_key")
    if api_key is not None and not isinstance(api_key, str):
        raise HTTPException(status_code=400, detail="api_key must be a string")
    base_url = body.get("base_url")
    if base_url is not None and not isinstance(base_url, str):
        raise HTTPException(status_code=400, detail="base_url must be a string")
    if base_url and not api_key:
        raise HTTPException(
            status_code=400,
            detail="api_key is required when base_url is provided",
        )
    return {
        "prompt": prompt,
        "system": system,
        "model": model,
        "max_tokens": max_tokens,
        "api_key": api_key,
        "base_url": base_url,
    }


async def _run_artifact_completion(
    request: Request,
    fields: dict,
    *,
    tenant_id: str,
) -> str:
    """Resolve BYOK overrides the way routes/chat.py does and run
    the single completion: the caller's own key/base_url from the
    body (sent by the host app from its secure key storage — never
    by the artifact frame), with the x-byod-local-url header giving
    local models their endpoint and a dummy key, as in chat."""
    from backend.routes.admin import _models_cache

    api_key = fields["api_key"]
    base_url = fields["base_url"]
    local_url = request.headers.get("x-byod-local-url")
    model = fields["model"]
    if local_url and base_url is None and model in _models_cache.get("Local", []):
        base_url = local_url
        if api_key is None:
            api_key = "dummy"
    if tenant_id == GUEST_TENANT_ID and not api_key:
        raise HTTPException(
            status_code=401,
            detail="Guest mode requires an API key",
        )
    return await run_single_completion(
        fields["prompt"],
        system=fields["system"],
        model_override=model,
        api_key_override=api_key,
        base_url_override=base_url,
        max_tokens=fields["max_tokens"],
    )


def _register_artifact_publish_routes(app_router, get_tenant_id, limiter, config):
    """Register artifact publish, export, completion, and delete endpoints."""

    @app_router.post("/api/artifacts/publish")
    @limiter.limit(config.rate_limit_ingest)
    async def publish_artifact(
        request: Request,
        payload: PublishArtifactRequest,
        tenant_id: str = Depends(get_tenant_id),
    ):
        _require_signed_in_tenant(tenant_id)
        if not payload.code:
            raise HTTPException(status_code=400, detail="code is required")
        if len(payload.code) > MAX_CODE_CHARS:
            raise HTTPException(
                status_code=413,
                detail=f"code too large (max {MAX_CODE_CHARS} characters)",
            )
        if len(payload.title) > MAX_TITLE_CHARS:
            raise HTTPException(
                status_code=400,
                detail=f"title too long (max {MAX_TITLE_CHARS} characters)",
            )
        try:
            store = _get_store(request)
            now = datetime.now(UTC).isoformat()
            existing = None
            if payload.id:
                existing = await _load_artifact(store, payload.id)
                if existing is not None and existing.get("tenant_id") != tenant_id:
                    # Don't leak that the id exists under another tenant.
                    raise HTTPException(
                        status_code=404, detail="Artifact not found"
                    )
            if existing is not None and payload.id:
                artifact_id = payload.id
                created_at = existing.get("created_at") or now
            else:
                artifact_id = uuid.uuid4().hex
                created_at = now
            record = {
                "id": artifact_id,
                "tenant_id": tenant_id,
                "title": payload.title,
                "file_name": payload.file_name,
                "language": payload.language,
                "code": payload.code,
                "kind": _normalize_kind(payload.kind),
                "created_at": created_at,
                "updated_at": now,
            }
            await store.set(_artifact_key(artifact_id), json.dumps(record))
        except HTTPException:
            raise
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error publishing artifact: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        # The gateway runs behind ProxyHeadersMiddleware with
        # trusted_hosts="*", so request.base_url reflects the public
        # host and the returned URL is directly shareable.
        url = f"{request.base_url}a/{artifact_id}"
        return {"id": artifact_id, "url": url}

def _register_artifact_export_route(app_router, get_tenant_id, limiter, config):
    """Register artifact export endpoint."""

    @app_router.post("/api/artifacts/export")
    @limiter.limit(config.rate_limit_ingest)
    async def export_artifact(
        request: Request,
        payload: ExportArtifactRequest,
        tenant_id: str = Depends(get_tenant_id),
    ):
        # Like work sync, export is a pure function of the caller's
        # own content — no shared state — so guests may use it too.
        if payload.format not in EXPORT_FORMATS:
            raise HTTPException(
                status_code=400,
                detail=f"format must be one of {sorted(EXPORT_FORMATS)}",
            )
        if payload.content_type not in EXPORT_CONTENT_TYPES:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"content_type must be one of {sorted(EXPORT_CONTENT_TYPES)}"
                ),
            )
        if len(payload.title) > MAX_TITLE_CHARS:
            raise HTTPException(
                status_code=400,
                detail=f"title too long (max {MAX_TITLE_CHARS} characters)",
            )
        if len(payload.content) > MAX_CODE_CHARS:
            raise HTTPException(
                status_code=413,
                detail=f"content too large (max {MAX_CODE_CHARS} characters)",
            )
        if (
            payload.spec is not None
            and len(json.dumps(payload.spec)) > MAX_CODE_CHARS
        ):
            raise HTTPException(
                status_code=413,
                detail=f"spec too large (max {MAX_CODE_CHARS} characters)",
            )
        payload = _unwrap_office_envelope(payload)
        spec = _resolve_export_spec(payload)
        try:
            data = _build_export(payload, spec)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error exporting artifact: {e}")
            raise HTTPException(status_code=500, detail=str(e)) from e
        media_type, extension = EXPORT_FORMATS[payload.format]
        filename = _safe_export_filename(payload.title, extension)
        return Response(
            content=data,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

def _register_artifact_completion_routes(app_router, get_tenant_id, limiter, config):
    """Register artifact AI completion and delete endpoints."""

    @app_router.post("/api/artifacts/complete")
    @limiter.limit(config.rate_limit_artifact_complete)
    async def complete_artifact(
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ):
        # The in-artifact AI bridge (window.veraxi.complete): the
        # sandboxed preview frame never holds any credential — it
        # posts the prompt to the host app, which calls this endpoint
        # with the tenant's own session/BYOK key, so the completion
        # spends the caller's quota exactly like a chat message.
        # Guests are allowed for the same reason as work/storage:
        # the tenant identity is what gets billed/rate-limited.
        try:
            body = await request.json()
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError):
            raise HTTPException(
                status_code=400, detail="request body must be valid JSON"
            )
        fields = _parse_complete_payload(body)
        try:
            text = await _run_artifact_completion(
                request, fields, tenant_id=tenant_id
            )
        except HTTPException:
            raise
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error completing artifact prompt: {e}")
            raise HTTPException(
                status_code=502, detail="AI completion failed"
            ) from e
        return {"text": text}

    @app_router.delete("/api/artifacts/{artifact_id}")
    async def delete_artifact(
        artifact_id: str,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ):
        _require_signed_in_tenant(tenant_id)
        try:
            store = _get_store(request)
            existing = await _load_artifact(store, artifact_id)
            if existing is None or existing.get("tenant_id") != tenant_id:
                # Missing and not-owned look identical: don't leak
                # existence.
                raise HTTPException(status_code=404, detail="Artifact not found")
            await store.delete(_artifact_key(artifact_id))
        except HTTPException:
            raise
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error deleting artifact: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        return {"deleted": True}

def _register_artifact_work_routes(app_router, get_tenant_id, limiter, config):
    """Register per-thread artifact work sync endpoints."""

    @app_router.put("/api/artifacts/work/{thread_id}")
    @limiter.limit(config.rate_limit_ingest)
    async def put_artifact_work(
        thread_id: str,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ):
        # No _require_signed_in_tenant here: work sync is private
        # per-tenant data, and chat history already works for the
        # guest identity the same way, so every tenant may sync.
        try:
            body = await request.json()
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError):
            raise HTTPException(
                status_code=400, detail="request body must be valid JSON"
            )
        message_index, artifact_index, state = _parse_work_payload(body)
        try:
            store = _get_store(request)
            await store.hset(
                _work_key(tenant_id, thread_id),
                f"{message_index}:{artifact_index}",
                json.dumps(state),
            )
        except HTTPException:
            raise
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error saving artifact work: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        return {"saved": True}

    @app_router.get("/api/artifacts/work/{thread_id}")
    async def get_artifact_work(
        thread_id: str,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ):
        try:
            store = _get_store(request)
            raw_entries = await store.hgetall(_work_key(tenant_id, thread_id))
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error loading artifact work: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        entries = {}
        for raw_field, raw_value in (raw_entries or {}).items():
            field = _decode(raw_field)
            try:
                decoded_value = _decode(raw_value)
                if decoded_value is None:
                    raise TypeError("Artifact work value decoded to None")
                entries[field] = json.loads(decoded_value)
            except (TypeError, ValueError) as e:
                # A corrupt entry is skipped, not fatal: the rest of
                # the thread's work still syncs.
                sentry_sdk.capture_exception(e)
                logger.warning(
                    "Corrupt artifact work entry %s in thread %s", field, thread_id
                )
        return {"entries": entries}

def _register_artifact_storage_routes(app_router, get_tenant_id, limiter, config):
    """Register artifact runtime storage and public preview endpoints."""

    @app_router.get("/api/artifacts/storage/{scope_id}")
    async def get_artifact_storage(
        scope_id: str,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ):
        # Like work sync, runtime storage is private per-tenant
        # data, so guests may use their own scopes too.
        _validate_scope_id(scope_id)
        try:
            store = _get_store(request)
            raw_entries = await store.hgetall(_storage_key(tenant_id, scope_id))
        except HTTPException:
            raise
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error loading artifact storage: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        entries = {}
        for raw_field, raw_value in (raw_entries or {}).items():
            field = _decode(raw_field)
            value = _decode(raw_value)
            if field is not None and value is not None:
                entries[field] = value
        return {"entries": entries}

def _register_artifact_storage_write_routes(app_router, get_tenant_id, limiter, config):
    """Register artifact runtime storage write and delete endpoints."""

    @app_router.put("/api/artifacts/storage/{scope_id}")
    @limiter.limit(config.rate_limit_ingest)
    async def put_artifact_storage(
        scope_id: str,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ):
        _validate_scope_id(scope_id)
        try:
            body = await request.json()
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError):
            raise HTTPException(
                status_code=400, detail="request body must be valid JSON"
            )
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="request body must be an object")
        key = body.get("key")
        value = body.get("value")
        if not isinstance(key, str) or not key or len(key) > MAX_STORAGE_KEY_CHARS:
            raise HTTPException(
                status_code=400,
                detail=f"key must be a string of 1..{MAX_STORAGE_KEY_CHARS} characters",
            )
        if not isinstance(value, str):
            raise HTTPException(status_code=400, detail="value must be a string")
        if len(value) > MAX_STORAGE_VALUE_CHARS:
            raise HTTPException(
                status_code=413,
                detail=f"value too large (max {MAX_STORAGE_VALUE_CHARS} characters)",
            )
        try:
            store = _get_store(request)
            storage_key = _storage_key(tenant_id, scope_id)
            existing = await store.hgetall(storage_key) or {}
            decoded = {
                _decode(f): _decode(v) for f, v in existing.items()
            }
            if key not in decoded and len(decoded) >= MAX_STORAGE_KEYS:
                raise HTTPException(
                    status_code=413,
                    detail=f"too many keys for this artifact (max {MAX_STORAGE_KEYS})",
                )
            total = (
                sum(len(v or "") for k, v in decoded.items() if k != key)
                + len(value)
            )
            if total > MAX_STORAGE_SCOPE_CHARS:
                raise HTTPException(
                    status_code=413,
                    detail=(
                        f"storage scope too large "
                        f"(max {MAX_STORAGE_SCOPE_CHARS} characters)"
                    ),
                )
            await store.hset(storage_key, key, value)
        except HTTPException:
            raise
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error saving artifact storage: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        return {"saved": True}

    @app_router.delete("/api/artifacts/storage/{scope_id}/{key}")
    async def delete_artifact_storage(
        scope_id: str,
        key: str,
        request: Request,
        tenant_id: str = Depends(get_tenant_id),
    ):
        _validate_scope_id(scope_id)
        try:
            store = _get_store(request)
            await store.hdel(_storage_key(tenant_id, scope_id), key)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError) as e:
            sentry_sdk.capture_exception(e)
            logger.error(f"Error deleting artifact storage: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        return {"deleted": True}

def _register_artifact_public_routes(app_router):
    """Register public artifact HTML preview endpoint."""

    @app_router.get("/a/{artifact_id}")
    async def get_public_artifact(artifact_id: str, request: Request):
        artifact = await _load_artifact(_get_store(request), artifact_id)
        if artifact is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        return HTMLResponse(
            content=_render_public_page(artifact),
            headers={
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": PUBLIC_PAGE_CSP,
            },
        )


def register_artifact_routes(
    app_router, get_tenant_id, verify_infrastructure_access, limiter, config
):
    """Register all published-artifact routes with injected auth dependencies."""
    _register_artifact_publish_routes(app_router, get_tenant_id, limiter, config)
    _register_artifact_export_route(app_router, get_tenant_id, limiter, config)
    _register_artifact_completion_routes(app_router, get_tenant_id, limiter, config)
    _register_artifact_work_routes(app_router, get_tenant_id, limiter, config)
    _register_artifact_storage_routes(app_router, get_tenant_id, limiter, config)
    _register_artifact_storage_write_routes(app_router, get_tenant_id, limiter, config)
    _register_artifact_public_routes(app_router)
