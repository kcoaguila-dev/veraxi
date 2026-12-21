"""Zero-Docker SQLite WAL + FTS5 local code graph store.

Pure Python standard library (``sqlite3``, ``ast``, ``hashlib``, ``re``) so
``vx`` runs on Linux, macOS, Windows, and Android Termux with zero Docker
containers and zero external dependencies.

Database location: ``<repo>/.veraxi/graph.db`` (SQLite WAL mode).
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import sqlite3
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_SKIPPED_DIRS = frozenset(
    {
        ".git",
        ".veraxi",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "vendor",
        "dist",
        "build",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".dart_tool",
        "site-packages",
    }
)

_LANG_BY_EXT = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".dart": "dart",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
}

_IDENT_SPLIT_RE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)|[0-9]+")
_SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    language TEXT NOT NULL,
    indexed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS symbols (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    qualified_name TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    file_path TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    language TEXT NOT NULL,
    resolution TEXT NOT NULL DEFAULT 'ast',
    confidence TEXT NOT NULL DEFAULT 'medium'
);

CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name);
CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file_path);

CREATE TABLE IF NOT EXISTS edges (
    src_qn TEXT NOT NULL,
    dst_qn TEXT NOT NULL,
    kind TEXT NOT NULL,
    resolution TEXT NOT NULL DEFAULT 'ast',
    confidence TEXT NOT NULL DEFAULT 'medium',
    PRIMARY KEY (src_qn, dst_qn, kind)
);

CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst_qn, kind);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src_qn, kind);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    file_path,
    symbol_name,
    tokens,
    content,
    tokenize='porter unicode61'
);
"""


def _split_identifiers(text: str) -> str:
    """Expand camelCase and snake_case tokens for high-recall BM25 search."""
    parts = _IDENT_SPLIT_RE.findall(text)
    return " ".join(p.lower() for p in parts)


def _module_qn(rel_path: str) -> str:
    stem = rel_path.rsplit(".", 1)[0] if "." in rel_path else rel_path
    parts = [p for p in stem.replace("\\", "/").split("/") if p]
    if len(parts) >= 4 and parts[0] == "packages" and parts[2] == "src":
        parts = parts[3:]
    elif len(parts) >= 2 and parts[0] == "src":
        parts = parts[1:]
    if rel_path.endswith(".py"):
        parts = [p.replace("-", "_") for p in parts]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) or stem


def _call_target_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _resolve_relative_import(
    mod_qn: str, rel_path: str, level: int, module: str | None
) -> str:
    """Resolve a Python relative import (level > 0) to a qualified module name."""
    parts = mod_qn.split(".") if mod_qn else []
    is_pkg_init = rel_path.replace("\\", "/").endswith("/__init__.py") or rel_path == "__init__.py"
    # For a regular module `a.b.c`, level=1 refers to package `a.b` (drop 1).
    # For `__init__.py` (`a.b`), level=1 refers to `a.b` itself (drop 0).
    drops = max(0, level - (1 if is_pkg_init else 0))
    base_parts = parts[: len(parts) - drops] if drops < len(parts) else []
    if module:
        return ".".join([*base_parts, module])
    return ".".join(base_parts)


def _extract_python_file(
    rel_path: str, source: str
) -> tuple[list[dict[str, Any]], list[tuple[str, str, str]]]:
    """Extract symbols and IMPORTS/DEFINES/CALLS edges from a Python file."""
    symbols: list[dict[str, Any]] = []
    edges: list[tuple[str, str, str]] = []
    mod_qn = _module_qn(rel_path)

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return symbols, edges

    import_map: dict[str, str] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                bound = alias.asname or alias.name.split(".")[0]
                import_map[bound] = alias.name
                edges.append((mod_qn, alias.name, "IMPORTS"))
        elif isinstance(stmt, ast.ImportFrom):
            resolved_mod = (
                _resolve_relative_import(mod_qn, rel_path, stmt.level, stmt.module)
                if stmt.level > 0
                else (stmt.module or "")
            )
            if resolved_mod:
                edges.append((mod_qn, resolved_mod, "IMPORTS"))
            for alias in stmt.names:
                bound = alias.asname or alias.name
                import_map[bound] = (
                    f"{resolved_mod}.{alias.name}" if resolved_mod else alias.name
                )
        elif isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Name):
            target_qn = import_map.get(stmt.value.id, f"{mod_qn}.{stmt.value.id}")
            for tgt in stmt.targets:
                if isinstance(tgt, ast.Name):
                    import_map[tgt.id] = target_qn

    def _record_calls(
        owner_qn: str, body_nodes: list[ast.stmt], class_qn: str | None = None
    ) -> None:
        for stmt in body_nodes:
            for sub in ast.walk(stmt):
                if not isinstance(sub, ast.Call):
                    continue
                func = sub.func
                if (
                    class_qn
                    and isinstance(func, ast.Attribute)
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "self"
                ):
                    edges.append((owner_qn, f"{class_qn}.{func.attr}", "CALLS"))
                    continue
                callee = _call_target_name(sub)
                if not callee:
                    continue
                target = import_map.get(callee, f"{mod_qn}.{callee}")
                edges.append((owner_qn, target, "CALLS"))

    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            qn = f"{mod_qn}.{stmt.name}"
            symbols.append(
                {
                    "qualified_name": qn,
                    "name": stmt.name,
                    "kind": "Function",
                    "file_path": rel_path,
                    "start_line": stmt.lineno,
                    "end_line": stmt.end_lineno or stmt.lineno,
                    "language": "python",
                }
            )
            edges.append((mod_qn, qn, "DEFINES"))
            _record_calls(qn, stmt.body)
        elif isinstance(stmt, ast.ClassDef):
            cqn = f"{mod_qn}.{stmt.name}"
            symbols.append(
                {
                    "qualified_name": cqn,
                    "name": stmt.name,
                    "kind": "Class",
                    "file_path": rel_path,
                    "start_line": stmt.lineno,
                    "end_line": stmt.end_lineno or stmt.lineno,
                    "language": "python",
                }
            )
            edges.append((mod_qn, cqn, "DEFINES"))
            for child in stmt.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    mqn = f"{cqn}.{child.name}"
                    symbols.append(
                        {
                            "qualified_name": mqn,
                            "name": child.name,
                            "kind": "Function",
                            "file_path": rel_path,
                            "start_line": child.lineno,
                            "end_line": child.end_lineno or child.lineno,
                            "language": "python",
                        }
                    )
                    edges.append((cqn, mqn, "DEFINES"))
                    _record_calls(mqn, child.body, class_qn=cqn)

    return symbols, edges


_JS_TS_DEF_RE = re.compile(
    r"^\s*(?:export\s+)?(?:async\s+)?(?:function\s+([A-Za-z_]\w*)|class\s+([A-Za-z_]\w*)|const\s+([A-Za-z_]\w*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)"
)
_JS_TS_IMPORT_RE = re.compile(r"""^\s*import\s+.*?\s+from\s+['"]([^'"]+)['"]""")
_GO_DEF_RE = re.compile(r"^\s*func\s+(?:\([^)]+\)\s*)?([A-Za-z_]\w*)\s*\(")
_RUST_DEF_RE = re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?(?:fn|struct|enum)\s+([A-Za-z_]\w*)")
_DART_DEF_RE = re.compile(
    r"^\s*(?:class\s+([A-Za-z_]\w*)|(?:Future<[^>]+>|void|int|double|bool|String|Map<[^>]+>|List<[^>]+>|dynamic)\s+([A-Za-z_]\w*)\s*\()"
)
_CALL_SITE_RE = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
_CALL_KEYWORDS = frozenset(
    {
        "if", "for", "while", "switch", "catch", "return", "new", "typeof",
        "sizeof", "function", "class", "fn", "func", "match", "import", "from",
    }
)


def _extract_polyglot_file(
    rel_path: str, lang: str, source: str
) -> tuple[list[dict[str, Any]], list[tuple[str, str, str]]]:
    """Zero-dependency heuristic extractor for JS/TS, Go, Rust, and Dart."""
    symbols: list[dict[str, Any]] = []
    edges: list[tuple[str, str, str]] = []
    mod_qn = _module_qn(rel_path)
    lines = source.splitlines()

    def_re = {
        "javascript": _JS_TS_DEF_RE,
        "typescript": _JS_TS_DEF_RE,
        "go": _GO_DEF_RE,
        "rust": _RUST_DEF_RE,
        "dart": _DART_DEF_RE,
    }.get(lang)
    if def_re is None:
        return symbols, edges

    current_owner = mod_qn
    for lineno, line in enumerate(lines, start=1):
        if lang in ("javascript", "typescript"):
            imp = _JS_TS_IMPORT_RE.match(line)
            if imp:
                edges.append((mod_qn, imp.group(1), "IMPORTS"))

        m = def_re.match(line)
        if m:
            name = next((g for g in m.groups() if g), None)
            if name:
                qn = f"{mod_qn}.{name}"
                kind = "Class" if "class " in line or "struct " in line else "Function"
                symbols.append(
                    {
                        "qualified_name": qn,
                        "name": name,
                        "kind": kind,
                        "file_path": rel_path,
                        "start_line": lineno,
                        "end_line": lineno,
                        "language": lang,
                    }
                )
                edges.append((mod_qn, qn, "DEFINES"))
                current_owner = qn
                continue

        for cm in _CALL_SITE_RE.finditer(line):
            callee = cm.group(1)
            if callee in _CALL_KEYWORDS:
                continue
            edges.append((current_owner, callee, "CALLS"))

    return symbols, edges


class LocalGraphStore:
    """SQLite WAL + FTS5 local code graph for zero-Docker CLI & MCP use."""

    def __init__(self, repo_root: Path | str, db_path: Path | None = None) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.db_path = db_path or (self.repo_root / ".veraxi" / "graph.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)

    def index_repo(self) -> dict[str, int]:
        """Incrementally index repository files by SHA-256 content hash."""
        now = datetime.now(UTC).isoformat()
        indexed = 0
        skipped = 0
        seen_paths: set[str] = set()

        with self._connect() as conn:
            existing = {
                row["path"]: row["sha256"]
                for row in conn.execute("SELECT path, sha256 FROM files")
            }

            for dirpath, dirnames, filenames in os.walk(self.repo_root, followlinks=False):
                dirnames[:] = sorted(d for d in dirnames if d not in _SKIPPED_DIRS)
                for fname in sorted(filenames):
                    full = Path(dirpath) / fname
                    if full.is_symlink():
                        continue
                    lang = _LANG_BY_EXT.get(full.suffix.lower())
                    if not lang:
                        continue
                    rel = full.relative_to(self.repo_root).as_posix()
                    seen_paths.add(rel)
                    raw = full.read_bytes()
                    digest = hashlib.sha256(raw).hexdigest()
                    if existing.get(rel) == digest:
                        skipped += 1
                        continue

                    text = raw.decode("utf-8", errors="replace")
                    self._upsert_file(conn, rel, digest, lang, text, now)
                    indexed += 1

            # Remove deleted files
            for stale in set(existing) - seen_paths:
                self._delete_file(conn, stale)

        return {"files_indexed": indexed, "files_skipped": skipped}

    def _delete_file(self, conn: sqlite3.Connection, rel_path: str) -> None:
        qns = [
            r["qualified_name"]
            for r in conn.execute(
                "SELECT qualified_name FROM symbols WHERE file_path = ?", (rel_path,)
            )
        ]
        for qn in qns:
            conn.execute("DELETE FROM edges WHERE src_qn = ?", (qn,))
        conn.execute("DELETE FROM symbols WHERE file_path = ?", (rel_path,))
        conn.execute("DELETE FROM chunks_fts WHERE file_path = ?", (rel_path,))
        conn.execute("DELETE FROM files WHERE path = ?", (rel_path,))

    def _upsert_file(
        self,
        conn: sqlite3.Connection,
        rel_path: str,
        digest: str,
        lang: str,
        text: str,
        now: str,
    ) -> None:
        self._delete_file(conn, rel_path)
        conn.execute(
            "INSERT OR REPLACE INTO files(path, sha256, language, indexed_at) VALUES (?, ?, ?, ?)",
            (rel_path, digest, lang, now),
        )
        symbols, edges = (
            _extract_python_file(rel_path, text)
            if lang == "python"
            else _extract_polyglot_file(rel_path, lang, text)
        )
        res_mode = "ast" if lang == "python" else "heuristic"
        conf_mode = "medium" if lang == "python" else "low"
        for sym in symbols:
            conn.execute(
                """
                INSERT OR REPLACE INTO symbols
                (qualified_name, name, kind, file_path, start_line, end_line, language, resolution, confidence)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sym["qualified_name"],
                    sym["name"],
                    sym["kind"],
                    sym["file_path"],
                    sym["start_line"],
                    sym["end_line"],
                    sym["language"],
                    res_mode,
                    conf_mode,
                ),
            )
        for src_qn, dst_qn, kind in edges:
            conn.execute(
                """
                INSERT OR IGNORE INTO edges (src_qn, dst_qn, kind, resolution, confidence)
                VALUES (?, ?, ?, ?, ?)
                """,
                (src_qn, dst_qn, kind, res_mode, conf_mode),
            )
        sym_names = " ".join(s["name"] for s in symbols)
        capped = text[:262144]
        chunk_size = 4000
        step = 3600
        if not capped:
            conn.execute(
                "INSERT INTO chunks_fts(file_path, symbol_name, tokens, content) VALUES (?, ?, ?, ?)",
                (rel_path, sym_names, _split_identifiers(f"{rel_path} {sym_names}"), ""),
            )
        else:
            for offset in range(0, len(capped), step):
                chunk = capped[offset : offset + chunk_size]
                conn.execute(
                    "INSERT INTO chunks_fts(file_path, symbol_name, tokens, content) VALUES (?, ?, ?, ?)",
                    (
                        rel_path,
                        sym_names,
                        _split_identifiers(f"{rel_path} {sym_names} {chunk}"),
                        chunk,
                    ),
                )
                if offset + chunk_size >= len(capped):
                    break

    def import_scip_json(self, scip_json_path: Path | str) -> dict[str, int]:
        """Import ``scip print --json`` output with ``resolution='scip'``, ``confidence='high'``."""
        data = json.loads(Path(scip_json_path).read_text(encoding="utf-8"))
        documents = data.get("documents", [])
        scip_symbols = 0
        scip_edges = 0
        symbol_to_qn: dict[str, str] = {}

        with self._connect() as conn:
            for doc in documents:
                rel = doc.get("relativePath") or doc.get("relative_path") or ""
                mod_qn = _module_qn(rel)
                for sym in doc.get("symbols", []):
                    raw_sym = sym.get("symbol", "")
                    disp = (sym.get("displayName") or sym.get("display_name") or "").rstrip("():")
                    if not raw_sym or not disp:
                        continue
                    qn = f"{mod_qn}.{disp}"
                    symbol_to_qn[raw_sym] = qn
                    conn.execute(
                        """
                        INSERT INTO symbols
                        (qualified_name, name, kind, file_path, start_line, end_line, language, resolution, confidence)
                        VALUES (?, ?, 'Function', ?, 1, 1, 'scip', 'scip', 'high')
                        ON CONFLICT(qualified_name) DO UPDATE SET
                            resolution='scip',
                            confidence='high'
                        """,
                        (qn, disp, rel),
                    )
                    scip_symbols += 1

            for doc in documents:
                rel = doc.get("relativePath") or doc.get("relative_path") or ""
                mod_qn = _module_qn(rel)
                for occ in doc.get("occurrences", []):
                    roles = occ.get("symbolRoles") or occ.get("symbol_roles") or 0
                    if roles & 1:  # definition, not reference
                        continue
                    target_qn = symbol_to_qn.get(occ.get("symbol", ""))
                    if not target_qn:
                        continue
                    conn.execute(
                        """
                        INSERT INTO edges (src_qn, dst_qn, kind, resolution, confidence)
                        VALUES (?, ?, 'CALLS', 'scip', 'high')
                        ON CONFLICT(src_qn, dst_qn, kind) DO UPDATE SET
                            resolution='scip',
                            confidence='high'
                        """,
                        (mod_qn, target_qn),
                    )
                    scip_edges += 1

        return {"scip_symbols": scip_symbols, "scip_edges": scip_edges}

    def overview(self) -> dict[str, Any]:
        with self._connect() as conn:
            files = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
            symbols = conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
            edges = conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
            scip_count = conn.execute(
                "SELECT COUNT(*) FROM symbols WHERE resolution = 'scip'"
            ).fetchone()[0]
        return {
            "repo_root": str(self.repo_root),
            "db_path": str(self.db_path),
            "file_count": files,
            "symbol_count": symbols,
            "edge_count": edges,
            "scip_symbol_count": scip_count,
        }

    def symbol_lookup(self, name: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT qualified_name, name, kind, file_path, start_line, end_line,
                       language, resolution, confidence
                FROM symbols
                WHERE name = ? OR qualified_name LIKE ?
                ORDER BY CASE WHEN name = ? THEN 0 ELSE 1 END, qualified_name
                LIMIT ?
                """,
                (name, f"%{name}%", name, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def impact_analysis(self, symbol: str, max_depth: int = 3) -> dict[str, Any]:
        """Cycle-safe recursive CTE blast-radius traversal for callers of ``symbol``."""
        targets = self.symbol_lookup(symbol, limit=10)
        if not targets:
            return {
                "symbol": symbol,
                "resolution": "heuristic",
                "confidence": "low",
                "callers": [],
            }

        target_qns = [t["qualified_name"] for t in targets]
        best_res = "scip" if any(t["resolution"] == "scip" for t in targets) else "ast"
        best_conf = "high" if best_res == "scip" else "medium"

        callers: list[dict[str, Any]] = []
        seen: set[str] = set(target_qns)

        with self._connect() as conn:
            for tqn in target_qns:
                bare_name = tqn.rsplit(".", 1)[-1]
                rows = conn.execute(
                    """
                    WITH RECURSIVE chain(qn, depth, res, path) AS (
                        SELECT e.src_qn, 1, e.resolution, ',' || e.dst_qn || ',' || e.src_qn || ','
                        FROM edges e
                        WHERE (e.dst_qn = ? OR e.dst_qn = ?) AND e.kind IN ('CALLS', 'IMPORTS')
                        UNION ALL
                        SELECT e.src_qn, c.depth + 1, e.resolution, c.path || e.src_qn || ','
                        FROM edges e
                        JOIN chain c ON e.dst_qn = c.qn
                        WHERE c.depth < ?
                          AND e.kind IN ('CALLS', 'IMPORTS')
                          AND instr(c.path, ',' || e.src_qn || ',') = 0
                    )
                    SELECT c.qn, MIN(c.depth) AS depth, MAX(c.res) AS resolution,
                           s.name, s.file_path, s.start_line
                    FROM chain c
                    LEFT JOIN symbols s ON s.qualified_name = c.qn
                    GROUP BY c.qn
                    ORDER BY depth, c.qn
                    """,
                    (tqn, bare_name, max_depth),
                ).fetchall()
                for row in rows:
                    if row["qn"] in seen:
                        continue
                    seen.add(row["qn"])
                    callers.append(
                        {
                            "qualified_name": row["qn"],
                            "name": row["name"] or row["qn"].rsplit(".", 1)[-1],
                            "file_path": row["file_path"],
                            "start_line": row["start_line"],
                            "depth": row["depth"],
                            "resolution": row["resolution"],
                        }
                    )

        return {
            "symbol": symbol,
            "resolution": best_res,
            "confidence": best_conf,
            "targets": targets,
            "callers": callers,
        }

    def search_code(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        tokens = _split_identifiers(query)
        if not tokens:
            return []
        fts_query = " OR ".join(f'"{tok}"' for tok in tokens.split()[:12])
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT file_path, symbol_name, bm25(chunks_fts) AS rank,
                       snippet(chunks_fts, 3, '', '', '...', 24) AS snippet
                FROM chunks_fts
                WHERE chunks_fts MATCH ?
                ORDER BY rank
                LIMIT ?
                """,
                (fts_query, max(limit * 3, limit)),
            ).fetchall()
        deduped: list[dict[str, Any]] = []
        seen_files: set[str] = set()
        for r in rows:
            fp = r["file_path"]
            if fp in seen_files:
                continue
            seen_files.add(fp)
            deduped.append(dict(r))
            if len(deduped) >= limit:
                break
        return deduped

    def read_lines(
        self, file_path: str, start_line: int = 1, end_line: int = 80
    ) -> dict[str, Any]:
        target = (self.repo_root / file_path).resolve()
        if not target.is_relative_to(self.repo_root):
            raise ValueError("Path escapes repository root.")
        if not target.is_file():
            raise FileNotFoundError(f"File not found: {file_path}")
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        s = max(1, start_line)
        e = min(len(lines), max(s, end_line))
        return {
            "file_path": file_path,
            "start_line": s,
            "end_line": e,
            "total_lines": len(lines),
            "content": "\n".join(lines[s - 1 : e]),
        }

    def _changed_files_vs_base(self, base_ref: str) -> list[str]:
        """Return changed code files using three-dot merge-base diff when possible."""
        if (
            not isinstance(base_ref, str)
            or not base_ref
            or base_ref.startswith("-")
            or any(c.isspace() or ord(c) < 32 for c in base_ref)
        ):
            raise ValueError(f"Invalid git base_ref: {base_ref!r}")
        stdout = ""
        if base_ref != "HEAD":
            three_dot = subprocess.run(
                [
                    "git",
                    "-C",
                    str(self.repo_root),
                    "diff",
                    "--name-only",
                    "--end-of-options",
                    f"{base_ref}...HEAD",
                    "--",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if three_dot.returncode == 0 and three_dot.stdout.strip():
                stdout = three_dot.stdout
        if not stdout:
            two_dot = subprocess.run(
                [
                    "git",
                    "-C",
                    str(self.repo_root),
                    "diff",
                    "--name-only",
                    "--end-of-options",
                    base_ref,
                    "--",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            stdout = two_dot.stdout
        return [
            line.strip()
            for line in stdout.splitlines()
            if line.strip() and Path(line.strip()).suffix in _LANG_BY_EXT
        ]

    def diff_blast_radius(self, base_ref: str = "HEAD") -> dict[str, Any]:
        """Compute blast radius for symbols in files changed vs ``base_ref``."""
        changed = self._changed_files_vs_base(base_ref)
        impacted: list[dict[str, Any]] = []
        with self._connect() as conn:
            for rel in changed:
                syms = conn.execute(
                    "SELECT name, qualified_name FROM symbols WHERE file_path = ?",
                    (rel,),
                ).fetchall()
                for sym in syms:
                    imp = self.impact_analysis(sym["name"], max_depth=3)
                    if imp["callers"]:
                        impacted.append(
                            {
                                "file_path": rel,
                                "symbol": sym["qualified_name"],
                                "resolution": imp["resolution"],
                                "caller_count": len(imp["callers"]),
                                "callers": imp["callers"][:10],
                            }
                        )
        return {"base_ref": base_ref, "changed_files": changed, "impacted": impacted}
