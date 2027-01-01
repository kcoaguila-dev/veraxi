"""Repo X-Ray & Vuln Intel endpoints (Evidence-First GUI Phase 3).

Follows the ``routes/usage.py`` / ``routes/memories.py`` registration
pattern. The work itself lives in ``backend.ingestion.code_graph``,
``backend.retrieval.code_queries``, ``backend.ingestion.vuln_intel``,
``backend.ingestion.dependencies`` and
``backend.retrieval.vuln_queries`` — this module is the HTTP boundary:
path validation, error mapping and Sentry reporting.

Security: ``repo_path`` is never trusted. It must resolve (via an
``os.scandir`` segment walk from an untainted root) inside one of
the allowed roots — the same roots
``routes/files.py`` serves documents from, plus any roots the
operator lists in ``VERAXI_CODE_ROOTS`` (``os.pathsep``-separated).
The scandir-based ``_resolve_inside_allowed_dirs`` helper used by
``routes/files.py`` resolves *files* only (its final segment must be
a file), so directory targets are validated here with the same
fail-closed semantics: null bytes, ``..`` segments and anything
outside the allowed roots are rejected before any filesystem walk.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import os
from typing import Any, Literal

import sentry_sdk
from backend.ingestion.code_graph import (
    MAX_INGEST_EDGES,
    MAX_INGEST_NODES,
    derive_repo_key,
    find_index_meta_for_root,
    git_origin_repo,
    git_pull_ff_only,
    update_repo_code_graph,
    write_parsed_code_graph,
    write_repo_code_graph,
)
from backend.ingestion.vuln_intel import (
    apply_kev,
    fetch_and_write_vuln_intel,
    fetch_kev_records,
    fetch_osv_for_packages,
)
from backend.retrieval.code_queries import (
    impact_analysis,
    indexed_file,
    list_code_files,
    list_indexed_repos,
    repo_overview,
    symbol_lookup,
)
from backend.retrieval.vuln_queries import (  # noqa: F401
    audit_diff_files,
    build_vuln_report,
    ignore_vuln_finding,
    vuln_report,
)
from backend.storage.errors import SERVICE_BOUNDARY_ERRORS
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

logger = logging.getLogger(__name__)


from backend.routes.code_intel_paths import (  # noqa: E402, F401
    MAX_CODE_FILE_VIEW_BYTES,
    _allowed_roots,
    _candidate_repo_dirs,
    _find_subdir_entry,
    _is_code_file_traversal,
    _is_traversal_input,
    _read_code_file_text,
    _relative_segments_under_root,
    _resolve_code_file_on_disk,
    _validate_repo_path,
    _walk_repo_segments,
)


class CodeIngestRequest(BaseModel):
    """Request payload for indexing a local repository path."""

    repo_path: str


class CodeIngestGraphRequest(BaseModel):
    """Request payload for pushing a pre-parsed code graph (nodes + edges)."""

    repo_name: str
    nodes: list[dict] = []
    edges: list[dict] = []
    # Optional client-reported provenance: the parsing client runs
    # where the repo lives, so its git HEAD is stamped into the index
    # metadata verbatim (see code_graph.write_index_meta). Absent =
    # unknown, never guessed server-side.
    source_commit: str | None = None


class VulnReportRequest(BaseModel):
    """Request payload for generating a CVE/KEV vulnerability report."""

    repo_path: str | None = None
    dependencies: list[dict] | None = None
    sbom_json: dict | None = None
    include_reachability: bool = False
    # Optional repo key scoping code reachability to one indexed
    # repo when the tenant has several (see code_queries).
    repo: str | None = None
    # Opt-in live OSV.dev fallback: only consulted when the tenant
    # graph yields no findings (e.g. no OSV packages synced yet).
    # Off by default so a report never makes surprise network calls.
    live_osv: bool = False


class SarifIngestRequest(BaseModel):
    """Request payload for ingesting a SARIF static-analysis report."""

    sarif: dict


class AttackSyncRequest(BaseModel):
    """Request payload for syncing MITRE ATT&CK STIX data."""

    stix_json: dict | None = None


class ReconIngestRequest(BaseModel):
    """Request payload for ingesting Nuclei reconnaissance findings."""

    nuclei: str | list[dict]


class AlertIngestRequest(BaseModel):
    """Request payload for ingesting security alert records."""

    alerts: dict | list[dict]


class ScipIngestRequest(BaseModel):
    """Request payload for ingesting a SCIP semantic code index."""

    scip: dict
    # Optional canonical repo identity (owner/repo, as derive_repo_key
    # derives it for an AST ingest of the same repo). When given, the
    # SCIP graph is written into that repo partition so it replaces
    # the AST nodes of covered files; when omitted, write_scip_graph
    # falls back to the payload's metadata.project_root.
    repo_key: str | None = None


class VulnIgnoreRequest(BaseModel):
    """Request payload for suppressing or snoozing a CVE finding for a package."""

    cve_id: str = Field(..., min_length=1)
    package: str = Field(..., min_length=1)
    reason: Literal["false_positive", "not_reachable", "snooze_30d"]
    note: str | None = None
    expires_at: str | None = None


class AuditDiffRequest(BaseModel):
    """Request payload for running a diff-scoped code-intel impact audit."""

    files: list[str] = Field(default_factory=list)
    diff: str = ""
    repo: str | None = None


_last_vuln_sync_at: dict[str, str] = {}


def _extract_diff_paths(files: list[str], diff: str) -> list[str]:
    """Collect and validate unique repo-relative file paths from request + diff."""
    candidates: list[str] = list(files)
    for line in diff.splitlines():
        if line.startswith(("+++ b/", "--- a/")):
            path = line[6:].strip()
            if path and path != "/dev/null":
                candidates.append(path)
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in candidates:
        path = raw.strip()
        if not path or path in seen:
            continue
        if _is_code_file_traversal(path):
            raise HTTPException(status_code=403, detail="Path traversal is forbidden")
        seen.add(path)
        cleaned.append(path)
    return cleaned


def _default_neo4j_client() -> Any:
    """Build the production Neo4j storage client from config.

    Same construction ``code_graph.write_repo_code_graph`` uses when
    no client is injected (``Neo4jStorageClient.from_config``).
    """
    from backend.config import get_config
    from backend.storage.neo4j_client import Neo4jStorageClient

    return Neo4jStorageClient.from_config(get_config())


def _live_osv_report(
    dependencies: list[dict],
    tenant_id: str,
    include_reachability: bool = False,
    repo: str | None = None,
) -> dict:
    """Build a report from a live OSV.dev batch lookup (no graph writes).

    KEV enrichment is best-effort: if the KEV feed cannot be fetched,
    the OSV findings are returned without KEV flags rather than
    failing the report.
    """
    from backend.ingestion.dependencies import normalize_package_name
    from backend.ingestion.vuln_intel import apply_epss, fetch_epss_scores

    records = fetch_osv_for_packages(dependencies)
    try:
        apply_kev(records, fetch_kev_records())
    except Exception as exc:  # noqa: BLE001 — KEV is enrichment only
        logger.warning("KEV enrichment for live OSV report failed: %s", exc)
    cve_ids = [
        cid
        for r in records
        for cid in [r.id, *r.aliases]
        if (cid or "").upper().startswith("CVE-")
    ]
    if cve_ids:
        try:
            apply_epss(records, fetch_epss_scores(cve_ids))
        except Exception as exc:  # noqa: BLE001 — EPSS is enrichment only
            logger.warning("EPSS enrichment for live OSV report failed: %s", exc)
    index: dict[str, list[dict]] = {}
    for record in records:
        for affected in record.affected:
            ecosystem = (affected.ecosystem or "").lower()
            entry = {
                "cve_id": record.id,
                "advisory_id": record.id,
                "severity": record.severity,
                "kev": bool(record.kev),
                "epss_score": record.epss_score,
                "epss_percentile": record.epss_percentile,
                "cwe_ids": list(record.cwe_ids),
                **affected.properties(),
            }
            name = normalize_package_name(affected.product)
            index.setdefault(name, []).append(entry)
            if ecosystem and ecosystem != "cpe":
                index.setdefault(f"{ecosystem}:{name}", []).append(entry)
            # Maven OSV names are "group:artifact" while dependency
            # lists often carry just the artifact ("log4j-core").
            if ":" in name:
                artifact = normalize_package_name(name.rsplit(":", 1)[-1])
                index.setdefault(artifact, []).append(entry)
                if ecosystem and ecosystem != "cpe":
                    index.setdefault(f"{ecosystem}:{artifact}", []).append(entry)
    report = build_vuln_report(dependencies, index)
    if include_reachability:
        from backend.retrieval.vuln_queries import attach_code_reachability

        attach_code_reachability(report["findings"], tenant_id=tenant_id, repo=repo)
    report["tenant_id"] = tenant_id
    report["source"] = "osv_live"
    return report


def _write_parsed_graph(payload: CodeIngestGraphRequest, tenant_id: str) -> dict:
    """Write a pre-parsed graph payload through the ingestion writer."""
    return write_parsed_code_graph(
        _default_neo4j_client(),
        payload.nodes,
        payload.edges,
        tenant_id=tenant_id,
        repo_name=payload.repo_name,
        source_commit=payload.source_commit,
    )


def _write_scip(payload: ScipIngestRequest, tenant_id: str) -> dict:
    """Parse a SCIP payload and write it through the ingestion writer."""
    from backend.ingestion.scip_ingest import write_scip_graph

    return write_scip_graph(
        _default_neo4j_client(),
        payload.scip,
        tenant_id=tenant_id,
        repo_key=payload.repo_key,
    )


def _resolve_webhook_checkout(full_name: str) -> str | None:
    """Find the local checkout for a pushed ``owner/repo``, or None.

    Candidates are the allowed code roots themselves plus their
    immediate subdirectories (repos live one level below a root, the
    same layout the code-file endpoint scans). A candidate matches
    when its git origin slug equals ``full_name``; failing that, when
    its directory name equals the repo part of ``full_name``.
    """
    repo_name = full_name.rsplit("/", 1)[-1]
    candidates: list[str] = []
    for root in _allowed_roots():
        candidates.append(root)
        try:
            with os.scandir(root) as entries:
                for entry in entries:
                    if entry.name.startswith("."):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        candidates.append(entry.path)
        except OSError:
            continue
    by_name: str | None = None
    for candidate in candidates:
        if git_origin_repo(candidate) == full_name:
            return os.path.realpath(candidate)
        if by_name is None and os.path.basename(candidate) == repo_name:
            by_name = os.path.realpath(candidate)
    return by_name


def _sync_vuln_intel(tenant_id: str) -> dict:
    """Fetch NVD + CISA KEV and write them for ``tenant_id``.

    The NVD API key, when configured, comes from the ``NVD_API_KEY``
    environment variable inside ``fetch_and_write_vuln_intel``.
    """
    qdrant_client = None
    try:
        from backend.config import get_config
        from backend.storage.qdrant_client import QdrantStorageClient

        qdrant_client = QdrantStorageClient.from_config(get_config())
    except SERVICE_BOUNDARY_ERRORS as exc:
        logger.warning(
            "Qdrant unavailable during vuln sync; skipping vector indexing: %s", exc
        )
    return fetch_and_write_vuln_intel(
        _default_neo4j_client(), tenant_id=tenant_id, qdrant_client=qdrant_client
    )


async def _fetch_github_app_code_file(
    request: Request,
    _get_supabase: Any,
    config: Any,
    tenant_id: str,
    repo_key: str,
    path: str,
) -> str | None:
    """Fetch a cited code file at its pinned ``source_commit`` for GitHub App repos."""
    if not repo_key or not _get_supabase:
        return None
    sb = _get_supabase()
    if not sb:
        return None
    from backend.config import get_config
    from backend.ingestion.code_graph import read_index_meta
    from backend.services import github_app_client as gh_client
    from backend.services import github_app_store as gh_store

    meta = await asyncio.to_thread(
        read_index_meta, _default_neo4j_client(), tenant_id, repo_key=repo_key
    )
    if not meta or meta.get("kind") != "github_app":
        return None
    repo_row = await asyncio.to_thread(gh_store.get_repo, sb, tenant_id, repo_key)
    if not repo_row:
        return None
    ref = meta.get("source_commit") or repo_row.get("default_branch") or "main"
    redis = getattr(getattr(request, "app", None), "state", None)
    redis_client = getattr(redis, "redis", None)
    cache_key = f"ghapp:file:{tenant_id}:{repo_key}:{ref}:{path}"
    if redis_client is not None:
        cached = await redis_client.get(cache_key)
        if cached:
            return cached.decode("utf-8") if isinstance(cached, bytes) else str(cached)

    cfg = config or get_config()
    token = await gh_client.get_installation_token(
        cfg, redis_client, int(repo_row["installation_id"])
    )
    content = await gh_client.fetch_file_at_ref(
        token,
        repo_key,
        path,
        str(ref),
        max_bytes=MAX_CODE_FILE_VIEW_BYTES,
    )
    if content is not None and redis_client is not None:
        await redis_client.setex(cache_key, 300, content)
    return content


def _filter_incomplete_github_app_repos(
    sb: Any, tenant_id: str, repos: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Exclude GitHub App repos that are still indexing or failed from completed list."""
    if not sb or not repos:
        return repos
    try:
        from backend.services import github_app_store as gh_store

        gh_rows = gh_store.list_repos(sb, tenant_id)
    except SERVICE_BOUNDARY_ERRORS as exc:
        logger.debug("Skipping GitHub App status filter: %s", exc)
        return repos
    incomplete = {
        str(r.get("repo_full_name") or "")
        for r in gh_rows
        if r.get("repo_full_name") and r.get("index_status") != "indexed"
    }
    if not incomplete:
        return repos
    return [r for r in repos if str(r.get("repo_key") or "") not in incomplete]


def _register_code_intel_ingest_routes(app_router: Any, infra_dep: Any, ingest_limit: Any) -> Any:
    """Register server-side code graph ingest, update, and webhook endpoints."""

    @app_router.post("/api/v1/code/ingest")
    @ingest_limit
    async def ingest_code_graph(
        request: Request,
        payload: CodeIngestRequest,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Parse a repo into the code graph for this tenant."""
        resolved = _validate_repo_path(payload.repo_path)
        try:
            counts = await asyncio.to_thread(
                write_repo_code_graph, resolved, tenant_id=tenant_id
            )
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to index code graph"
            ) from e
        return {"status": "ok", "repo_path": resolved, **counts}

    @app_router.post("/api/v1/code/update")
    @ingest_limit
    async def update_code_graph(
        request: Request,
        payload: CodeIngestRequest,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Incrementally refresh a previously indexed repo.

        Diffs the index stamp's commit against the checkout and
        re-parses only the changed files (falling back to a full
        re-parse when the incremental inputs are unavailable — see
        ``code_graph.update_repo_code_graph``). The response carries
        ``mode`` ("incremental" / "full") and the change counts.
        """
        resolved = _validate_repo_path(payload.repo_path)
        try:
            counts = await asyncio.to_thread(
                update_repo_code_graph, resolved, tenant_id=tenant_id
            )
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to update code graph"
            ) from e
        return {"status": "ok", "repo_path": resolved, **counts}

def _register_code_intel_webhook_route(app_router: Any) -> Any:
    """Register GitHub push webhook endpoint for incremental code-graph updates."""

    @app_router.post("/api/v1/code/github-webhook")
    async def github_push_webhook(request: Request) -> Any:
        """Trigger a code-graph update on a GitHub push.

        Thin by design: verify, resolve, sync, delegate. The
        signature is checked with HMAC-SHA256 against
        ``GITHUB_WEBHOOK_SECRET`` when that env var is configured
        (invalid signatures are rejected with 401); when no secret
        is configured the payload is accepted with a warning logged
        — deployments that expose this route publicly must set the
        secret. Resolution: the pushed repo is matched to a local
        checkout under the code roots (by origin remote slug, then
        by directory name); a push with no matching checkout is
        answered 202 with ``status: "unresolved"`` and changes
        nothing (the webhook never clones — it holds no credentials
        for the repo host).

        Before updating, the checkout is synced toward the pushed
        commit with a fast-forward-only pull (see
        ``code_graph.git_pull_ff_only``): it runs only on a clean
        working tree and never discards local changes; the response
        carries the outcome as ``pull: {"pulled", "head", "reason"}``
        either way. The tenant(s) to update come from the index
        metadata stamped for that checkout at ingestion time — there
        is no separate repo ↔ tenant registry to consult. A checkout
        that resolves but was never indexed is fully indexed on this
        first push, under the ``default`` tenant (the tenant the
        query layer defaults to), and the response says so with
        ``status: "indexed"``.
        """
        payload_bytes = await request.body()
        secret = os.environ.get("GITHUB_WEBHOOK_SECRET")
        if not secret:
            raise HTTPException(
                status_code=503,
                detail="GitHub webhook secret is not configured",
            )
        signature = request.headers.get("x-hub-signature-256") or ""
        expected = (
            "sha256="
            + hmac.new(
                secret.encode("utf-8"), payload_bytes, hashlib.sha256
            ).hexdigest()
        )
        if not hmac.compare_digest(signature, expected):
            raise HTTPException(status_code=401, detail="Invalid webhook signature")
        event = request.headers.get("x-github-event")
        if event != "push":
            return {"status": "ignored", "event": event}
        try:
            payload = json.loads(payload_bytes)
        except (ValueError, UnicodeDecodeError) as e:
            raise HTTPException(status_code=400, detail="Invalid JSON payload") from e
        repository = payload.get("repository") or {}
        full_name = repository.get("full_name")
        if not full_name:
            raise HTTPException(
                status_code=400, detail="Payload has no repository.full_name"
            )
        checkout = _resolve_webhook_checkout(str(full_name))
        if checkout is None:
            return JSONResponse(
                status_code=202,
                content={
                    "status": "unresolved",
                    "repo": full_name,
                    "reason": "no local checkout under the code roots",
                },
            )
        after = payload.get("after")
        safe_after: str | None = None
        if after:
            import re as _re

            if not _re.fullmatch(r"[0-9a-fA-F]{40}", str(after)):
                raise HTTPException(status_code=400, detail="Invalid 'after' commit SHA")
            safe_after = str(after)
        pull = await asyncio.to_thread(
            git_pull_ff_only, checkout, safe_after
        )
        client = _default_neo4j_client()
        metas = await asyncio.to_thread(find_index_meta_for_root, client, checkout)
        tenants = sorted({m["tenant_id"] for m in metas if m.get("tenant_id")})
        if not tenants:
            # First push for a known checkout: index it in full so
            # later pushes take the incremental path.
            try:
                counts = await asyncio.to_thread(
                    write_repo_code_graph,
                    checkout,
                    tenant_id="default",
                    client=client,
                )
            except SERVICE_BOUNDARY_ERRORS as e:
                sentry_sdk.capture_exception(e)
                return JSONResponse(
                    status_code=202,
                    content={
                        "status": "unresolved",
                        "repo": full_name,
                        "reason": "checkout could not be indexed",
                        "pull": pull,
                    },
                )
            return {
                "status": "indexed",
                "repo": full_name,
                "after": after,
                "pull": pull,
                "indexed": {
                    "tenant_id": "default",
                    "repo_key": derive_repo_key(checkout),
                    **counts,
                },
            }
        updates: dict[str, Any] = {}
        for tenant_id in tenants:
            try:
                updates[tenant_id] = await asyncio.to_thread(
                    update_repo_code_graph,
                    checkout,
                    tenant_id=tenant_id,
                    client=client,
                )
            except SERVICE_BOUNDARY_ERRORS as e:
                sentry_sdk.capture_exception(e)
                updates[tenant_id] = {"error": "update failed"}
        return {
            "status": "ok",
            "repo": full_name,
            "after": after,
            "pull": pull,
            "updates": updates,
        }

def _register_code_intel_client_ingest_routes(app_router: Any, infra_dep: Any, ingest_limit: Any) -> Any:
    """Register client-parsed graph and SCIP upload endpoints."""

    @app_router.post("/api/v1/code/ingest-graph")
    @ingest_limit
    async def ingest_parsed_code_graph(
        request: Request,
        payload: CodeIngestGraphRequest,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Persist a client-parsed code graph (CLI ``xray index --local``).

        The client parses a repo the server cannot read; node/edge
        labels are whitelist-validated in ``code_graph`` and every
        write is parameterized and tenant-scoped, exactly like the
        server-side ingest path.
        """
        if (
            len(payload.nodes) > MAX_INGEST_NODES
            or len(payload.edges) > MAX_INGEST_EDGES
        ):
            raise HTTPException(status_code=413, detail="Code graph payload too large")
        try:
            counts = await asyncio.to_thread(_write_parsed_graph, payload, tenant_id)
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to ingest code graph"
            ) from e
        return {"status": "ok", "repo_name": payload.repo_name, **counts}

    @app_router.post("/api/v1/code/ingest-scip")
    @ingest_limit
    async def ingest_scip_graph(
        request: Request,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Persist a SCIP index (``scip print --json`` output).

        The payload is the parsed JSON document (``documents[]`` with
        occurrences/symbols); parsing is stdlib-only in
        ``backend.ingestion.scip_ingest`` and persistence reuses the
        same tenant-scoped, whitelist-validated code-graph writer as
        the other ingest paths. Graphs exceeding the ingest node/edge
        bounds are rejected with 413.

        The body is read manually (instead of FastAPI's parsed-body
        injection) so a ``Content-Encoding: gzip`` request — the CLI
        gzips SCIP uploads, which are large — can be decompressed
        before validation. Plain JSON bodies are accepted unchanged.
        """
        raw_body = await request.body()
        if request.headers.get("content-encoding") == "gzip":
            import zlib as _zlib

            _max_uncompressed = 50 * 1024 * 1024  # 50 MB hard cap against gzip bombs
            try:
                decompressor = _zlib.decompressobj(16 + _zlib.MAX_WBITS)
                raw_body = decompressor.decompress(raw_body, _max_uncompressed + 1)
                if len(raw_body) > _max_uncompressed or decompressor.unconsumed_tail:
                    raise HTTPException(
                        status_code=413,
                        detail="Decompressed SCIP payload exceeds 50 MB limit",
                    )
            except HTTPException:
                raise
            except (OSError, _zlib.error) as e:
                raise HTTPException(
                    status_code=400, detail="Invalid gzip request body"
                ) from e
        try:
            payload = ScipIngestRequest.model_validate_json(raw_body)
        except ValidationError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        documents = payload.scip.get("documents")
        if not isinstance(documents, list):
            raise HTTPException(
                status_code=400, detail="SCIP payload must contain a documents list"
            )
        raw_items = sum(
            len(doc.get("occurrences") or []) + len(doc.get("symbols") or [])
            for doc in documents
            if isinstance(doc, dict)
        )
        if raw_items > MAX_INGEST_NODES + MAX_INGEST_EDGES:
            raise HTTPException(status_code=413, detail="SCIP payload too large")
        try:
            counts = await asyncio.to_thread(_write_scip, payload, tenant_id)
        except ValueError as e:
            raise HTTPException(status_code=413, detail="SCIP payload too large") from e
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to ingest SCIP index"
            ) from e
        return {"status": "ok", **counts}

def _register_code_intel_query_routes(
    app_router: Any, infra_dep: Any, _get_supabase: Any, config: Any
) -> Any:
    """Register indexed repo, file, overview, symbol, and impact read endpoints."""

    @app_router.get("/api/v1/code/repos")
    async def get_indexed_repos(tenant_id: str = Depends(infra_dep)) -> Any:
        """List all indexed repositories for this tenant with counts and freshness."""
        try:
            repos = await asyncio.to_thread(list_indexed_repos, tenant_id=tenant_id)
            sb = _get_supabase() if _get_supabase else None
            if sb:
                repos = await asyncio.to_thread(
                    _filter_incomplete_github_app_repos, sb, tenant_id, repos
                )
            return {"repos": repos}
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to list indexed repos"
            ) from e

    @app_router.get("/api/v1/code/files")
    async def get_code_files(
        repo_key: str | None = None,
        q: str | None = None,
        limit: int = 50,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """List indexed code files for this tenant (Code Mode picker).

        Queries ``:CodeFile`` nodes with parameterized Cypher only:
        tenant + optional ``repo_key`` scoping, and an optional
        case-insensitive ``q`` substring over path/name.
        """
        try:
            files = await asyncio.to_thread(
                list_code_files,
                tenant_id=tenant_id,
                repo_key=repo_key,
                q=q,
                limit=limit,
            )
            return {"files": files}
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to list code files"
            ) from e

    @app_router.get("/api/v1/code/overview")
    async def get_code_overview(
        repo: str | None = None, tenant_id: str = Depends(infra_dep)
    ) -> Any:
        """Node/edge counts plus the most-connected symbols.

        ``repo`` (a repo key) scopes the overview to one indexed
        repo when the tenant has several.
        """
        try:
            return await asyncio.to_thread(
                repo_overview, tenant_id=tenant_id, repo=repo
            )
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to load code overview"
            ) from e

    @app_router.get("/api/v1/code/symbol")
    async def get_code_symbol(
        name: str = "",
        repo: str | None = None,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Look up a code symbol by qualified or simple name."""
        try:
            return await asyncio.to_thread(
                symbol_lookup, name, tenant_id=tenant_id, repo=repo
            )
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to look up symbol"
            ) from e

    @app_router.get("/api/v1/code/impact")
    async def get_code_impact(
        symbol: str = "",
        max_depth: int = 3,
        repo: str | None = None,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Reverse-dependency impact tree for a symbol."""
        try:
            return await asyncio.to_thread(
                impact_analysis,
                symbol,
                tenant_id=tenant_id,
                max_depth=max_depth,
                repo=repo,
            )
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to run impact analysis"
            ) from e

def _register_code_intel_file_route(app_router: Any, infra_dep: Any, _get_supabase: Any, config: Any) -> Any:
    """Register indexed code-file citation viewer endpoint."""

    @app_router.get("/api/v1/code/file")
    async def get_code_file(
        request: Request,
        path: str = "",
        repo_key: str | None = None,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Serve one indexed code file's content for citation viewing.

        ``path`` is the repo-relative path carried by line-anchored
        code citations (``file://<path>#L<start>-L<end>``). A file is
        served only when the tenant's own code graph holds a CodeFile
        node for it — this endpoint never acts as a general file
        reader — and only from inside the allowed roots, resolved
        through the same scandir discipline as document serving, or
        on-demand at the pinned ``source_commit`` when indexed via the
        GitHub App.

        The response labels what was served via ``source`` (``file``
        for full on-disk content, ``github_app`` for pinned-SHA fetch)
        and reports the 1-based line range the content covers, so the
        viewer can number lines truthfully for any future excerpt
        source.
        """
        if not path or "\x00" in path:
            raise HTTPException(status_code=400, detail="path required")
        if _is_code_file_traversal(path):
            raise HTTPException(status_code=403, detail="Path traversal is forbidden")
        try:
            if repo_key is not None:
                indexed = await asyncio.to_thread(
                    indexed_file, path, tenant_id=tenant_id, repo_key=repo_key
                )
            else:
                indexed = await asyncio.to_thread(
                    indexed_file, path, tenant_id=tenant_id
                )
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to look up code file"
            ) from e
        if indexed is None:
            if repo_key:
                from backend.services.repo_files import RepoFileError, read_repo_file

                redis_obj = getattr(getattr(request, "app", None), "state", None)
                redis_client = getattr(redis_obj, "redis", None)
                try:
                    file_res = await read_repo_file(
                        tenant_id,
                        repo_key,
                        path,
                        max_chars=None,
                        neo4j_client=_default_neo4j_client(),
                        supabase=_get_supabase() if _get_supabase else None,
                        redis_client=redis_client,
                        config=config,
                    )
                    lines = file_res["content"].splitlines()
                    return {
                        "path": path,
                        "source": file_res["source"],
                        "language": None,
                        "content": file_res["content"],
                        "start_line": 1,
                        "end_line": len(lines),
                        "line_count": len(lines),
                    }
                except RepoFileError as exc:
                    raise HTTPException(
                        status_code=exc.status_code, detail=exc.detail
                    ) from exc
            raise HTTPException(status_code=404, detail="Code file not indexed")
        resolved = await asyncio.to_thread(_resolve_code_file_on_disk, path)
        if resolved is not None:
            content = await asyncio.to_thread(_read_code_file_text, resolved)
            source_kind = "file"
        else:
            effective_key = repo_key or indexed.get("repo_key") or ""
            try:
                fetched = await _fetch_github_app_code_file(
                    request, _get_supabase, config, tenant_id, effective_key, path
                )
            except Exception as e:
                sentry_sdk.capture_exception(e)
                raise HTTPException(
                    status_code=404, detail="Code file unavailable from GitHub"
                ) from e
            if fetched is None:
                raise HTTPException(
                    status_code=404, detail="Code file not found on server"
                )
            content = fetched
            source_kind = "github_app"
        lines = content.splitlines()
        return {
            "path": path,
            "source": source_kind,
            "language": indexed.get("language"),
            "content": content,
            "start_line": 1,
            "end_line": len(lines),
            "line_count": len(lines),
        }

def register_code_intel_routes(
    app_router: Any,
    get_tenant_id: Any,
    _get_supabase: Any=None,
    config: Any=None,
    verify_infrastructure_access: Any=None,
    limiter: Any=None,
) -> None:
    """Register Repo X-Ray and Vuln Intel routes."""
    infra_dep = verify_infrastructure_access or get_tenant_id
    ingest_limit = (
        limiter.limit(getattr(config, "rate_limit_ingest", "20/minute"))
        if limiter is not None
        else (lambda fn: fn)
    )

    _register_code_intel_ingest_routes(app_router, infra_dep, ingest_limit)
    _register_code_intel_webhook_route(app_router)
    _register_code_intel_client_ingest_routes(app_router, infra_dep, ingest_limit)
    _register_code_intel_query_routes(app_router, infra_dep, _get_supabase, config)
    _register_code_intel_file_route(app_router, infra_dep, _get_supabase, config)

    from backend.routes.vuln_intel_routes import register_vuln_intel_routes

    register_vuln_intel_routes(app_router, infra_dep, ingest_limit, _get_supabase)
