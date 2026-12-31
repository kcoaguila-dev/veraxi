"""Repo X-Ray: parse a repository tree into a structural code graph.

Two separable halves:

* :func:`parse_repo` — pure parsing. Walks a repo tree and returns an
  in-memory :class:`CodeGraph` (nodes + edges) with no database, network
  or LLM involved, so tests can assert on the model directly.
* :func:`write_code_graph` — persistence. Writes a parsed graph to Neo4j
  through the existing storage client, following ``graph_write.py``
  patterns: tenant-scoped, parameterized Cypher only (labels and
  relationship types come from fixed whitelists in this module, never
  from user input).

Node/edge model:

* Nodes: ``CodeFile``, ``CodeModule``, ``Class``, ``Function`` with
  properties ``name``, ``qualified_name``, ``path``, ``line``,
  ``tenant_id`` and ``language``. Class/Function nodes parsed from a
  real AST also carry ``end_line`` (the last line of the definition);
  parsers that only know the declaration line leave it unset.
* Edges: ``IMPORTS`` (module -> imported module), ``CALLS``
  (function/module -> resolved callee), ``DEFINES`` (file -> its module,
  module -> top-level class/function, class -> its methods) and
  ``INHERITS`` (class -> resolved base class).

Qdrant note (per ``docs/evidence-first-plan.md``): code nodes are
structural AST-derived nodes, NOT text chunks, so they carry NO Qdrant
point ID and the chunk dual-write rule does not apply to them. Where a
code file also has ingested chunks, the two are linked only by the
shared ``path`` property — no point IDs are invented here.

Index freshness: every ingestion entry point stamps a
``CodeIndexMeta`` node (see :func:`write_index_meta`) with the source
commit SHA (when the repo is a git checkout) and an ``indexed_at``
timestamp, so consumers can disclose staleness instead of silently
serving a graph that no longer matches the code. :func:`update_repo_code_graph`
refreshes a stored graph incrementally from ``git diff`` — only
changed files (plus the owners of edges into them, whose stored
edges must be re-resolved) are re-parsed.

Repo namespacing: every code node carries a ``repo_key`` identifying
the repo it was parsed from (see :func:`derive_repo_key`), and the
key is part of the node's structural identity, so one tenant can
index several repos without same-pathed, same-named symbols merging
into one node. Queries and the incremental updater scope by it.
Graphs ingested before namespacing have no ``repo_key`` on their
nodes; they pick it up on their next (re)index — there is no data
migration.

Parsing is deliberately conservative (under-claim):

* Python files use the stdlib ``ast`` module. Call targets are recorded
  only when they resolve conservatively: a bare name matching a
  module-level function defined in the same file or a symbol brought in
  by a from-import; ``self.``/``cls.`` attribute calls matching a method
  of the enclosing class; or ``alias.func()`` where ``alias`` is an
  imported module. Module-level assignment aliases (``public =
  _private``) and transitive ``__init__`` re-exports resolve to the
  defining symbol (ADR-0007). Dynamic calls, calls on arbitrary objects and
  unresolved names produce no ``CALLS`` edge.
* Dart/JS/TS files use conservative regexes for import / require /
  export-from statements and class / function declarations only. No
  ``CALLS`` or method-level edges are claimed for these languages.
* Inheritance bases are recorded only when they resolve to a class
  defined in the same file or to an imported symbol; unresolved bases
  are skipped (the writer still creates placeholder nodes for resolved
  targets that live outside the parsed tree, e.g. an imported module).

File filtering mirrors ``backend/services/github_sync.py`` conventions
(skipped directories/files, binary extensions, ``MAX_FILE_BYTES``),
duplicated here as constants because ingestion must not import the
services layer.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MAX_FILE_BYTES = 200_000

_SKIPPED_DIRS = {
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
}
_SKIPPED_FILES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "Cargo.lock",
    "composer.lock",
    "Gemfile.lock",
    "go.sum",
}
_BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip",
    ".gz", ".tar", ".woff", ".woff2", ".ttf", ".eot", ".mp3", ".mp4",
    ".mov", ".bin", ".exe", ".dll", ".so", ".dylib", ".class", ".pyc",
    ".wasm", ".parquet", ".npy", ".pt", ".onnx",
}

_LANGUAGE_BY_EXTENSION = {
    ".py": "python",
    ".dart": "dart",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".swift": "swift",
    ".scala": "scala",
    ".sh": "bash",
    ".bash": "bash",
}

NODE_LABELS = ("CodeFile", "CodeModule", "Class", "Function")
EDGE_TYPES = ("IMPORTS", "CALLS", "DEFINES", "INHERITS", "REFERENCES")


@dataclass
class CodeNode:
    """One structural code node (file, module, class or function)."""

    label: str
    name: str
    qualified_name: str
    path: str
    line: int
    language: str
    # False only for placeholder nodes standing in for a target that
    # lives outside the parsed tree (external / unresolved). Parsed
    # nodes are always resolved.
    resolved: bool = True
    # Last line of the definition (1-based, inclusive) when the parser
    # knows the symbol's extent (Python ``ast`` / tree-sitter). None
    # when only the declaration line is known — never guessed.
    end_line: int | None = None
    # Identity of the repo this node was parsed from (see
    # :func:`derive_repo_key`). Part of the node's identity: two
    # repos in one tenant may define the same qualified name in the
    # same relative path, and their nodes must never merge. Empty
    # only for graphs built by hand, outside every ingestion path.
    repo_key: str = ""
    # Resolution provenance (ADR-0007): how this node's identity was
    # resolved — "scip" for compiler-grade SCIP index data,
    # "heuristic" for AST / tree-sitter inference. This field is the
    # one place the provenance vocabulary is defined; consumers
    # (e.g. impact_analysis confidence) read it from the stored node
    # properties. Edges inherit the provenance of the partition that
    # wrote them: a SCIP write replaces the nodes (and therefore the
    # edges) of the files it covers — see
    # :func:`backend.ingestion.scip_ingest.write_scip_graph`.
    resolution: str = "heuristic"

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.repo_key, self.label, self.qualified_name)

    def properties(self, tenant_id: str) -> dict[str, Any]:
        props: dict[str, Any] = {
            "name": self.name,
            "qualified_name": self.qualified_name,
            "path": self.path,
            "line": self.line,
            "tenant_id": tenant_id,
            "language": self.language,
            "resolved": self.resolved,
            "repo_key": self.repo_key,
            "resolution": self.resolution,
        }
        if self.end_line is not None:
            props["end_line"] = self.end_line
        return props


@dataclass
class CodeEdge:
    """One directed edge between two nodes, by qualified name.

    ``target_label`` names the label of the target node so the writer
    can create a placeholder node for a resolved target that was not
    itself parsed (e.g. an imported external module). ``repo_key``
    is the repo of the source node; an edge never crosses repos,
    because both endpoints are resolved within one repo's parse.
    """

    type: str
    source_qn: str
    source_label: str
    target_qn: str
    target_label: str
    repo_key: str = ""


@dataclass
class CodeGraph:
    """In-memory code graph: the pure output of :func:`parse_repo`."""

    nodes: list[CodeNode] = field(default_factory=list)
    edges: list[CodeEdge] = field(default_factory=list)

    def node(self, label: str, qualified_name: str) -> CodeNode | None:
        for node in self.nodes:
            if node.label == label and node.qualified_name == qualified_name:
                return node
        return None

    def edges_of(self, edge_type: str) -> list[CodeEdge]:
        return [edge for edge in self.edges if edge.type == edge_type]


class _GraphBuilder:
    """Accumulates nodes/edges, deduplicating both by identity."""

    def __init__(
        self,
        known_target_labels: dict[str, str] | None = None,
        repo_key: str = "",
    ) -> None:
        self.nodes: dict[tuple[str, str, str], CodeNode] = {}
        self.edges: dict[tuple[str, str, str], CodeEdge] = {}
        # Labels of nodes that already exist outside this parse (the
        # surviving part of a stored graph during an incremental
        # update). Consulted at build() time so an edge into an
        # un-reparsed file still gets its target label corrected,
        # exactly as a full parse of the whole tree would correct it.
        self.known_target_labels = dict(known_target_labels or {})
        # Cross-file symbol aliases (ADR-0007): qualified name a symbol
        # is *bound* under in some module (a from-imported or
        # assignment-aliased name, e.g. a package ``__init__``
        # re-export) -> qualified name it ultimately refers to.
        # Consulted at build() time so edges recorded against a
        # re-export name are rewritten to the defining symbol.
        self.symbol_aliases: dict[str, str] = {}
        # Per-file Dart AST metadata for cross-file import/inherit/call
        # resolution (ADR-0008). Empty when no Dart files are parsed.
        self.dart_contexts: dict[str, _DartFileContext] = {}
        self.dart_package_roots: dict[str, str] = {}
        # Per-file TS/JS and Go AST metadata for cross-file resolution.
        self.ts_contexts: dict[str, _TsJsFileContext] = {}
        self.tsconfig_paths: tuple[str, dict[str, list[str]]] = ("", {})
        self.go_contexts: dict[str, _GoFileContext] = {}
        self.go_module_prefix: str | None = None
        # The repo every node/edge in this parse belongs to. Parsers
        # create nodes without a repo identity; the builder stamps
        # this one onto each of them (and onto edges, via their
        # source node) so identity is uniform across the graph.
        self.repo_key = repo_key

    def add_node(self, node: CodeNode) -> CodeNode:
        if self.repo_key and not node.repo_key:
            node.repo_key = self.repo_key
        existing = self.nodes.get(node.key)
        if existing is not None:
            return existing
        self.nodes[node.key] = node
        return node

    def add_edge(
        self, edge_type: str, source: CodeNode, target_qn: str, target_label: str
    ) -> None:
        if source.qualified_name == target_qn and source.label == target_label:
            return
        key = (edge_type, source.qualified_name, target_qn)
        if key not in self.edges:
            self.edges[key] = CodeEdge(
                type=edge_type,
                source_qn=source.qualified_name,
                source_label=source.label,
                target_qn=target_qn,
                target_label=target_label,
                repo_key=source.repo_key,
            )

    def register_symbol_alias(self, alias_qn: str, target_qn: str) -> None:
        """Record that ``alias_qn`` is a binding for ``target_qn``.

        Used for re-exports and assignment aliases (ADR-0007): the
        alias name itself has no defining node, so edges aimed at it
        would otherwise land on a placeholder and impact analysis
        would report zero callers for the real symbol.
        """
        if alias_qn and target_qn and alias_qn != target_qn:
            self.symbol_aliases.setdefault(alias_qn, target_qn)

    def _resolve_alias_target(self, target_qn: str, parsed_qns: set[str]) -> str:
        """Follow the alias chain for ``target_qn`` to a parsed symbol.

        Returns ``target_qn`` unchanged when it is itself a parsed
        symbol (a real definition always wins over an alias binding),
        when no chain exists, or when the chain does not end at a
        parsed symbol (external targets keep their placeholder name).
        """
        if target_qn in parsed_qns or target_qn not in self.symbol_aliases:
            return target_qn
        seen = {target_qn}
        current = target_qn
        while current in self.symbol_aliases:
            nxt = self.symbol_aliases[current]
            if nxt in seen:
                return target_qn
            seen.add(nxt)
            current = nxt
            if current in parsed_qns:
                return current
        return target_qn

    def build(self) -> CodeGraph:
        if self.dart_contexts:
            _resolve_dart_builder(self)
        if self.ts_contexts:
            _resolve_ts_builder(self)
        if self.go_contexts:
            _resolve_go_builder(self)
        # A qualified name identifies one symbol regardless of label;
        # when the target was parsed, correct the edge's target label
        # to the parsed node's label (e.g. a call to an imported class).
        # Nodes parsed in this pass win over the externally-known
        # labels (which describe files this pass did not re-parse).
        label_by_qn = {
            **self.known_target_labels,
            **{node.qualified_name: node.label for node in self.nodes.values()},
        }
        parsed_qns = set(label_by_qn)
        edges = []
        seen_edges: set[tuple[str, str, str, str, str]] = set()
        for edge in self.edges.values():
            target_qn = edge.target_qn
            if edge.type in ("CALLS", "INHERITS", "REFERENCES"):
                target_qn = self._resolve_alias_target(target_qn, parsed_qns)
            parsed_label = label_by_qn.get(target_qn)
            target_label = edge.target_label
            if parsed_label is not None:
                target_label = parsed_label
            if target_qn != edge.target_qn or target_label != edge.target_label:
                edge = CodeEdge(
                    type=edge.type,
                    source_qn=edge.source_qn,
                    source_label=edge.source_label,
                    target_qn=target_qn,
                    target_label=target_label,
                    repo_key=edge.repo_key,
                )
            # Alias rewriting can make two recorded edges identical
            # (a caller using both the alias and the real name).
            edge_key = (
                edge.type,
                edge.source_label,
                edge.source_qn,
                edge.target_label,
                edge.target_qn,
            )
            if edge_key not in seen_edges:
                seen_edges.add(edge_key)
                edges.append(edge)
        return CodeGraph(nodes=list(self.nodes.values()), edges=edges)


def _is_parseable_file(path: Path, root: Path) -> bool:
    """True when ``path`` is a supported source file per sync conventions."""
    if path.is_symlink() or not path.is_file():
        return False
    try:
        if os.path.commonpath([str(root), os.path.realpath(path)]) != str(root):
            return False
    except ValueError:
        return False
    if path.suffix.lower() not in _LANGUAGE_BY_EXTENSION:
        return False
    if path.name in _SKIPPED_FILES:
        return False
    relative = path.relative_to(root)
    if any(part in _SKIPPED_DIRS for part in relative.parts[:-1]):
        return False
    if path.name.rfind(".") > 0 and path.suffix.lower() in _BINARY_EXTENSIONS:
        return False
    try:
        return path.stat().st_size <= MAX_FILE_BYTES
    except OSError:
        return False


def _strip_src_layout(parts: list[str]) -> list[str]:
    """Drop ``src``-layout prefixes so module names match import names.

    ``packages/<pkg>/src/<pkg>/...`` (the setuptools src layout used by
    ``packages/veraxi-cli``), a leading ``src/``, and ``<pkg>/src/``
    all address the same importable package without the ``src``
    segment: ``packages/veraxi-cli/src/veraxi/cli/main.py`` is imported
    as ``veraxi.cli.main``, not ``packages.veraxi-cli.src.veraxi...``.
    """
    if len(parts) >= 4 and parts[0] == "packages" and parts[2] == "src":
        return parts[3:]
    if len(parts) >= 2 and parts[0] == "src":
        return parts[1:]
    if len(parts) >= 3 and parts[1] == "src":
        return parts[2:]
    return parts


def _module_qualified_name(relative_path: str) -> str:
    """Dotted module name for a Python file, or path-based name otherwise."""
    suffix = Path(relative_path).suffix.lower()
    stem = relative_path[: -len(suffix)] if suffix else relative_path
    parts = [part for part in stem.replace("\\", "/").split("/") if part]
    parts = _strip_src_layout(parts)
    if suffix == ".py":
        # Python identifiers cannot contain "-": a hyphenated directory
        # on disk is imported with underscores, when it is importable.
        parts = [part.replace("-", "_") for part in parts]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


# ---------------------------------------------------------------------------
# Python parsing (stdlib ast)
# ---------------------------------------------------------------------------


from backend.ingestion.code_graph_python import (  # noqa: E402, F401
    _parse_python_file,
    _pre_scan_python,
    _PythonFileParser,
)

# ---------------------------------------------------------------------------

_IMPORT_PATTERNS = (
    re.compile(r"""^\s*import\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]"""),
    re.compile(r"""^\s*export\s+[^'"]*?\s+from\s+['"]([^'"]+)['"]"""),
    re.compile(r"""\brequire\(\s*['"]([^'"]+)['"]\s*\)"""),
)
_CLASS_PATTERN = re.compile(
    r"\bclass\s+([A-Za-z_$][\w$]*)(?:\s+extends\s+([A-Za-z_$][\w$.]*))?"
)
_JS_FUNCTION_PATTERNS = (
    re.compile(r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\("),
    re.compile(
        r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?"
        r"(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>"
    ),
    re.compile(
        r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?function\b"
    ),
)
# Dart-style declaration: a return-type token, then a name, then "(...) {".
_DART_FUNCTION_PATTERN = re.compile(
    r"^\s*(?:[\w<>\[\],?]+\s+)+([A-Za-z_]\w*)\s*\([^;{}]*\)\s*(?:async\s*\*?\s*)?\{"
)
_NON_FUNCTION_NAMES = {
    "if", "for", "while", "switch", "catch", "return", "else", "do",
    "class", "import", "export", "new", "throw",
}


# ---------------------------------------------------------------------------
# Tree-sitter multi-language parser (JS/TS, Go, Rust, Java, Dart)
# ---------------------------------------------------------------------------

_TS_CLASS_TYPES = {
    "class_declaration",
    "class_definition",
    "class_specifier",
    "interface_declaration",
    "struct_item",
    "struct_specifier",
    "enum_item",
    "trait_item",
    "mixin_declaration",
    "extension_declaration",
    "class",
    "module",
}
_TS_FUNC_TYPES = {
    "function_declaration",
    "function_definition",
    "method_declaration",
    "method_definition",
    "function_item",
    "function_signature",
    "method_signature",
    "method",
}
_TS_IMPORT_TYPES = {
    "import_statement",
    "import_declaration",
    "import_spec",
    "import_or_export",
    "part_directive",
    "part_of_directive",
    "use_declaration",
    "preproc_include",
    "using_directive",
    "import_header",
}
_TS_CALL_TYPES = {
    "call_expression",
    "method_invocation",
}


# ---------------------------------------------------------------------------
# Language parsers & resolvers (extracted into cohesive submodules)
# ---------------------------------------------------------------------------
from backend.ingestion.code_graph_dart import (  # noqa: E402, F401
    _dart_collect_calls_in_children,
    _dart_extract_directive,
    _dart_find_method,
    _dart_is_arg_selector,
    _dart_reachable_files,
    _dart_resolve_call,
    _dart_selector_member,
    _DartDirective,
    _DartFileContext,
    _DartPendingCall,
    _discover_dart_package_roots,
    _resolve_dart_builder,
    _resolve_dart_uri,
)
from backend.ingestion.code_graph_declared import (  # noqa: E402, F401
    _declared_function_name,
    _handle_declared_class,
    _parse_declared_file,
    _record_declared_function,
    _record_declared_imports,
)
from backend.ingestion.code_graph_treesitter import (  # noqa: E402, F401
    _parse_treesitter_file,
    _ts_child_name,
    _ts_extract_call_target,
    _ts_extract_import_targets,
    _ts_extract_superclasses,
    _ts_language_name,
    _ts_node_text,
)
from backend.ingestion.code_graph_ts_go import (  # noqa: E402, F401
    _discover_go_module_prefix,
    _discover_tsconfig_paths,
    _GoFileContext,
    _GoPendingCall,
    _probe_ts_candidate,
    _resolve_go_builder,
    _resolve_ts_builder,
    _resolve_ts_specifier,
    _strip_jsonc,
    _ts_extract_export_stmt,
    _ts_extract_import_stmt,
    _ts_find_method,
    _ts_lookup_exported,
    _ts_resolve_symbol_in_ctx,
    _TsJsFileContext,
    _TsJsImport,
    _TsJsPendingCall,
    _TsJsReexport,
)

# ---------------------------------------------------------------------------
# Repo walking / public parse entry point
# ---------------------------------------------------------------------------


def _parse_one_file(builder: _GraphBuilder, root_path: Path, path: Path) -> None:
    """Parse a single file into ``builder`` (file + module nodes, edges).

    Shared by :func:`parse_repo` (every file in the tree) and
    :func:`parse_files` (an explicit subset, for incremental updates),
    so both produce identical nodes/edges for the same file content.
    The caller guarantees ``path`` passed :func:`_is_parseable_file`.
    """
    relative_path = path.relative_to(root_path).as_posix()
    language = _LANGUAGE_BY_EXTENSION[path.suffix.lower()]
    module_qn = _module_qualified_name(relative_path)
    file_node = builder.add_node(
        CodeNode(
            label="CodeFile",
            name=path.name,
            qualified_name=relative_path,
            path=relative_path,
            line=1,
            language=language,
        )
    )
    module_node = builder.add_node(
        CodeNode(
            label="CodeModule",
            name=module_qn.rsplit(".", 1)[-1] if module_qn else path.stem,
            qualified_name=module_qn,
            path=relative_path,
            line=1,
            language=language,
        )
    )
    builder.add_edge("DEFINES", file_node, module_qn, "CodeModule")
    if language == "python":
        _parse_python_file(builder, file_node, module_node, path, relative_path)
    elif not _parse_treesitter_file(
        builder, module_node, path, relative_path, language
    ):
        _parse_declared_file(
            builder, file_node, module_node, path, relative_path, language
        )


ProgressCallback = Callable[[str, str], None]

_SHARD_PARSE_THRESHOLD = 200


def collect_parseable_files(root_path: Path) -> list[Path]:
    """Return sorted parseable source files under ``root_path``."""
    if not root_path.is_dir():
        return []
    return [
        path
        for path in sorted(root_path.rglob("*"))
        if path.is_file() and _is_parseable_file(path, root_path)
    ]


def _emit_parse_progress(
    progress_callback: ProgressCallback | None,
    done: int,
    total: int,
) -> None:
    if progress_callback is None or total <= 0:
        return
    step = max(1, total // 20)
    if done == 1 or done == total or done % step == 0:
        progress_callback("parsing", f"Parsing {done}/{total} files…")


def _parse_shard_builder(
    root_path: Path, files: list[Path], repo_key: str
) -> _GraphBuilder:
    builder = _GraphBuilder(repo_key=repo_key)
    for path in files:
        _parse_one_file(builder, root_path, path)
    return builder


def _parse_shard(
    root_path: Path, files: list[Path], repo_key: str
) -> CodeGraph:
    builder = _parse_shard_builder(root_path, files, repo_key)
    builder.dart_package_roots = _discover_dart_package_roots(root_path)
    builder.tsconfig_paths = _discover_tsconfig_paths(root_path)
    builder.go_module_prefix = _discover_go_module_prefix(root_path)
    builder.tsconfig_paths = _discover_tsconfig_paths(root_path)
    builder.go_module_prefix = _discover_go_module_prefix(root_path)
    return builder.build()


def _merge_shard_builders(
    builders: list[_GraphBuilder],
    repo_key: str,
    dart_package_roots: dict[str, str],
    tsconfig_paths: tuple[str, dict[str, list[str]]] = ("", {}),
    go_module_prefix: str | None = None,
) -> CodeGraph:
    merged = _GraphBuilder(repo_key=repo_key)
    merged.dart_package_roots = dart_package_roots
    merged.tsconfig_paths = tsconfig_paths
    merged.go_module_prefix = go_module_prefix
    for shard in builders:
        for node in shard.nodes.values():
            merged.add_node(node)
        for key, edge in shard.edges.items():
            merged.edges.setdefault(key, edge)
        merged.symbol_aliases.update(shard.symbol_aliases)
        merged.dart_contexts.update(shard.dart_contexts)
        merged.ts_contexts.update(shard.ts_contexts)
        merged.go_contexts.update(shard.go_contexts)
    return merged.build()


def parse_repo(
    root: str | Path,
    repo_key: str | None = None,
    progress_callback: ProgressCallback | None = None,
) -> CodeGraph:
    """Parse the repo tree at ``root`` into an in-memory :class:`CodeGraph`.

    Pure: no database or network access. Paths on nodes are relative to
    ``root`` (POSIX separators) so results are machine-independent.
    Every node/edge is stamped with ``repo_key`` — derived from
    ``root`` via :func:`derive_repo_key` when not given (that probe
    reads the checkout's local git config only).
    """
    root_path = Path(os.path.realpath(root))
    resolved_key = derive_repo_key(root_path) if repo_key is None else repo_key
    files = collect_parseable_files(root_path)
    total = len(files)
    if total == 0:
        return _GraphBuilder(repo_key=resolved_key).build()

    dart_package_roots = _discover_dart_package_roots(root_path)
    tsconfig_paths = _discover_tsconfig_paths(root_path)
    go_module_prefix = _discover_go_module_prefix(root_path)
    if total >= _SHARD_PARSE_THRESHOLD:
        workers = min(4, os.cpu_count() or 2)
        chunk_size = max(1, (total + workers - 1) // workers)
        shards_input = [
            files[i : i + chunk_size] for i in range(0, total, chunk_size)
        ]
        _emit_parse_progress(progress_callback, 1, total)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(_parse_shard_builder, root_path, shard, resolved_key)
                for shard in shards_input
            ]
            shard_builders: list[_GraphBuilder] = []
            completed_files = 0
            for shard, fut in zip(shards_input, futures, strict=True):
                shard_builders.append(fut.result())
                completed_files += len(shard)
                _emit_parse_progress(progress_callback, completed_files, total)
        return _merge_shard_builders(
            shard_builders, resolved_key, dart_package_roots, tsconfig_paths, go_module_prefix
        )

    builder = _GraphBuilder(repo_key=resolved_key)
    builder.dart_package_roots = dart_package_roots
    builder.tsconfig_paths = tsconfig_paths
    builder.go_module_prefix = go_module_prefix
    for idx, path in enumerate(files, 1):
        _parse_one_file(builder, root_path, path)
        _emit_parse_progress(progress_callback, idx, total)
    return builder.build()


def parse_files(
    root: str | Path,
    relative_paths: list[str],
    known_target_labels: dict[str, str] | None = None,
    repo_key: str | None = None,
) -> CodeGraph:
    """Parse exactly ``relative_paths`` of the repo at ``root``.

    The per-file counterpart of :func:`parse_repo`, used by the
    incremental updater: paths that are missing (deleted files) or no
    longer parseable are skipped, so the result holds only the nodes
    and edges the listed files currently produce. ``known_target_labels``
    seeds edge target-label correction with the labels of nodes that
    exist outside this subset (see :class:`_GraphBuilder`).
    """
    root_path = Path(os.path.realpath(root))
    builder = _GraphBuilder(
        known_target_labels=known_target_labels,
        repo_key=derive_repo_key(root_path) if repo_key is None else repo_key,
    )
    builder.dart_package_roots = _discover_dart_package_roots(root_path)
    builder.tsconfig_paths = _discover_tsconfig_paths(root_path)
    builder.go_module_prefix = _discover_go_module_prefix(root_path)
    if not root_path.is_dir():
        return builder.build()
    for relative_path in relative_paths:
        path = root_path / relative_path
        if not path.is_file() or not _is_parseable_file(path, root_path):
            continue
        _parse_one_file(builder, root_path, path)
    return builder.build()


# ---------------------------------------------------------------------------
# Git probes & index metadata (extracted into cohesive submodules)
# ---------------------------------------------------------------------------
from backend.ingestion.code_graph_git import (  # noqa: E402, F401
    _parse_name_status_z,
    _parse_porcelain_z,
    _run_git,
    derive_repo_key,
    git_changed_paths,
    git_head_sha,
    git_origin_repo,
    git_pull_ff_only,
)
from backend.ingestion.code_graph_meta import (  # noqa: E402
    INDEX_META_LABEL,
    find_index_meta_for_root,
    read_index_meta,
    write_index_meta,
)


def _load_config() -> Any:
    from backend.config import get_config

    return get_config()


# ---------------------------------------------------------------------------
# Neo4j writers & incremental updates (extracted into cohesive submodules)
# ---------------------------------------------------------------------------
from backend.ingestion.code_graph_incremental import (  # noqa: E402, F401
    _delete_nodes_for_paths,
    _delete_orphan_placeholders,
    apply_incremental_files,
    delete_repo_code_graph,
    load_stored_code_graph,
    plan_incremental_update,
    update_code_graph_incremental,
    update_repo_code_graph,
)
from backend.ingestion.code_graph_writer import (  # noqa: E402, F401
    MAX_INGEST_EDGES,
    MAX_INGEST_NODES,
    _collect_placeholder_nodes,
    _key_identifier,
    _write_code_graph_batched,
    _write_edge,
    _write_node,
    _write_placeholder_node,
    _write_repo_streaming,
    graph_from_payload,
    write_code_graph,
    write_parsed_code_graph,
    write_repo_code_graph,
    write_repo_code_graph_with_key,
)

__all__ = [
    "EDGE_TYPES",
    "INDEX_META_LABEL",
    "MAX_FILE_BYTES",
    "NODE_LABELS",
    "CodeEdge",
    "CodeGraph",
    "CodeNode",
    "apply_incremental_files",
    "delete_repo_code_graph",
    "derive_repo_key",
    "find_index_meta_for_root",
    "git_changed_paths",
    "git_head_sha",
    "git_origin_repo",
    "git_pull_ff_only",
    "graph_from_payload",
    "load_stored_code_graph",
    "parse_files",
    "parse_repo",
    "plan_incremental_update",
    "read_index_meta",
    "update_code_graph_incremental",
    "update_repo_code_graph",
    "write_code_graph",
    "write_index_meta",
    "write_parsed_code_graph",
    "write_repo_code_graph",
]
