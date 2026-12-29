"""Architecture ratchet: ban new default values on ``tenant_id`` parameters.

Functions in ``storage/``, ``retrieval/``, ``ingestion/``, ``services/``, and
``mcp_server/`` must require an explicit ``tenant_id`` rather than failing open
to ``"default"``. The baseline below tracks existing sites so no new defaults
can be introduced while callers are migrated to explicit tenant scoping.
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
SCOPED_PACKAGES = ("storage", "retrieval", "ingestion", "services", "mcp_server")

# Non-growing legacy baseline of functions with a default value on `tenant_id`.
# Entries may only be removed as functions are migrated to explicit `tenant_id`.
LEGACY_TENANT_ID_DEFAULTS: frozenset[str] = frozenset(
    {
        "ingestion/__main__.py:run_ingestion",
        "ingestion/alerts.py:index_alert_vectors",
        "ingestion/alerts.py:write_security_alerts",
        "ingestion/attack_intel.py:index_attack_vectors",
        "ingestion/attack_intel.py:write_attack_intel",
        "ingestion/code_graph_incremental.py:update_repo_code_graph",
        "ingestion/code_graph_writer.py:write_code_graph",
        "ingestion/code_graph_writer.py:write_parsed_code_graph",
        "ingestion/code_graph_writer.py:write_repo_code_graph",
        "ingestion/code_graph_writer.py:write_repo_code_graph_with_key",
        "ingestion/dbt_lineage.py:write_dbt_graph",
        "ingestion/graph_write.py:write_to_graph",
        "ingestion/lint_findings.py:ingest_lint_findings",
        "ingestion/recon.py:index_recon_vectors",
        "ingestion/recon.py:write_recon_findings",
        "ingestion/sarif.py:index_sarif_vectors",
        "ingestion/sarif.py:write_sarif_findings",
        "ingestion/scip_ingest.py:write_scip_graph",
        "ingestion/vuln_intel.py:fetch_and_write_vuln_intel",
        "ingestion/vuln_intel.py:index_vuln_vectors",
        "ingestion/vuln_intel.py:write_vuln_records",
        "ingestion/vuln_intel.py:write_vuln_records_batch",
        "retrieval/code_queries.py:impact_analysis",
        "retrieval/code_queries.py:indexed_file",
        "retrieval/code_queries.py:list_code_files",
        "retrieval/code_queries.py:list_indexed_repos",
        "retrieval/code_queries.py:repo_overview",
        "retrieval/code_queries.py:symbol_lookup",
        "retrieval/vuln_queries.py:attach_code_reachability",
        "retrieval/vuln_queries.py:audit_diff_files",
        "retrieval/vuln_queries.py:ignore_vuln_finding",
        "retrieval/vuln_queries.py:vuln_report",
    }
)


def _find_tenant_id_defaults() -> set[str]:
    found: set[str] = set()
    for pkg in SCOPED_PACKAGES:
        for path in sorted((BACKEND_ROOT / pkg).rglob("*.py")):
            rel = path.relative_to(BACKEND_ROOT).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                args = node.args
                pos_defaults = [None] * (
                    len(args.args) - len(args.defaults)
                ) + list(args.defaults)
                for arg, default in zip(args.args, pos_defaults):
                    if arg.arg == "tenant_id" and default is not None:
                        found.add(f"{rel}:{node.name}")
                for arg, default in zip(args.kwonlyargs, args.kw_defaults):
                    if arg.arg == "tenant_id" and default is not None:
                        found.add(f"{rel}:{node.name}")
    return found


def test_no_new_tenant_id_defaults() -> None:
    """Reject any new function in core backend packages with a default tenant_id."""
    current = _find_tenant_id_defaults()
    new_offenders = sorted(current - LEGACY_TENANT_ID_DEFAULTS)
    assert not new_offenders, (
        "New default `tenant_id` parameter(s) introduced (must require explicit tenant_id): "
        + ", ".join(new_offenders)
    )


def test_legacy_tenant_id_baseline_has_no_stale_entries() -> None:
    """Keep the legacy baseline tight: remove entries as soon as they are fixed."""
    current = _find_tenant_id_defaults()
    stale = sorted(LEGACY_TENANT_ID_DEFAULTS - current)
    assert not stale, (
        "Remove fixed functions from LEGACY_TENANT_ID_DEFAULTS: " + ", ".join(stale)
    )
