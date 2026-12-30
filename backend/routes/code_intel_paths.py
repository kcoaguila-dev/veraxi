"""Fail-closed repository and code-file path validation (os.scandir-based)."""

import os

from fastapi import HTTPException


def _allowed_roots() -> list[str]:
    """Directories a repo_path may live under (files.py roots + env)."""
    from backend.config import get_config

    roots: list[str] = ["/app/data"]
    if not get_config().is_enterprise:
        roots.insert(0, os.getcwd())
    custom_dir = os.environ.get("DOCUMENTS_DIR")
    if custom_dir:
        roots.append(custom_dir)
    extra = os.environ.get("VERAXI_CODE_ROOTS")
    if extra:
        roots.extend(p for p in extra.split(os.pathsep) if p)
    canonical: list[str] = []
    for root in roots:
        real = os.path.realpath(root)
        if os.path.isdir(real) and real not in canonical:
            canonical.append(real)
    return canonical


def _is_traversal_input(raw_path: str) -> bool:
    lowered = raw_path.lower()
    if "%2f" in lowered or "%5c" in lowered:
        return True
    parts = raw_path.replace("\\", "/").split("/")
    return ".." in parts


def _relative_segments_under_root(raw_path: str, root: str) -> list[str] | None:
    """Return clean segment names if raw_path lexically targets inside root."""
    normalized = (
        os.path.normpath(raw_path)
        if os.path.isabs(raw_path)
        else os.path.normpath(os.path.join(os.getcwd(), raw_path))
    )
    try:
        if os.path.commonpath([root, normalized]) != root:
            return None
        rel = os.path.relpath(normalized, root)
    except ValueError:
        return None
    if rel == ".":
        return []
    parts = [p for p in rel.split(os.sep) if p and p != "."]
    return None if any(p == ".." for p in parts) else parts


def _find_subdir_entry(current_dir: str, name: str) -> str | None:
    """Return the untainted scandir entry path matching name, or None."""
    try:
        with os.scandir(current_dir) as entries:
            for entry in entries:
                if entry.name == name and entry.is_dir(follow_symlinks=True):
                    return entry.path
    except OSError:
        return None
    return None


def _walk_repo_segments(root: str, parts: list[str]) -> str | None:
    """Walk segments from untainted root via os.scandir; verify confinement."""
    current = root
    for part in parts:
        next_path = _find_subdir_entry(current, part)
        if next_path is None:
            return None
        real_next = os.path.realpath(next_path)
        try:
            if os.path.commonpath([root, real_next]) != root:
                raise HTTPException(
                    status_code=403,
                    detail="Repository path is outside the allowed roots",
                )
        except ValueError as exc:
            raise HTTPException(
                status_code=403,
                detail="Repository path is outside the allowed roots",
            ) from exc
        current = real_next
    return current


def _validate_repo_path(raw_path: str) -> str:
    """Resolve ``raw_path`` to an existing directory inside the roots.

    Raises HTTPException 400 for malformed input, 403 for paths that
    try to escape the allowed roots, 404 for missing directories.
    """
    if not raw_path or "\x00" in raw_path:
        raise HTTPException(status_code=400, detail="repo_path required")
    if _is_traversal_input(raw_path):
        raise HTTPException(status_code=403, detail="Path traversal is forbidden")
    matched_any_root = False
    for root in _allowed_roots():
        parts = _relative_segments_under_root(raw_path, root)
        if parts is None:
            continue
        matched_any_root = True
        resolved = _walk_repo_segments(root, parts)
        if resolved is not None:
            return resolved
    if matched_any_root:
        raise HTTPException(status_code=404, detail="Repository path not found")
    raise HTTPException(
        status_code=403, detail="Repository path is outside the allowed roots"
    )


# Viewer cap for GET /api/v1/code/file: citations point at parsed
# source files (ingestion already skips files past 200 KB), so 1 MB
# leaves generous headroom while keeping a hostile or accidental
# request from streaming an unbounded body into the viewer.
MAX_CODE_FILE_VIEW_BYTES = 1_000_000

# Directories never descended into while locating an ingested repo
# under an allowed root: VCS metadata, dependency/vendor trees and
# tool caches. Hidden directories (dot-prefixed) are skipped too.
_REPO_SEARCH_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".dart_tool",
    ".mypy_cache",
    ".pytest_cache",
}
_MAX_REPO_SEARCH_DIRS = 2048
_MAX_REPO_SEARCH_DEPTH = 2


def _is_code_file_traversal(raw_path: str) -> bool:
    """True when a cited code path tries to escape the allowed roots.

    Mirrors the fail-closed semantics of ``routes/files.py`` for the
    document endpoint: null bytes, absolute paths, encoded separators
    and ``..`` segments are traversal attempts (403), never servable
    files.
    """
    if "\x00" in raw_path or os.path.isabs(raw_path):
        return True
    return _is_traversal_input(raw_path)


def _candidate_repo_dirs(root: str) -> list[str]:
    """Root itself plus subdirectories found by a bounded scandir descent.

    Repos are ingested from directories *under* the allowed roots, so
    a cited repo-relative path may live one or two levels below a
    root. Only untainted ``os.scandir`` entry paths are returned, and
    the walk is capped so a huge tree cannot make it unbounded.
    """
    candidates = [root]
    frontier = [root]
    visited = 0
    for _depth in range(_MAX_REPO_SEARCH_DEPTH):
        next_frontier: list[str] = []
        for current in frontier:
            try:
                with os.scandir(current) as entries:
                    subdirs = [
                        entry.path
                        for entry in entries
                        if entry.name not in _REPO_SEARCH_SKIP_DIRS
                        and not entry.name.startswith(".")
                        and entry.is_dir(follow_symlinks=False)
                    ]
            except OSError:
                continue
            for subdir in subdirs:
                visited += 1
                if visited > _MAX_REPO_SEARCH_DIRS:
                    return candidates
                candidates.append(subdir)
                next_frontier.append(subdir)
        frontier = next_frontier
        if not frontier:
            break
    return candidates


def _resolve_code_file_on_disk(rel_path: str) -> str | None:
    """Resolve a repo-relative code path to an on-disk file, or None.

    Every candidate repo directory is tried through the shared
    scandir resolver, so the path that reaches ``open()`` is built
    from directory entries under a server-controlled root — the
    same discipline as ``routes/files.py`` document serving.
    """
    from backend.mcp_server.handlers.tool_registry import (
        _resolve_inside_allowed_dirs,
    )

    for root in _allowed_roots():
        for candidate_dir in _candidate_repo_dirs(root):
            resolved = _resolve_inside_allowed_dirs(rel_path, [candidate_dir])
            if resolved is not None:
                return resolved
    return None


def _read_code_file_text(resolved_path: str) -> str:
    """Read a resolved code file as UTF-8 text, failing closed.

    Raises HTTPException 404 if the file vanished after resolution,
    413 past the viewer size cap, and 415 for content that is not
    UTF-8 text (a code citation never legitimately points at a
    binary file, and serving one would be garbage in the viewer).
    """
    try:
        size = os.path.getsize(resolved_path)
        with open(resolved_path, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        raise HTTPException(status_code=404, detail="Code file not found") from e
    if size > MAX_CODE_FILE_VIEW_BYTES:
        raise HTTPException(status_code=413, detail="Code file too large to view")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise HTTPException(
            status_code=415, detail="Code file is not UTF-8 text"
        ) from e


