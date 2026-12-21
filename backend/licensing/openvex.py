"""Fail-closed OpenVEX JSON and deterministic PR Blast-Radius Markdown builders.

Provenance invariant (ADR-0007 / ADR-0008):
- Never emit OpenVEX ``not_affected`` unless ``resolution == "scip"`` and
  ``reachable is False``.
- Heuristic misses emit ``under_investigation`` so downstream compliance tools
  never mistake an unresolved dynamic call for a proven non-reachable CVE.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

OPENVEX_CONTEXT = "https://openvex.dev/ns/v0.2.0"


def build_openvex_document(
    *,
    repo_name: str,
    findings: list[dict[str, Any]],
    author: str = "Veraxi Reachability Engine",
) -> dict[str, Any]:
    """Build a schema-compliant OpenVEX v0.2.0 document from reachability findings."""
    timestamp = datetime.now(UTC).isoformat()
    statements: list[dict[str, Any]] = []

    for item in findings:
        cve_id = str(item.get("cve_id") or item.get("id") or "UNKNOWN")
        purl = str(item.get("purl") or item.get("package") or "")
        reachable = bool(item.get("reachable", False))
        resolution = str(item.get("resolution") or "heuristic").lower()

        if reachable:
            status = "affected"
            stmt: dict[str, Any] = {
                "vulnerability": {"name": cve_id},
                "products": [{"@id": purl}] if purl else [],
                "status": status,
                "action_statement": (
                    f"Upgrade {purl or 'dependency'}: reachable via {resolution} call graph."
                ),
            }
        elif resolution == "scip":
            stmt = {
                "vulnerability": {"name": cve_id},
                "products": [{"@id": purl}] if purl else [],
                "status": "not_affected",
                "justification": "vulnerable_code_not_in_execute_path",
                "impact_statement": (
                    "Compiler-grade SCIP call-graph analysis found no path from "
                    "repository entrypoints to the vulnerable symbol."
                ),
            }
        else:
            stmt = {
                "vulnerability": {"name": cve_id},
                "products": [{"@id": purl}] if purl else [],
                "status": "under_investigation",
                "status_notes": (
                    f"Heuristic resolver ({resolution}) found no call edge; "
                    "re-run with SCIP for high-confidence not_affected attestation."
                ),
            }
        statements.append(stmt)

    return {
        "@context": OPENVEX_CONTEXT,
        "@id": f"https://veraxi.me/vex/{repo_name}/{timestamp}",
        "author": author,
        "timestamp": timestamp,
        "version": 1,
        "statements": statements,
    }


def render_pr_blast_radius_markdown(
    *,
    repo_name: str,
    impacted: list[dict[str, Any]],
    reachable_cves: list[dict[str, Any]],
    total_cves: int,
) -> str:
    """Render a deterministic, zero-noise GitHub PR comment."""
    lines = [
        f"## Veraxi Code Graph & Reachability — `{repo_name}`",
        "",
        "### Blast Radius",
    ]
    if not impacted:
        lines.append("- No transitive callers impacted in this diff.")
    else:
        lines.append("| Modified Symbol | File | Callers | Provenance |")
        lines.append("| --- | --- | ---: | --- |")
        for row in impacted:
            lines.append(
                f"| `{row['symbol']}` | `{row['file_path']}` | "
                f"{row['caller_count']} | `{row.get('resolution', 'ast')}` |"
            )

    lines.extend(["", "### Reachable Security Gate"])
    suppressed = max(0, total_cves - len(reachable_cves))
    lines.append(
        f"- **{len(reachable_cves)} reachable** out of {total_cves} total CVEs "
        f"({suppressed} unreachable/unverified filtered)."
    )
    for cve in reachable_cves:
        lines.append(
            f"  - **{cve.get('cve_id')}** (`{cve.get('package', 'unknown')}`, "
            f"EPSS={cve.get('epss', 'n/a')}, KEV={cve.get('kev', False)})"
        )

    lines.extend(["", "*Powered by [Veraxi](https://veraxi.me) — Deterministic SCIP & AST Code Graph*"])
    return "\n".join(lines)
