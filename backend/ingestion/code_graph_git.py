"""Git repository probes for code-graph identity, freshness, and fast-forward sync."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any


def _run_git(root: str | Path, args: list[str]) -> str | None:
    """Run ``git -C <root> <args>``; return stdout, or None on any failure."""
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def git_head_sha(root: str | Path) -> str | None:
    """The HEAD commit SHA of the checkout at ``root``, or None.

    None when ``root`` is not inside a git work tree, git is missing,
    or the repo has no commits yet — callers must treat the commit as
    unknown rather than guess.
    """
    out = _run_git(root, ["rev-parse", "HEAD"])
    if out is None:
        return None
    sha = out.strip()
    return sha or None


def git_origin_repo(root: str | Path) -> str | None:
    """The ``owner/repo`` slug of the checkout's origin remote, or None."""
    out = _run_git(root, ["remote", "get-url", "origin"])
    if out is None:
        return None
    url = out.strip().rstrip("/").removesuffix(".git")
    parts = [p for p in re.split(r"[/:]", url) if p]
    if len(parts) < 2:
        return None
    return f"{parts[-2]}/{parts[-1]}"


def derive_repo_key(root: str | Path) -> str:
    """Stable identity of the repo at ``root`` within a tenant's graph.

    The git origin slug (``owner/repo``) when the checkout has an
    origin remote — two checkouts of the same repo ARE the same repo
    and share a key. Otherwise the checkout's absolute real path,
    the same identifier the index stamp records as ``repo_root``:
    stable for a given checkout on a given machine. Upload and SCIP
    graphs have no checkout to derive from; their keys come from the
    payload instead (see :func:`write_parsed_code_graph` and
    ``scip_ingest.write_scip_graph``).
    """
    slug = git_origin_repo(root)
    if slug:
        return slug
    return str(Path(os.path.realpath(root)))


def git_pull_ff_only(root: str | Path, after_sha: str | None) -> dict[str, Any]:
    """Attempt a safe fast-forward of the checkout at ``root``.

    Used by the GitHub push webhook to sync a local checkout to the
    pushed commit before updating its graph. Returns a disclosure
    dict ``{"pulled": bool, "head": str | None, "reason": str | None}``
    where ``head`` is the checkout's HEAD after the attempt (its
    previous HEAD when the pull was skipped).

    Safety contract — the pull happens only when ALL of these hold:
    the push names a target commit different from HEAD, the working
    tree is completely clean (``git status --porcelain`` empty,
    untracked files included), the target is fetchable from origin,
    and the move is a fast-forward (``git merge --ff-only``). Any
    failure skips the pull and leaves the checkout exactly as it
    was: nothing is ever reset, and local changes are never
    discarded.
    """
    head = git_head_sha(root)
    if head is None:
        return {"pulled": False, "head": None, "reason": "not a git checkout"}
    if not after_sha or set(after_sha) == {"0"}:
        # No target (or a branch-deletion push, whose after is all
        # zeroes): nothing to move to.
        return {"pulled": False, "head": head, "reason": "push carries no target commit"}
    if after_sha == head:
        return {"pulled": False, "head": head, "reason": "already at the pushed commit"}
    status = _run_git(root, ["status", "--porcelain"])
    if status is None:
        return {"pulled": False, "head": head, "reason": "git status failed"}
    if status.strip():
        return {"pulled": False, "head": head, "reason": "working tree is dirty"}
    if _run_git(root, ["fetch", "origin"]) is None:
        return {"pulled": False, "head": head, "reason": "git fetch failed"}
    if _run_git(root, ["cat-file", "-e", f"{after_sha}^{{commit}}"]) is None:
        return {
            "pulled": False,
            "head": head,
            "reason": "pushed commit is not fetchable from origin",
        }
    if _run_git(root, ["merge", "--ff-only", after_sha]) is None:
        return {"pulled": False, "head": head, "reason": "not a fast-forward"}
    return {"pulled": True, "head": after_sha, "reason": None}


def _parse_name_status_z(out: str) -> set[str]:
    """Paths from ``git diff --name-status -z`` output (renames give both)."""
    paths: set[str] = set()
    fields = out.split("\0")
    i = 0
    while i < len(fields):
        status = fields[i]
        i += 1
        if not status:
            continue
        if status[0] in ("R", "C"):
            # Rename/copy: old path then new path follow as fields.
            if i + 1 < len(fields):
                paths.add(fields[i])
                paths.add(fields[i + 1])
            i += 2
        elif i < len(fields):
            paths.add(fields[i])
            i += 1
    return paths


def _parse_porcelain_z(out: str) -> set[str]:
    """Paths from ``git status --porcelain -z`` output (renames give both)."""
    paths: set[str] = set()
    fields = out.split("\0")
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        status = entry[:2]
        paths.add(entry[3:])
        # In -z mode a rename/copy source path follows as its own field.
        if ("R" in status or "C" in status) and i < len(fields):
            paths.add(fields[i])
            i += 1
    return paths


def git_changed_paths(root: str | Path, since_sha: str) -> set[str] | None:
    """Repo-relative paths changed between ``since_sha`` and the work tree.

    Union of the committed diff ``since_sha..HEAD`` (renames contribute
    both paths) and every path ``git status`` reports — staged,
    unstaged, deleted and untracked — all relative to ``root`` (which
    may be a subdirectory of the checkout). Returns None when the
    change set cannot be determined (not a git repo, ``since_sha``
    unknown to this repo's history, git failure): callers must fall
    back to a full re-parse rather than trust a partial answer.
    """
    if not since_sha:
        return None
    if _run_git(root, ["cat-file", "-e", f"{since_sha}^{{commit}}"]) is None:
        return None
    diff = _run_git(
        root, ["diff", "--name-status", "-M", "-z", "--relative", f"{since_sha}..HEAD"]
    )
    if diff is None:
        return None
    status = _run_git(
        root, ["status", "--porcelain=v1", "-z", "--untracked-files=all"]
    )
    if status is None:
        return None
    return _parse_name_status_z(diff) | _parse_porcelain_z(status)


