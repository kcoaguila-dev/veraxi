"""Repo X-Ray and Vuln Intel CLI (WP2).

HTTP primary via backend/routes/code_intel.py:
- POST /api/v1/code/ingest {repo_path}
- POST /api/v1/code/update {repo_path} (incremental refresh)
- GET  /api/v1/code/symbol?name=
- GET  /api/v1/code/impact?symbol=&max_depth=
- POST /api/v1/vuln/sync
- POST /api/v1/vuln/report {repo_path} or {dependencies}

The server validates repo_path against its allowed roots (/app or
VERAXI_CODE_ROOTS); its rejection message is surfaced verbatim by
http_client — the CLI never bypasses it.
Exit codes: 0 ok, 1 error, 2 --fail-on gate failed (vuln report).
"""

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import tomllib

_SEVERITY_RANK = {"none": 0, "low": 1, "medium": 2, "moderate": 2, "high": 3, "critical": 4}


def _print_result(data: Any, as_json: bool, render: Callable[[Any], None]) -> None:
    if as_json:
        print(json.dumps(data, indent=2))
        return
    render(data)


_LOCAL_EXTENSIONS = {".py": "python", ".dart": "dart", ".js": "javascript",
                     ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
                     ".ts": "typescript", ".tsx": "typescript"}
_LOCAL_SKIPPED_DIRS = {
    "node_modules",
    "vendor",
    ".git",
    "dist",
    "build",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".dart_tool",
    "site-packages",
}
_LOCAL_IMPORT_RE = re.compile(r"""^\s*import\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]""")


def _local_module_qn(relative_path: str) -> str:
    """Dotted module name, honouring src layouts (mirrors the backend).

    ``packages/<pkg>/src/<pkg>/cli/main.py`` -> ``<pkg>.cli.main``.
    """
    stem = relative_path.rsplit(".", 1)[0] if "." in relative_path else relative_path
    parts = [part for part in stem.replace("\\", "/").split("/") if part]
    if len(parts) >= 4 and parts[0] == "packages" and parts[2] == "src":
        parts = parts[3:]
    elif len(parts) >= 2 and parts[0] == "src":
        parts = parts[1:]
    elif len(parts) >= 3 and parts[1] == "src":
        parts = parts[2:]
    if relative_path.endswith(".py"):
        parts = [part.replace("-", "_") for part in parts]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _local_node(
    nodes: list[dict[str, Any]],
    seen: set[tuple[str, str]],
    label: str,
    name: str,
    qn: str,
    path: str,
    line: int | None,
    language: str,
    resolved: bool = True,
    end_line: int | None = None,
) -> None:
    if (label, qn) in seen:
        return
    seen.add((label, qn))
    node = {"label": label, "name": name, "qualified_name": qn, "path": path,
            "line": line, "language": language, "resolved": resolved}
    if end_line is not None:
        node["end_line"] = end_line
    nodes.append(node)


def _parse_python_locally(
    tree: ast.Module,
    module_qn: str,
    relative: str,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    seen: set[tuple[str, str]],
) -> None:
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                edges.append({"type": "IMPORTS", "source_qn": module_qn, "source_label": "CodeModule",
                              "target_qn": alias.name, "target_label": "CodeModule"})
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                edges.append({"type": "IMPORTS", "source_qn": module_qn, "source_label": "CodeModule",
                              "target_qn": node.module, "target_label": "CodeModule"})
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            qn = f"{module_qn}.{node.name}"
            _local_node(nodes, seen, "Function", node.name, qn, relative, node.lineno, "python",
                        end_line=node.end_lineno)
            edges.append({"type": "DEFINES", "source_qn": module_qn, "source_label": "CodeModule",
                          "target_qn": qn, "target_label": "Function"})
        elif isinstance(node, ast.ClassDef):
            qn = f"{module_qn}.{node.name}"
            _local_node(nodes, seen, "Class", node.name, qn, relative, node.lineno, "python",
                        end_line=node.end_lineno)
            edges.append({"type": "DEFINES", "source_qn": module_qn, "source_label": "CodeModule",
                          "target_qn": qn, "target_label": "Class"})
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    mqn = f"{qn}.{child.name}"
                    _local_node(nodes, seen, "Function", child.name, mqn, relative, child.lineno, "python",
                                end_line=child.end_lineno)
                    edges.append({"type": "DEFINES", "source_qn": qn, "source_label": "Class",
                                  "target_qn": mqn, "target_label": "Function"})


def _local_git_head(root: Path) -> str | None:
    """The HEAD commit SHA of the checkout at ``root``, or None.

    Provenance for the ingest payload: the server stamps it into the
    index metadata verbatim. None when ``root`` is not a git checkout
    — the commit is then unknown, never guessed.
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def parse_repo_locally(repo_path: str) -> dict[str, Any]:
    """Parse a local repo into an ingest-graph payload (client-side).

    The CLI distribution is standalone (no backend package), so this is
    the client-side counterpart of the backend parser: stdlib ``ast``
    for Python, import-edge-only for Dart/JS/TS. Returns
    ``{"repo_name", "nodes", "edges"}`` for POST /api/v1/code/ingest-graph.
    """
    root = Path(repo_path).resolve()
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in _LOCAL_SKIPPED_DIRS)
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            if path.is_symlink():
                continue
            relative = path.relative_to(root).as_posix()
            language = _LOCAL_EXTENSIONS.get(path.suffix.lower())
            if language is None:
                continue
            module_qn = _local_module_qn(relative)
            _local_node(nodes, seen, "CodeFile", path.name, relative, relative, 1, language)
            _local_node(nodes, seen, "CodeModule", module_qn.rsplit(".", 1)[-1], module_qn, relative, 1, language)
            edges.append({"type": "DEFINES", "source_qn": relative, "source_label": "CodeFile",
                          "target_qn": module_qn, "target_label": "CodeModule"})
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if language == "python":
                try:
                    tree = ast.parse(text, filename=relative)
                except SyntaxError:
                    continue
                _parse_python_locally(tree, module_qn, relative, nodes, edges, seen)
            else:
                for line in text.splitlines():
                    match = _LOCAL_IMPORT_RE.search(line)
                    if match:
                        edges.append({"type": "IMPORTS", "source_qn": module_qn, "source_label": "CodeModule",
                                      "target_qn": match.group(1), "target_label": "CodeModule"})
    return {
        "repo_name": root.name,
        "nodes": nodes,
        "edges": edges,
        "source_commit": _local_git_head(root),
    }


def _offline_graph_path(repo_path: str = ".", graph_file: str | None = None) -> Path:
    if graph_file:
        return Path(graph_file)
    return Path(repo_path).resolve() / ".veraxi" / "graph.json"


def _load_offline_graph(graph_file: str | None = None) -> dict[str, Any]:
    path = _offline_graph_path(".", graph_file=graph_file)
    if not path.exists():
        print(
            f"Error: offline graph not found at {path}. Run `vx xray index . --offline` first.",
            file=sys.stderr,
        )
        sys.exit(1)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Error: invalid offline graph in {path}: {exc}", file=sys.stderr)
        sys.exit(1)


def _offline_symbol_matches(
    nodes: list[dict[str, Any]], query: str, resolved_only: bool = False
) -> tuple[str | None, list[dict[str, Any]]]:
    exact = [n for n in nodes if n.get("qualified_name") == query]
    matches = exact if exact else [n for n in nodes if n.get("name") == query]
    if resolved_only:
        matches = [n for n in matches if n.get("resolved", True)]
    return ("qualified_name" if exact else ("name" if matches else None)), matches


def _offline_impact(payload: dict[str, Any], symbol: str, max_depth: int = 3) -> dict[str, Any]:
    nodes = payload.get("nodes") or []
    edges = payload.get("edges") or []
    by_qn = {n.get("qualified_name"): n for n in nodes if n.get("qualified_name")}
    _, roots = _offline_symbol_matches(nodes, symbol)
    if not roots:
        return {
            "symbol": symbol,
            "found": False,
            "roots": [],
            "max_depth": max_depth,
            "impacted": [],
            "resolution": "heuristic",
            "confidence": "low",
        }
    impact_types = {"CALLS", "IMPORTS", "INHERITS", "REFERENCES"}
    incoming: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        if edge.get("type") in impact_types:
            incoming.setdefault(edge.get("target_qn"), []).append(edge)

    root_qns = {r["qualified_name"] for r in roots if r.get("qualified_name")}
    visited = set(root_qns)
    frontier = list(root_qns)
    impacted = []
    for depth in range(1, max(1, int(max_depth)) + 1):
        next_frontier = []
        for target_qn in frontier:
            for edge in incoming.get(target_qn, ()):
                src_qn = edge.get("source_qn")
                if not src_qn or src_qn in visited:
                    continue
                visited.add(src_qn)
                next_frontier.append(src_qn)
                src_node = by_qn.get(src_qn, {})
                impacted.append(
                    {
                        "qualified_name": src_qn,
                        "name": src_node.get("name") or src_qn.rsplit(".", 1)[-1],
                        "label": src_node.get("label") or edge.get("source_label") or "",
                        "path": src_node.get("path") or "",
                        "line": src_node.get("line") or 0,
                        "depth": depth,
                        "via_edge": edge.get("type"),
                        "via_target": target_qn,
                    }
                )
        frontier = next_frontier
        if not frontier:
            break
    return {
        "symbol": symbol,
        "found": True,
        "roots": roots,
        "max_depth": max_depth,
        "impacted": impacted,
        "resolution": "heuristic",
        "confidence": "low",
    }


def run_xray_index(
    repo_path: str,
    endpoint: str | None = None,
    key: str | None = None,
    tenant: str | None = None,
    as_json: bool = False,
    local: bool = False,
    update: bool = False,
    offline: bool = False,
    graph_file: str | None = None,
) -> None:
    if offline:
        payload = parse_repo_locally(repo_path)
        out_path = _offline_graph_path(repo_path, graph_file=graph_file)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        summary = {
            "mode": "offline",
            "repo_name": payload["repo_name"],
            "graph_file": str(out_path),
            "nodes_written": len(payload["nodes"]),
            "edges_written": len(payload["edges"]),
            "source_commit": payload.get("source_commit"),
        }
        _print_result(
            summary,
            as_json,
            lambda d: print(
                f"Indexed offline {d['repo_name']}: nodes={d['nodes_written']} edges={d['edges_written']} -> {d['graph_file']}"
            ),
        )
        sys.exit(0)

    from veraxi.cli.http_client import api_request

    if update and not local:
        # Incremental refresh of an already-indexed repo: the server
        # diffs its index stamp against the checkout and re-parses
        # only the changed files (POST /api/v1/code/update).
        data = api_request("POST", "/api/v1/code/update", body={"repo_path": repo_path},
                           endpoint=endpoint, key=key, tenant=tenant, timeout=300)
        _print_result(data, as_json, lambda d: print(
            f"Updated {d.get('repo_path')}: {json.dumps({k: v for k, v in d.items() if k not in ('status', 'repo_path')})}"
        ))
        sys.exit(0)
    if update and local:
        # A local parse uploads a full graph snapshot; there is no
        # incremental upload, so --update degrades to a full re-index
        # rather than pretending otherwise.
        print(
            "Note: --update applies to server-side indexing; "
            "performing a full local re-index instead.",
            file=sys.stderr,
        )
    if local:
        # Parse on this machine and upload the graph: the server never
        # needs filesystem access to the repo.
        payload = parse_repo_locally(repo_path)
        data = api_request("POST", "/api/v1/code/ingest-graph", body=payload,
                           endpoint=endpoint, key=key, tenant=tenant, timeout=300)
        _print_result(data, as_json, lambda d: print(
            f"Indexed local {payload['repo_name']}: {json.dumps({k: v for k, v in d.items() if k not in ('status', 'repo_name')})}"
        ))
        sys.exit(0)
    data = api_request("POST", "/api/v1/code/ingest", body={"repo_path": repo_path},
                       endpoint=endpoint, key=key, tenant=tenant, timeout=300)
    _print_result(data, as_json, lambda d: print(
        f"Indexed {d.get('repo_path')}: {json.dumps({k: v for k, v in d.items() if k not in ('status', 'repo_path')})}"
    ))
    sys.exit(0)


def _derive_repo_key(repo_path: str | Path) -> str:
    """Canonical repo key for ``repo_path``, mirroring the backend's
    ``derive_repo_key`` (backend/ingestion/code_graph.py) — the CLI is
    a standalone distribution with no backend package, so the logic is
    replicated here and must be kept in step with it: the git origin
    slug ``owner/repo`` when the checkout has an origin remote,
    otherwise the checkout's resolved absolute path.
    """
    root = Path(repo_path).resolve()
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        result = None
    if result is not None and result.returncode == 0:
        url = result.stdout.strip().rstrip("/").removesuffix(".git")
        parts = [p for p in re.split(r"[/:]", url) if p]
        if len(parts) >= 2:
            return f"{parts[-2]}/{parts[-1]}"
    return str(root)


def run_xray_index_scip(
    scip_path: str,
    endpoint: str | None = None,
    key: str | None = None,
    tenant: str | None = None,
    as_json: bool = False,
    repo_key: str | None = None,
) -> None:
    """Upload a SCIP JSON index (``scip print --json`` output) to /api/v1/code/ingest-scip."""
    from veraxi.cli.http_client import api_request

    try:
        payload = json.loads(Path(scip_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Error: invalid SCIP JSON in {scip_path}: {exc}", file=sys.stderr)
        sys.exit(1)
    if not isinstance(payload, dict) or not isinstance(payload.get("documents"), list):
        print(f"Error: SCIP JSON in {scip_path} must be an object with a documents list", file=sys.stderr)
        sys.exit(1)
    body: dict[str, Any] = {"scip": payload}
    if repo_key:
        body["repo_key"] = repo_key
    data = api_request("POST", "/api/v1/code/ingest-scip", body=body,
                       endpoint=endpoint, key=key, tenant=tenant, timeout=300,
                       gzip_body=True)
    _print_result(data, as_json, lambda d: print(
        f"SCIP indexed {scip_path}: nodes={d.get('nodes_written', 0)} edges={d.get('edges_written', 0)}"
    ))
    sys.exit(0)


def _scip_tool_binary(
    name: str, env_var: str, extra_candidates: tuple[str | Path, ...] = ()
) -> str | None:
    """Resolve a SCIP tool binary: explicit env override, PATH, or fallback paths."""
    override = os.environ.get(env_var)
    if override:
        return override
    found = shutil.which(name)
    if found:
        return found
    for candidate in extra_candidates:
        if Path(candidate).is_file():
            return str(candidate)
    return None


def _detect_scip_language(repo: Path, lang: str) -> str:
    """Resolve ``auto`` language for ``--generate-scip`` from repo manifests."""
    normalized = (lang or "auto").strip().lower()
    if normalized in ("python", "dart", "typescript", "go"):
        return normalized
    if (repo / "pubspec.yaml").is_file():
        return "dart"
    if (repo / "go.mod").is_file():
        return "go"
    if (repo / "tsconfig.json").is_file() or (repo / "package.json").is_file():
        return "typescript"
    return "python"


def _repo_head_version(repo: Path) -> str | None:
    """Git HEAD SHA of ``repo`` as the SCIP project version, else None."""
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    sha = result.stdout.strip() if result.returncode == 0 else ""
    return sha or None


def _prepare_scip_index_command(repo: Path, index_path: Path, language: str) -> tuple[list[str], str]:
    """Resolve indexer binary + argv for ``language`` (python, dart, typescript, go)."""
    if language == "dart":
        if not (repo / ".dart_tool" / "package_config.json").is_file():
            print(
                "Error: Dart package config not found (.dart_tool/package_config.json). "
                "Run 'flutter pub get' or 'dart pub get' first.",
                file=sys.stderr,
            )
            sys.exit(1)
        scip_dart = _scip_tool_binary(
            "scip_dart",
            "VERAXI_SCIP_DART_BIN",
            extra_candidates=(Path.home() / ".pub-cache" / "bin" / "scip_dart",),
        )
        if not scip_dart:
            print(
                "Error: Dart SCIP generation needs `scip_dart` "
                "(dart pub global activate scip_dart) on PATH or in "
                "~/.pub-cache/bin, or VERAXI_SCIP_DART_BIN set.",
                file=sys.stderr,
            )
            sys.exit(1)
        return [scip_dart, "-o", str(index_path), str(repo)], "scip_dart"

    if language == "typescript":
        scip_ts = _scip_tool_binary("scip-typescript", "VERAXI_SCIP_TYPESCRIPT_BIN")
        if not scip_ts:
            print(
                "Error: TypeScript SCIP generation needs `scip-typescript` "
                "(npm: @sourcegraph/scip-typescript) on PATH or "
                "VERAXI_SCIP_TYPESCRIPT_BIN set.",
                file=sys.stderr,
            )
            sys.exit(1)
        cmd = [scip_ts, "index", "--output", str(index_path)]
        if not (repo / "tsconfig.json").is_file() and not (repo / "jsconfig.json").is_file():
            cmd.append("--infer-tsconfig")
        return cmd, "scip-typescript"

    if language == "go":
        scip_go = _scip_tool_binary(
            "scip-go",
            "VERAXI_SCIP_GO_BIN",
            extra_candidates=(Path.home() / "go" / "bin" / "scip-go",),
        )
        if not scip_go:
            print(
                "Error: Go SCIP generation needs `scip-go` "
                "(go install github.com/scip-code/scip-go/cmd/scip-go@latest) "
                "on PATH or in ~/go/bin, or VERAXI_SCIP_GO_BIN set.",
                file=sys.stderr,
            )
            sys.exit(1)
        return [scip_go, "--output", str(index_path)], "scip-go"

    scip_python = _scip_tool_binary("scip-python", "VERAXI_SCIP_PYTHON_BIN")
    if not scip_python:
        print(
            "Error: SCIP generation needs both `scip-python` "
            "(npm: @sourcegraph/scip-python) and the `scip` CLI "
            "(sourcegraph/scip releases) on PATH, or "
            "VERAXI_SCIP_PYTHON_BIN / VERAXI_SCIP_BIN set.",
            file=sys.stderr,
        )
        sys.exit(1)
    version = _repo_head_version(repo) or "0.0.0"
    return [
        scip_python, "index", "--cwd", str(repo),
        "--project-name", repo.name, "--project-version", version,
        "--output", str(index_path),
    ], "scip-python"


_NON_CODE_EXTENSIONS = {".md", ".mdx", ".txt", ".rst", ".adoc", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico"}
_NON_CODE_PREFIXES = ("docs/", ".github/")


def _is_non_code_path(rel_path: str) -> bool:
    """Return True when a repo-relative path is documentation or static assets."""
    normalized = rel_path.strip().replace("\\", "/").lstrip("./")
    if not normalized:
        return True
    if normalized.startswith(_NON_CODE_PREFIXES):
        return True
    suffix = Path(normalized).suffix.lower()
    return suffix in _NON_CODE_EXTENSIONS


def _git_status_paths(repo: Path) -> list[str] | None:
    """Return list of dirty/untracked paths from git status --porcelain, or None on error."""
    try:
        res = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            capture_output=True, text=True, timeout=15, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    paths = []
    for line in res.stdout.splitlines():
        if len(line) > 3:
            entry = line[3:].strip()
            if " -> " in entry:
                entry = entry.split(" -> ", 1)[1].strip()
            paths.append(entry)
    return paths


def _git_diff_paths(repo: Path, base_commit: str, head_commit: str) -> list[str] | None:
    """Return list of changed paths between base_commit and head_commit, or None on error."""
    try:
        res = subprocess.run(
            ["git", "-C", str(repo), "diff", "--name-only", base_commit, head_commit],
            capture_output=True, text=True, timeout=15, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]


def _fetch_server_source_commit(
    repo_key: str, endpoint: str | None, key: str | None, tenant: str | None
) -> str | None:
    """Fetch the indexed source_commit for repo_key from GET /api/v1/code/repos."""
    from veraxi.cli.http_client import api_request

    try:
        data = api_request(
            "GET", "/api/v1/code/repos", endpoint=endpoint, key=key, tenant=tenant, timeout=30,
        )
    except SystemExit:
        return None
    if not isinstance(data, dict):
        return None
    for item in data.get("repos") or []:
        if isinstance(item, dict) and item.get("repo_key") == repo_key:
            return item.get("source_commit") or None
    return None


def _check_incremental_scip_skip(
    repo: Path, repo_key: str, endpoint: str | None, key: str | None, tenant: str | None
) -> dict[str, Any] | None:
    """Return skip payload dict if SCIP regeneration can be skipped, else None."""
    local_head = _local_git_head(repo)
    if not local_head:
        return None
    server_commit = _fetch_server_source_commit(repo_key, endpoint, key, tenant)
    if not server_commit:
        return None
    dirty_paths = _git_status_paths(repo)
    if dirty_paths is None:
        return None
    if local_head == server_commit and not dirty_paths:
        return {"status": "skipped", "reason": "up_to_date", "commit": local_head, "repo_key": repo_key}
    changed = list(dirty_paths)
    if local_head != server_commit:
        diff_paths = _git_diff_paths(repo, server_commit, local_head)
        if diff_paths is None:
            return None
        changed.extend(diff_paths)
    if changed and all(_is_non_code_path(p) for p in changed):
        return {
            "status": "skipped",
            "reason": "non_code_changes_only",
            "commit": local_head,
            "repo_key": repo_key,
            "changed_files": changed,
        }
    return None


def run_xray_index_generate_scip(
    repo_path: str,
    endpoint: str | None = None,
    key: str | None = None,
    tenant: str | None = None,
    as_json: bool = False,
    lang: str = "auto",
    incremental: bool = False,
) -> None:
    """Generate a SCIP index locally and upload it (ADR-0007 Phase 4 / ADR-0008).

    Runs ``scip-python index`` (Python) or ``scip_dart`` (Dart) and
    ``scip print --json`` on *this* machine — the local runner / CI
    case, never the hosted backend — then uploads through the existing
    ``--scip`` path (:func:`run_xray_index_scip`). Both indexers are
    operator-installed CLI tools, never backend dependencies; binaries
    resolve via ``VERAXI_SCIP_PYTHON_BIN`` / ``VERAXI_SCIP_DART_BIN`` /
    ``VERAXI_SCIP_BIN`` or PATH.
    """
    repo = Path(repo_path)
    if not repo.is_dir():
        print(f"Error: repo path {repo_path} is not a directory", file=sys.stderr)
        sys.exit(1)
    repo_key = _derive_repo_key(repo)
    if incremental:
        skip_info = _check_incremental_scip_skip(repo, repo_key, endpoint, key, tenant)
        if skip_info is not None:
            _print_result(skip_info, as_json, lambda d: print(
                f"SCIP skipped ({d['reason']}) for {d['repo_key']} at {d['commit'][:12]}"
            ))
            sys.exit(0)
    language = _detect_scip_language(repo, lang)
    scip_cli = _scip_tool_binary("scip", "VERAXI_SCIP_BIN")
    if not scip_cli:
        print(
            "Error: SCIP generation needs the `scip` CLI "
            "(sourcegraph/scip releases) on PATH or VERAXI_SCIP_BIN set.",
            file=sys.stderr,
        )
        sys.exit(1)
    resolved_repo = Path(repo).resolve()
    with tempfile.TemporaryDirectory() as tmp:
        index_path = Path(tmp) / "index.scip"
        index_cmd, tool_label = _prepare_scip_index_command(resolved_repo, index_path, language)
        try:
            indexed = subprocess.run(
                index_cmd, cwd=str(resolved_repo), capture_output=True, text=True, timeout=1800, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"Error: {tool_label} failed to run: {exc}", file=sys.stderr)
            sys.exit(1)
        if indexed.returncode != 0 or not index_path.exists():
            print(
                f"Error: {tool_label} failed ({indexed.returncode}): "
                f"{(indexed.stderr or '')[-500:]}",
                file=sys.stderr,
            )
            sys.exit(1)
        try:
            printed = subprocess.run(
                [scip_cli, "print", "--json", str(index_path)],
                capture_output=True, text=True, timeout=600, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"Error: scip print failed to run: {exc}", file=sys.stderr)
            sys.exit(1)
        if printed.returncode != 0 or not printed.stdout.strip():
            print(
                f"Error: scip print failed ({printed.returncode}): "
                f"{(printed.stderr or '')[-500:]}",
                file=sys.stderr,
            )
            sys.exit(1)
        json_path = Path(tmp) / "index.scip.json"
        json_path.write_text(printed.stdout, encoding="utf-8")
        # Stamp the upload with the canonical repo key (same identity
        # an AST ingest of this checkout derives server-side), so the
        # SCIP graph replaces the AST graph of covered files in that
        # partition instead of landing under metadata.project_root.
        run_xray_index_scip(
            str(json_path), endpoint=endpoint, key=key, tenant=tenant,
            as_json=as_json, repo_key=_derive_repo_key(repo),
        )


def run_xray_symbol(
    name: str,
    endpoint: str | None = None,
    key: str | None = None,
    tenant: str | None = None,
    as_json: bool = False,
    resolved_only: bool = False,
    offline: bool = False,
    graph_file: str | None = None,
) -> None:
    if offline:
        payload = _load_offline_graph(graph_file=graph_file)
        match_type, matches = _offline_symbol_matches(
            payload.get("nodes") or [], name, resolved_only=resolved_only
        )
        data = {
            "query": name,
            "mode": "offline",
            "match_type": match_type,
            "matches": matches,
        }
    else:
        from veraxi.cli.http_client import api_request

        data = api_request("GET", "/api/v1/code/symbol", endpoint=endpoint, key=key,
                           tenant=tenant, params={"name": name})
        if resolved_only and isinstance(data, dict):
            for field in ("symbols", "matches"):
                raw_items = data.get(field)
                if isinstance(raw_items, list):
                    data = {
                        **data,
                        field: [
                            s
                            for s in raw_items
                            if isinstance(s, dict) and s.get("resolved", True)
                        ],
                    }
                    break

    def render(d: dict[str, Any]) -> None:
        symbols = d.get("symbols") or d.get("matches") or []
        if isinstance(d, dict) and not symbols and d:
            print(json.dumps(d, indent=2))
            return
        for sym in symbols:
            suffix = "" if sym.get("resolved", True) else " [external/unresolved]"
            print(f"{sym.get('qualified_name') or sym.get('name')} ({sym.get('label')}) {sym.get('path', '')}:{sym.get('line', '')}{suffix}")

    _print_result(data, as_json, render)
    sys.exit(0)


def run_xray_impact(
    name: str,
    endpoint: str | None = None,
    key: str | None = None,
    tenant: str | None = None,
    as_json: bool = False,
    max_depth: int = 3,
    offline: bool = False,
    graph_file: str | None = None,
) -> None:
    if offline:
        payload = _load_offline_graph(graph_file=graph_file)
        data = _offline_impact(payload, name, max_depth=max_depth)
    else:
        from veraxi.cli.http_client import api_request

        data = api_request("GET", "/api/v1/code/impact", endpoint=endpoint, key=key,
                           tenant=tenant, params={"symbol": name, "max_depth": max_depth})

    def render(d: dict[str, Any]) -> None:
        print(json.dumps(d, indent=2))

    _print_result(data, as_json, render)
    sys.exit(0)


def run_vuln_sync(
    endpoint: str | None = None,
    key: str | None = None,
    tenant: str | None = None,
    as_json: bool = False,
) -> None:
    from veraxi.cli.http_client import api_request

    data = api_request("POST", "/api/v1/vuln/sync", body={}, endpoint=endpoint, key=key, tenant=tenant, timeout=120)
    _print_result(data, as_json, lambda d: print(f"Vuln sync: {json.dumps(d)}"))
    sys.exit(0)


def _load_deps_file(path: str) -> Any:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Error: invalid deps JSON in {path}: {exc}", file=sys.stderr)
        sys.exit(1)
    if isinstance(data, dict):
        data = data.get("dependencies")
    if not isinstance(data, list):
        print("Error: deps file must be a JSON list or {\"dependencies\": [...]}", file=sys.stderr)
        sys.exit(1)
    return data


def _gate_failed(data: dict[str, Any], fail_on: str | None) -> bool:
    if not fail_on:
        return False
    threshold = _SEVERITY_RANK.get(str(fail_on).lower())
    if threshold is None:
        return False
    for finding in data.get("findings") or []:
        severity = str(finding.get("severity") or "").lower()
        if _SEVERITY_RANK.get(severity, 0) >= threshold:
            return True
    return False


_VERSION_BASE_RE = re.compile(r"(\d+(?:\.\d+)*)")
_PEP508_SPLIT_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(.*)$")


def _parse_local_version(spec: str) -> str | None:
    text = (spec or "").strip()
    if not text or text in ("*", "any", "latest") or text.startswith(("git+", "git:", "http://", "https://", "file:", "path:")):
        return None
    m = _VERSION_BASE_RE.search(text)
    return m.group(1) if m else None


def _extract_pyproject_deps(path: Path, relative: str) -> list[dict[str, Any]]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError):
        return []
    raw = list((data.get("project") or {}).get("dependencies") or [])
    for group in ((data.get("project") or {}).get("optional-dependencies") or {}).values():
        if isinstance(group, list):
            raw.extend(group)
    deps = []
    for entry in raw:
        if not isinstance(entry, str):
            continue
        m = _PEP508_SPLIT_RE.match(entry.split(";")[0].strip())
        if not m:
            continue
        deps.append({"name": m.group(1).lower(), "version": _parse_local_version(m.group(2)),
                     "ecosystem": "pypi", "source_file": relative})
    return deps


def _extract_package_json_deps(path: Path, relative: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError):
        return []
    deps = []
    for section in ("dependencies", "devDependencies"):
        block = data.get(section)
        if not isinstance(block, dict):
            continue
        for name, spec in block.items():
            if isinstance(spec, str):
                deps.append({"name": str(name).lower(), "version": _parse_local_version(spec),
                             "ecosystem": "npm", "source_file": relative})
    return deps


def _extract_uv_lock_deps(path: Path, relative: str) -> list[dict[str, Any]]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError):
        return []
    deps = []
    for pkg in data.get("package") or []:
        if not isinstance(pkg, dict):
            continue
        source = pkg.get("source")
        if isinstance(source, dict) and ("editable" in source or "virtual" in source):
            continue
        name, version = pkg.get("name"), pkg.get("version")
        if isinstance(name, str) and isinstance(version, str) and version:
            deps.append({"name": name.lower(), "version": version,
                         "ecosystem": "pypi", "source_file": relative})
    return deps


def _extract_package_lock_deps(path: Path, relative: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError):
        return []
    deps, seen = [], set()
    packages = data.get("packages") if isinstance(data, dict) else None
    if isinstance(packages, dict):
        for pkg_path, info in packages.items():
            if not pkg_path or "node_modules/" not in pkg_path or not isinstance(info, dict):
                continue
            name = pkg_path.rsplit("node_modules/", 1)[-1].lower()
            version = info.get("version")
            if isinstance(version, str) and version and (name, version) not in seen:
                seen.add((name, version))
                deps.append({"name": name, "version": version,
                             "ecosystem": "npm", "source_file": relative})
    return deps


def extract_deps_locally(repo_path: str) -> list[dict[str, Any]]:
    """Extract dependencies from local manifests and lockfiles (for ``vuln report --local``)."""
    root = Path(repo_path).resolve()
    deps = []
    extractors = {
        "pyproject.toml": _extract_pyproject_deps,
        "package.json": _extract_package_json_deps,
        "uv.lock": _extract_uv_lock_deps,
        "package-lock.json": _extract_package_lock_deps,
    }
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in _LOCAL_SKIPPED_DIRS)
        for filename in sorted(filenames):
            extractor = extractors.get(filename)
            if extractor is None:
                continue
            path = Path(dirpath) / filename
            if path.is_symlink():
                continue
            relative = path.relative_to(root).as_posix()
            deps.extend(extractor(path, relative))
    return deps


def run_vuln_report(
    repo_path: str | None = None,
    deps: str | None = None,
    sbom: str | None = None,
    endpoint: str | None = None,
    key: str | None = None,
    tenant: str | None = None,
    as_json: bool = False,
    fail_on: str | None = None,
    live_osv: bool = False,
    local: bool = False,
    reachability: bool = False,
) -> None:
    from veraxi.cli.http_client import api_request

    body = {}
    if deps:
        body["dependencies"] = _load_deps_file(deps)
    elif sbom:
        try:
            body["sbom_json"] = json.loads(Path(sbom).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Error: invalid SBOM JSON in {sbom}: {exc}", file=sys.stderr)
            sys.exit(1)
    elif local:
        body["dependencies"] = extract_deps_locally(repo_path or ".")
    elif repo_path:
        body["repo_path"] = repo_path
    else:
        print("Error: provide a repo path, --local, --deps, or --sbom file.", file=sys.stderr)
        sys.exit(1)
    if live_osv:
        body["live_osv"] = True
    if reachability:
        body["include_reachability"] = True
    data = api_request("POST", "/api/v1/vuln/report", body=body, endpoint=endpoint, key=key, tenant=tenant,
                       timeout=120 if live_osv else 30)

    def render(d: dict[str, Any]) -> None:
        print(f"Dependencies checked: {d.get('dependencies_checked')}  matched: {d.get('matched_count')}  unknown: {d.get('unknown_count')}  KEV: {d.get('kev_count')}")
        for f in d.get("findings") or []:
            epss = f" EPSS={f['epss_score']:.2f}" if f.get("epss_score") is not None else ""
            reach = f" files={f['reachable_file_count']}" if "reachable_file_count" in f else ""
            print(f"  [{f.get('severity')}] {f.get('cve_id')} {f.get('package')}@{f.get('version')} ({f.get('match_status')}){epss}{reach}")

    _print_result(data, as_json, render)
    if _gate_failed(data, fail_on):
        print(f"Gate failed: findings at or above severity '{fail_on}'", file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


def run_vuln_sarif(
    sarif_path: str,
    endpoint: str | None = None,
    key: str | None = None,
    tenant: str | None = None,
    as_json: bool = False,
) -> None:
    """Upload a SARIF 2.1.0 JSON file to /api/v1/vuln/sarif."""
    from veraxi.cli.http_client import api_request

    try:
        sarif = json.loads(Path(sarif_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Error: invalid SARIF JSON in {sarif_path}: {exc}", file=sys.stderr)
        sys.exit(1)
    data = api_request("POST", "/api/v1/vuln/sarif", body={"sarif": sarif},
                       endpoint=endpoint, key=key, tenant=tenant, timeout=120)
    _print_result(data, as_json, lambda d: print(
        f"SARIF ingested: findings={d.get('findings_written', 0)} file_links={d.get('file_links', 0)} cwe_links={d.get('cwe_links', 0)}"
    ))
    sys.exit(0)


def run_vuln_attack_sync(
    stix_path: str | None = None,
    endpoint: str | None = None,
    key: str | None = None,
    tenant: str | None = None,
    as_json: bool = False,
) -> None:
    """Sync MITRE ATT&CK (STIX 2.1) into /api/v1/vuln/attack/sync."""
    from veraxi.cli.http_client import api_request

    body = {}
    if stix_path:
        try:
            body["stix_json"] = json.loads(Path(stix_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Error: invalid STIX JSON in {stix_path}: {exc}", file=sys.stderr)
            sys.exit(1)
    data = api_request("POST", "/api/v1/vuln/attack/sync", body=body,
                       endpoint=endpoint, key=key, tenant=tenant, timeout=180)
    _print_result(data, as_json, lambda d: print(f"ATT&CK sync: {json.dumps(d)}"))
    sys.exit(0)


def run_vuln_recon(
    nuclei_path: str,
    endpoint: str | None = None,
    key: str | None = None,
    tenant: str | None = None,
    as_json: bool = False,
) -> None:
    """Upload a Nuclei JSON or JSONL file to /api/v1/vuln/recon."""
    from veraxi.cli.http_client import api_request

    try:
        raw = Path(nuclei_path).read_text(encoding="utf-8")
    except OSError as exc:
        print(f"Error: unreadable Nuclei file {nuclei_path}: {exc}", file=sys.stderr)
        sys.exit(1)
    data = api_request("POST", "/api/v1/vuln/recon", body={"nuclei": raw},
                       endpoint=endpoint, key=key, tenant=tenant, timeout=120)
    _print_result(data, as_json, lambda d: print(
        f"Recon ingested: findings={d.get('findings_written', 0)} hosts={d.get('host_links', 0)} cves={d.get('cve_links', 0)}"
    ))
    sys.exit(0)
