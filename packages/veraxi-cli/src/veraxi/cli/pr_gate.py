"""Zero-Docker PR Blast-Radius Gate runner for GitHub Actions & local CI.

Runs 100% on the customer's GitHub Actions runner ($0 COGS):
1. Incrementally indexes the repo into ``.veraxi/graph.db`` (SQLite WAL).
2. Computes transitive blast radius for symbols changed vs ``base_ref``.
3. Renders a deterministic, zero-noise Markdown PR comment.
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path
from typing import Any

from .license_cmd import license_status
from .local_graph_store import LocalGraphStore

COMMENT_MARKER = "<!-- veraxi-pr-gate -->"


def render_pr_comment(repo_name: str, blast: dict[str, Any]) -> str:
    """Render deterministic PR blast-radius Markdown with an idempotent marker."""
    impacted = blast.get("impacted", [])
    changed_files = blast.get("changed_files", [])
    lines = [
        COMMENT_MARKER,
        f"## Veraxi Code Graph Blast Radius — `{repo_name}`",
        "",
        f"- **Changed code files:** {len(changed_files)}",
        f"- **Symbols with transitive callers:** {len(impacted)}",
        "",
    ]
    if not impacted:
        lines.append("No transitive callers impacted in this diff.")
    else:
        lines.append("| Modified Symbol | File | Transitive Callers | Provenance |")
        lines.append("| --- | --- | ---: | --- |")
        for row in impacted[:25]:
            lines.append(
                f"| `{row['symbol']}` | `{row['file_path']}` | "
                f"{row['caller_count']} | `{row.get('resolution', 'ast')}` |"
            )
    lines.extend(
        [
            "",
            "*Powered by [Veraxi](https://veraxi.me) — Zero-Docker SCIP & AST Code Graph*",
        ]
    )
    return "\n".join(lines)


def run_pr_gate(
    repo_path: str = ".",
    *,
    base_ref: str = "HEAD",
    scip_json: str | None = None,
    output_md: str | None = None,
    repo_name: str | None = None,
    repo_private: bool = False,
    require_license: bool = False,
) -> dict[str, Any]:
    """Run local SQLite indexing + diff blast-radius and render PR Markdown."""
    enforce_license = require_license or (
        os.environ.get("VERAXI_REQUIRE_LICENSE_ON_PRIVATE", "").lower() == "true"
    )
    if repo_private and enforce_license:
        status = license_status()
        if not status.get("active"):
            reason = status.get("reason", "invalid_license")
            raise PermissionError(
                f"Veraxi Pro/Team license required for private repository PR gate ({reason})."
            )

    root = Path(repo_path).resolve()
    store = LocalGraphStore(root)
    index_stats = store.index_repo()
    if scip_json and Path(scip_json).is_file():
        store.import_scip_json(scip_json)

    blast = store.diff_blast_radius(base_ref=base_ref)
    name = repo_name or root.name
    markdown = render_pr_comment(name, blast)
    if output_md:
        Path(output_md).write_text(markdown, encoding="utf-8")

    return {
        "repo_name": name,
        "index_stats": index_stats,
        "blast": blast,
        "markdown": markdown,
    }


def _github_headers(github_token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "veraxi-pr-gate",
    }


def _find_existing_comment_id(
    repo_full_name: str, pr_number: int, github_token: str
) -> int | None:
    """Return the comment ID of an existing Veraxi PR gate comment, if any."""
    list_url = (
        f"https://api.github.com/repos/{repo_full_name}/issues/{pr_number}"
        "/comments?per_page=100"
    )
    req = urllib.request.Request(
        list_url, headers=_github_headers(github_token), method="GET"
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        comments = json.loads(resp.read().decode("utf-8"))
    if not isinstance(comments, list):
        return None
    for comment in comments:
        if isinstance(comment, dict) and COMMENT_MARKER in str(comment.get("body", "")):
            cid = comment.get("id")
            if isinstance(cid, int):
                return cid
    return None


def post_github_pr_comment(
    *,
    repo_full_name: str,
    pr_number: int,
    body: str,
    github_token: str,
) -> int:
    """Create or update the PR gate comment idempotently using GitHub REST API."""
    existing_id = _find_existing_comment_id(repo_full_name, pr_number, github_token)
    if existing_id is not None:
        url = f"https://api.github.com/repos/{repo_full_name}/issues/comments/{existing_id}"
        method = "PATCH"
    else:
        url = f"https://api.github.com/repos/{repo_full_name}/issues/{pr_number}/comments"
        method = "POST"

    data = json.dumps({"body": body}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers=_github_headers(github_token),
        method=method,
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return int(resp.status)
