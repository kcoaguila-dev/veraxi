"""Vulnerability Intelligence, SAST/SARIF, DAST/Recon, ATT&CK, SIEM Alerts & PR Review routes."""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

import sentry_sdk
from backend.ingestion.dependencies import extract_dependencies_from_repo
from backend.services.pr_review import ReviewRequest, run_structured_review
from backend.storage.errors import SERVICE_BOUNDARY_ERRORS
from fastapi import Depends, HTTPException, Request

logger = logging.getLogger(__name__)


def _register_vuln_sync_and_report_routes(app_router: Any, infra_dep: Any, ingest_limit: Any, _get_supabase: Any=None) -> Any:
    import backend.routes.code_intel as ci
    from backend.routes.code_intel import (
        VulnReportRequest,
    )

    @app_router.post("/api/v1/vuln/sync")
    @ingest_limit
    async def sync_vuln(request: Request, tenant_id: str = Depends(infra_dep)) -> Any:
        """Fetch the latest NVD + CISA KEV data into the graph."""
        try:
            counts = await asyncio.to_thread(ci._sync_vuln_intel, tenant_id)
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to sync vulnerability intel"
            ) from e
        synced_at = datetime.now(UTC).isoformat()
        ci._last_vuln_sync_at[tenant_id] = synced_at
        return {"status": "ok", "feed_synced_at": synced_at, **counts}

    @app_router.post("/api/v1/vuln/report")
    async def get_vuln_report(
        payload: VulnReportRequest,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Join a repo's (or an explicit list of / SBOM) dependencies to CVEs."""
        if payload.dependencies is not None:
            dependencies = payload.dependencies
        elif payload.sbom_json is not None:
            import json

            from backend.ingestion.dependencies import parse_sbom_json_text

            dependencies = parse_sbom_json_text(
                json.dumps(payload.sbom_json), source_file="sbom.json"
            )
        elif payload.repo_path:
            resolved = ci._validate_repo_path(payload.repo_path)
            dependencies = await asyncio.to_thread(
                extract_dependencies_from_repo, resolved
            )
        elif payload.repo and _get_supabase:
            sb = _get_supabase()
            if not sb:
                raise HTTPException(
                    status_code=400,
                    detail="Provide repo_path, dependencies, or sbom_json",
                )
            from backend.services import github_app_store as gh_store

            repo_row = await asyncio.to_thread(
                gh_store.get_repo, sb, tenant_id, payload.repo
            )
            if not repo_row:
                raise HTTPException(
                    status_code=404,
                    detail="GitHub App repository not found for vulnerability report",
                )
            dependencies = list(repo_row.get("dependencies_snapshot") or [])
        else:
            raise HTTPException(
                status_code=400,
                detail="Provide repo_path, dependencies, or sbom_json",
            )
        try:
            vr_kwargs: dict = {"tenant_id": tenant_id}
            if payload.include_reachability:
                vr_kwargs["include_reachability"] = True
            if payload.repo is not None:
                vr_kwargs["repo"] = payload.repo
            report = await asyncio.to_thread(
                ci.vuln_report,
                dependencies,
                **vr_kwargs,
            )
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to build vulnerability report"
            ) from e
        if payload.live_osv and not report.get("findings"):
            try:
                live_report = await asyncio.to_thread(
                    ci._live_osv_report,
                    dependencies,
                    tenant_id,
                    payload.include_reachability,
                    payload.repo,
                )
                live_report["feed_synced_at"] = ci._last_vuln_sync_at.get(tenant_id)
                return live_report
            except SERVICE_BOUNDARY_ERRORS as e:
                # Live fallback is optional: a failed OSV lookup
                # returns the (empty) graph report, not a 500.
                logger.warning("Live OSV fallback failed: %s", e)
                sentry_sdk.capture_exception(e)
        report["feed_synced_at"] = ci._last_vuln_sync_at.get(tenant_id)
        return report


def _register_vuln_ignore_and_audit_routes(app_router: Any, infra_dep: Any, ingest_limit: Any, _get_supabase: Any=None) -> Any:
    import backend.routes.code_intel as ci
    from backend.routes.code_intel import (
        AuditDiffRequest,
        VulnIgnoreRequest,
    )

    @app_router.post("/api/v1/vuln/ignore")
    async def ignore_vuln(
        payload: VulnIgnoreRequest,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Persist an audit-safe vulnerability suppression for a CVE + package."""
        try:
            result = await asyncio.to_thread(
                ci.ignore_vuln_finding,
                payload.cve_id,
                payload.package,
                payload.reason,
                note=payload.note,
                expires_at=payload.expires_at,
                tenant_id=tenant_id,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to persist vulnerability suppression"
            ) from e
        return {"status": "ok", "suppression": result}

    @app_router.post("/api/v1/vuln/audit-diff")
    async def audit_diff(
        payload: AuditDiffRequest,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Scope Neo4j reachability + SAST/secret checks to touched diff files."""
        touched_files = ci._extract_diff_paths(payload.files, payload.diff)
        try:
            return await asyncio.to_thread(
                ci.audit_diff_files,
                touched_files,
                diff=payload.diff,
                tenant_id=tenant_id,
                repo=payload.repo,
            )
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to audit diff"
            ) from e


def _register_vuln_review_and_sarif_routes(app_router: Any, infra_dep: Any, ingest_limit: Any, _get_supabase: Any=None) -> Any:
    import backend.routes.code_intel as ci
    from backend.routes.code_intel import (
        SarifIngestRequest,
    )

    @app_router.post("/api/v1/code/review")
    @ingest_limit
    async def structured_code_review(
        request: Request,
        payload: ReviewRequest,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Run structured diff/PR review with deterministic lint deduplication."""
        validated_root: str | None = None
        if payload.run_server_lint:
            if not payload.root:
                raise HTTPException(
                    status_code=400,
                    detail="root is required when run_server_lint is true",
                )
            validated_root = ci._validate_repo_path(payload.root)

        touched_files = ci._extract_diff_paths(payload.files, payload.diff)

        def _run() -> dict:
            qdrant_client = None
            if payload.persist_lint_findings:
                try:
                    from backend.config import get_config
                    from backend.storage.qdrant_client import QdrantStorageClient

                    qdrant_client = QdrantStorageClient.from_config(get_config())
                except SERVICE_BOUNDARY_ERRORS as exc:
                    logger.warning("Qdrant unavailable during review: %s", exc)
            result = run_structured_review(
                payload,
                touched_files=touched_files,
                tenant_id=tenant_id,
                validated_root=validated_root,
                neo4j_client=ci._default_neo4j_client(),
                qdrant_client=qdrant_client,
            )
            return result.model_dump()

        try:
            return await asyncio.to_thread(_run)
        except HTTPException:
            raise
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to run structured code review"
            ) from e

    @app_router.post("/api/v1/vuln/sarif")
    @ingest_limit
    async def ingest_sarif(
        request: Request,
        payload: SarifIngestRequest,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Ingest SARIF 2.1.0 SAST findings into Neo4j and Qdrant."""
        from backend.ingestion.sarif import parse_sarif_payload, write_sarif_findings

        def _ingest() -> dict:
            findings = parse_sarif_payload(payload.sarif)
            qdrant_client = None
            try:
                from backend.config import get_config
                from backend.storage.qdrant_client import QdrantStorageClient

                qdrant_client = QdrantStorageClient.from_config(get_config())
            except SERVICE_BOUNDARY_ERRORS as exc:
                logger.warning("Qdrant unavailable during SARIF ingest: %s", exc)
            return write_sarif_findings(
                ci._default_neo4j_client(),
                findings,
                tenant_id=tenant_id,
                qdrant_client=qdrant_client,
            )

        try:
            counts = await asyncio.to_thread(_ingest)
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to ingest SARIF findings"
            ) from e
        return {"status": "ok", "tenant_id": tenant_id, **counts}

def _register_vuln_recon_route(app_router: Any, infra_dep: Any, ingest_limit: Any, _get_supabase: Any=None) -> Any:
    import backend.routes.code_intel as ci
    from backend.routes.code_intel import ReconIngestRequest

    @app_router.post("/api/v1/vuln/recon")
    @ingest_limit
    async def ingest_recon(
        request: Request,
        payload: ReconIngestRequest,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Ingest Nuclei, Nmap XML, Burp XML, or Caido recon/DAST findings."""
        from backend.ingestion.recon import parse_recon_output, write_recon_findings

        def _ingest() -> dict:
            findings = parse_recon_output(payload.nuclei)
            qdrant_client = None
            try:
                from backend.config import get_config
                from backend.storage.qdrant_client import QdrantStorageClient

                qdrant_client = QdrantStorageClient.from_config(get_config())
            except SERVICE_BOUNDARY_ERRORS as exc:
                logger.warning("Qdrant unavailable during recon ingest: %s", exc)
            return write_recon_findings(
                ci._default_neo4j_client(),
                findings,
                tenant_id=tenant_id,
                qdrant_client=qdrant_client,
            )

        try:
            counts = await asyncio.to_thread(_ingest)
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to ingest recon findings"
            ) from e
        return {"status": "ok", "tenant_id": tenant_id, **counts}


def _register_vuln_attack_and_alert_routes(app_router: Any, infra_dep: Any, ingest_limit: Any, _get_supabase: Any=None) -> Any:
    import backend.routes.code_intel as ci
    from backend.routes.code_intel import (
        AlertIngestRequest,
        AttackSyncRequest,
    )

    @app_router.post("/api/v1/vuln/attack/sync")
    @ingest_limit
    async def sync_attack_intel(
        request: Request,
        payload: AttackSyncRequest | None = None,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Ingest MITRE ATT&CK (STIX 2.1) techniques, tactics, and mitigations."""
        from backend.ingestion.attack_intel import (
            fetch_attack_stix,
            parse_attack_stix_payload,
            write_attack_intel,
        )

        def _sync() -> dict:
            bundle = (
                payload.stix_json
                if payload is not None and payload.stix_json is not None
                else fetch_attack_stix()
            )
            parsed = parse_attack_stix_payload(bundle)
            qdrant_client = None
            try:
                from backend.config import get_config
                from backend.storage.qdrant_client import QdrantStorageClient

                qdrant_client = QdrantStorageClient.from_config(get_config())
            except SERVICE_BOUNDARY_ERRORS as exc:
                logger.warning("Qdrant unavailable during ATT&CK sync: %s", exc)
            return write_attack_intel(
                ci._default_neo4j_client(),
                parsed,
                tenant_id=tenant_id,
                qdrant_client=qdrant_client,
            )

        try:
            counts = await asyncio.to_thread(_sync)
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to sync MITRE ATT&CK intel"
            ) from e
        return {"status": "ok", "tenant_id": tenant_id, **counts}

    @app_router.post("/api/v1/vuln/alerts")
    @ingest_limit
    async def ingest_alerts(
        request: Request,
        payload: AlertIngestRequest,
        tenant_id: str = Depends(infra_dep),
    ) -> Any:
        """Ingest SOC/SIEM security alerts & IOCs into Neo4j and Qdrant."""
        from backend.ingestion.alerts import parse_alert_payload, write_security_alerts

        def _ingest() -> dict:
            alerts = parse_alert_payload(payload.alerts)
            qdrant_client = None
            try:
                from backend.config import get_config
                from backend.storage.qdrant_client import QdrantStorageClient

                qdrant_client = QdrantStorageClient.from_config(get_config())
            except SERVICE_BOUNDARY_ERRORS as exc:
                logger.warning("Qdrant unavailable during alert ingest: %s", exc)
            return write_security_alerts(
                ci._default_neo4j_client(),
                alerts,
                tenant_id=tenant_id,
                qdrant_client=qdrant_client,
            )

        try:
            counts = await asyncio.to_thread(_ingest)
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise HTTPException(
                status_code=500, detail="Failed to ingest security alerts"
            ) from e
        return {"status": "ok", "tenant_id": tenant_id, **counts}


def register_vuln_intel_routes(app_router: Any, infra_dep: Any, ingest_limit: Any, _get_supabase: Any=None) -> None:
    """Register routes via cohesive sub-registrars."""
    _register_vuln_sync_and_report_routes(app_router, infra_dep, ingest_limit, _get_supabase)
    _register_vuln_ignore_and_audit_routes(app_router, infra_dep, ingest_limit, _get_supabase)
    _register_vuln_review_and_sarif_routes(
        app_router, infra_dep, ingest_limit, _get_supabase
    )
    _register_vuln_recon_route(
        app_router, infra_dep, ingest_limit, _get_supabase
    )
    _register_vuln_attack_and_alert_routes(app_router, infra_dep, ingest_limit, _get_supabase)
