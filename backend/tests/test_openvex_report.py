"""Tests for fail-closed OpenVEX generation and PR blast-radius markdown (PR 2.2/2.3)."""

from backend.licensing.openvex import (
    OPENVEX_CONTEXT,
    build_openvex_document,
    render_pr_blast_radius_markdown,
)


def test_openvex_fail_closed_provenance():
    doc = build_openvex_document(
        repo_name="acme/api",
        findings=[
            {
                "cve_id": "CVE-2026-0001",
                "purl": "pkg:pypi/requests@2.31.0",
                "reachable": True,
                "resolution": "scip",
            },
            {
                "cve_id": "CVE-2026-0002",
                "purl": "pkg:pypi/urllib3@2.0.0",
                "reachable": False,
                "resolution": "scip",
            },
            {
                "cve_id": "CVE-2026-0003",
                "purl": "pkg:pypi/jinja2@3.1.2",
                "reachable": False,
                "resolution": "heuristic",
            },
        ],
    )
    assert doc["@context"] == OPENVEX_CONTEXT
    by_cve = {s["vulnerability"]["name"]: s for s in doc["statements"]}

    assert by_cve["CVE-2026-0001"]["status"] == "affected"
    assert by_cve["CVE-2026-0002"]["status"] == "not_affected"
    assert by_cve["CVE-2026-0002"]["justification"] == "vulnerable_code_not_in_execute_path"
    # Fail-closed: heuristic miss MUST NOT claim not_affected
    assert by_cve["CVE-2026-0003"]["status"] == "under_investigation"


def test_render_pr_blast_radius_markdown():
    md = render_pr_blast_radius_markdown(
        repo_name="acme/api",
        impacted=[
            {
                "symbol": "auth.verify_token",
                "file_path": "auth/jwt.py",
                "caller_count": 7,
                "resolution": "scip",
            }
        ],
        reachable_cves=[
            {"cve_id": "CVE-2026-0001", "package": "pyjwt", "epss": 0.91, "kev": True}
        ],
        total_cves=15,
    )
    assert "`auth.verify_token`" in md
    assert "**1 reachable** out of 15 total CVEs (14 unreachable/unverified filtered)." in md
    assert "CVE-2026-0001" in md
