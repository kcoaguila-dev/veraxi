"""TypeScript/JavaScript and Go import/export/call-graph resolution."""

from __future__ import annotations

import json
import logging
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from backend.ingestion.code_graph_dart import _ts_node_text

if TYPE_CHECKING:
    from backend.ingestion.code_graph import CodeNode, _GraphBuilder

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _TsJsImport:
    specifier: str
    named: dict[str, str]  # local_name -> remote_name
    namespace: str | None = None
    default_alias: str | None = None


@dataclass(frozen=True)
class _TsJsReexport:
    specifier: str
    named: dict[str, str]  # exported_name -> remote_name
    star: bool = False


@dataclass(frozen=True)
class _TsJsPendingCall:
    caller: CodeNode
    enclosing_class_qn: str | None
    receiver: str | None
    name: str
    var_types: dict[str, str]


@dataclass
class _TsJsFileContext:
    relative_path: str
    module_node: CodeNode
    imports: list[_TsJsImport] = field(default_factory=list)
    reexports: list[_TsJsReexport] = field(default_factory=list)
    top_defs: dict[str, tuple[str, str]] = field(default_factory=dict)
    classes: dict[str, str] = field(default_factory=dict)
    class_methods: dict[str, dict[str, str]] = field(default_factory=dict)
    pending_calls: list[_TsJsPendingCall] = field(default_factory=list)
    pending_inherits: list[tuple[CodeNode, str]] = field(default_factory=list)


@dataclass(frozen=True)
class _GoPendingCall:
    caller: CodeNode
    receiver: str | None
    name: str
    var_types: dict[str, str]


@dataclass
class _GoFileContext:
    relative_path: str
    package_dir: str
    module_node: CodeNode
    package_name: str = ""
    imports: dict[str, str] = field(default_factory=dict)
    top_defs: dict[str, tuple[str, str]] = field(default_factory=dict)
    structs: dict[str, str] = field(default_factory=dict)
    struct_methods: dict[str, dict[str, str]] = field(default_factory=dict)
    struct_methods_by_name: dict[str, dict[str, str]] = field(default_factory=dict)
    pending_calls: list[_GoPendingCall] = field(default_factory=list)


_TS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_GO_MOD_RE = re.compile(r"^\s*module\s+(\S+)", re.MULTILINE)
_JSONC_TOKEN_RE = re.compile(
    r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/',
    re.DOTALL,
)
_JSON_TRAILING_COMMA_RE = re.compile(r",\s*([\]}])")


def _strip_jsonc(raw: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        tok = match.group(0)
        return tok if tok.startswith('"') else ""

    no_comments = _JSONC_TOKEN_RE.sub(_replace, raw)
    return _JSON_TRAILING_COMMA_RE.sub(r"\1", no_comments)


def _discover_tsconfig_paths(root_path: Path) -> tuple[str, dict[str, list[str]]]:
    """Read compilerOptions.baseUrl and paths from tsconfig.json/jsconfig.json."""
    for name in ("tsconfig.json", "jsconfig.json"):
        cfg = root_path / name
        if not cfg.is_file():
            continue
        try:
            raw = cfg.read_text(encoding="utf-8", errors="replace")
            data = json.loads(_strip_jsonc(raw))
        except (OSError, ValueError) as exc:
            logger.debug("Skipping unreadable %s: %s", name, exc)
            continue
        if not isinstance(data, dict):
            continue
        opts = data.get("compilerOptions") or {}
        if not isinstance(opts, dict):
            continue
        base_url = str(opts.get("baseUrl") or ".").strip().strip("./")
        raw_paths = opts.get("paths") or {}
        paths: dict[str, list[str]] = {}
        if isinstance(raw_paths, dict):
            for pat, targets in raw_paths.items():
                if isinstance(pat, str) and isinstance(targets, list):
                    paths[pat] = [str(t) for t in targets if isinstance(t, str)]
        return base_url, paths
    return "", {}


def _discover_go_module_prefix(root_path: Path) -> str | None:
    """Read the module path from root go.mod, or None."""
    go_mod = root_path / "go.mod"
    if not go_mod.is_file():
        return None
    try:
        text = go_mod.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = _GO_MOD_RE.search(text)
    return m.group(1).strip() if m else None


def _probe_ts_candidate(candidate: str, known_paths: set[str]) -> str | None:
    clean = candidate.lstrip("./")
    if clean in known_paths:
        return clean
    for js_ext, ts_exts in (
        (".js", (".ts", ".tsx")),
        (".jsx", (".tsx", ".ts")),
        (".mjs", (".mts", ".ts")),
        (".cjs", (".cts", ".ts")),
    ):
        if clean.endswith(js_ext):
            stem = clean[: -len(js_ext)]
            for ts_ext in ts_exts:
                if f"{stem}{ts_ext}" in known_paths:
                    return f"{stem}{ts_ext}"
    for ext in _TS_EXTENSIONS:
        if f"{clean}{ext}" in known_paths:
            return f"{clean}{ext}"
    for ext in _TS_EXTENSIONS:
        if f"{clean}/index{ext}" in known_paths:
            return f"{clean}/index{ext}"
    return None


def _resolve_ts_specifier(
    specifier: str,
    importer_rel: str,
    known_paths: set[str],
    tsconfig: tuple[str, dict[str, list[str]]],
) -> str | None:
    if not specifier:
        return None
    if specifier.startswith("."):
        base_dir = Path(importer_rel).parent
        joined = posixpath.normpath((base_dir / specifier).as_posix())
        return _probe_ts_candidate(joined, known_paths)
    base_url, paths_map = tsconfig
    for pat, targets in paths_map.items():
        if "*" in pat:
            prefix, suffix = pat.split("*", 1)
            if specifier.startswith(prefix) and specifier.endswith(suffix):
                star_val = specifier[len(prefix) : len(specifier) - len(suffix) if suffix else None]
                for target in targets:
                    mapped = target.replace("*", star_val)
                    if base_url:
                        mapped = posixpath.normpath(f"{base_url}/{mapped}")
                    hit = _probe_ts_candidate(mapped, known_paths)
                    if hit:
                        return hit
        elif specifier == pat:
            for target in targets:
                mapped = posixpath.normpath(f"{base_url}/{target}" if base_url else target)
                hit = _probe_ts_candidate(mapped, known_paths)
                if hit:
                    return hit
    return None


def _ts_extract_named_imports(sub: Any, source: bytes, named: dict[str, str]) -> None:
    for spec in sub.children:
        if spec.type != "import_specifier":
            continue
        name_n = spec.child_by_field_name("name")
        alias_n = spec.child_by_field_name("alias")
        if name_n is not None:
            remote = _ts_node_text(name_n, source).strip()
            local = _ts_node_text(alias_n, source).strip() if alias_n is not None else remote
            named[local] = remote


def _ts_extract_import_stmt(node: Any, source: bytes) -> _TsJsImport | None:
    specifier = ""
    for child in node.children:
        if child.type in ("string", "string_literal"):
            specifier = _ts_node_text(child, source).strip().strip("'\"`")
    if not specifier:
        return None
    named: dict[str, str] = {}
    namespace: str | None = None
    default_alias: str | None = None
    for child in node.children:
        if child.type != "import_clause":
            continue
        for sub in child.children:
            if sub.type == "identifier":
                default_alias = _ts_node_text(sub, source).strip()
            elif sub.type == "namespace_import":
                ids = [_ts_node_text(c, source).strip() for c in sub.children if c.type == "identifier"]
                if ids:
                    namespace = ids[-1]
            elif sub.type == "named_imports":
                _ts_extract_named_imports(sub, source, named)
    return _TsJsImport(specifier=specifier, named=named, namespace=namespace, default_alias=default_alias)


def _ts_extract_export_stmt(node: Any, source: bytes) -> _TsJsReexport | None:
    specifier = ""
    for child in node.children:
        if child.type in ("string", "string_literal"):
            specifier = _ts_node_text(child, source).strip().strip("'\"`")
    if not specifier:
        return None
    named: dict[str, str] = {}
    star = False
    for child in node.children:
        if child.type == "*" or _ts_node_text(child, source).strip() == "*":
            star = True
        elif child.type == "export_clause":
            for spec in child.children:
                if spec.type != "export_specifier":
                    continue
                name_n = spec.child_by_field_name("name")
                alias_n = spec.child_by_field_name("alias")
                if name_n is not None:
                    remote = _ts_node_text(name_n, source).strip()
                    exported = _ts_node_text(alias_n, source).strip() if alias_n is not None else remote
                    named[exported] = remote
    return _TsJsReexport(specifier=specifier, named=named, star=star)


def _ts_lookup_exported(
    file_path: str,
    symbol_name: str,
    contexts: dict[str, _TsJsFileContext],
    tsconfig: tuple[str, dict[str, list[str]]],
    visited: set[tuple[str, str]],
) -> tuple[str, str] | None:
    if (file_path, symbol_name) in visited:
        return None
    visited.add((file_path, symbol_name))
    ctx = contexts.get(file_path)
    if ctx is None:
        return None
    if symbol_name in ctx.top_defs:
        return ctx.top_defs[symbol_name]
    known = set(contexts)
    for reexp in ctx.reexports:
        target_path = _resolve_ts_specifier(reexp.specifier, file_path, known, tsconfig)
        if not target_path:
            continue
        if symbol_name in reexp.named:
            hit = _ts_lookup_exported(target_path, reexp.named[symbol_name], contexts, tsconfig, visited)
            if hit:
                return hit
        if reexp.star:
            hit = _ts_lookup_exported(target_path, symbol_name, contexts, tsconfig, visited)
            if hit:
                return hit
    return None


def _ts_find_method(
    class_qn: str,
    method_name: str,
    contexts: dict[str, _TsJsFileContext],
    resolved_bases: dict[str, list[str]],
    visited: set[str] | None = None,
) -> str | None:
    seen = visited if visited is not None else set()
    if class_qn in seen:
        return None
    seen.add(class_qn)
    for ctx in contexts.values():
        methods = ctx.class_methods.get(class_qn)
        if methods and method_name in methods:
            return methods[method_name]
    for base_qn in resolved_bases.get(class_qn, ()):
        hit = _ts_find_method(base_qn, method_name, contexts, resolved_bases, seen)
        if hit:
            return hit
    return None


def _ts_resolve_symbol_in_ctx(
    ctx: _TsJsFileContext,
    name: str,
    contexts: dict[str, _TsJsFileContext],
    tsconfig: tuple[str, dict[str, list[str]]],
) -> tuple[str, str] | None:
    if name in ctx.top_defs:
        return ctx.top_defs[name]
    known = set(contexts)
    for imp in ctx.imports:
        target_path = _resolve_ts_specifier(imp.specifier, ctx.relative_path, known, tsconfig)
        if not target_path:
            continue
        if name in imp.named:
            hit = _ts_lookup_exported(target_path, imp.named[name], contexts, tsconfig, set())
            if hit:
                return hit
        if name == imp.default_alias:
            hit = _ts_lookup_exported(target_path, "default", contexts, tsconfig, set())
            if hit:
                return hit
    return None


def _resolve_ts_call_target(
    ctx: Any,
    call: Any,
    contexts: dict[str, Any],
    known: set[str],
    tsconfig: Any,
    resolved_bases: dict[str, list[str]],
) -> tuple[str, str] | None:
    if call.receiver in ("this", "super") and call.enclosing_class_qn:
        m_qn = _ts_find_method(call.enclosing_class_qn, call.name, contexts, resolved_bases)
        return (m_qn, "Function") if m_qn else None
    if call.receiver and call.receiver in call.var_types:
        cls_name = call.var_types[call.receiver]
        cls_resolved = _ts_resolve_symbol_in_ctx(ctx, cls_name, contexts, tsconfig)
        if cls_resolved and cls_resolved[1] == "Class":
            m_qn = _ts_find_method(cls_resolved[0], call.name, contexts, resolved_bases)
            return (m_qn, "Function") if m_qn else None
        return None
    if call.receiver:
        for imp in ctx.imports:
            if imp.namespace == call.receiver:
                target_path = _resolve_ts_specifier(imp.specifier, ctx.relative_path, known, tsconfig)
                if target_path:
                    return _ts_lookup_exported(target_path, call.name, contexts, tsconfig, set())
                return None
        return None
    target = _ts_resolve_symbol_in_ctx(ctx, call.name, contexts, tsconfig)
    if target is None and call.enclosing_class_qn:
        m_qn = _ts_find_method(call.enclosing_class_qn, call.name, contexts, resolved_bases)
        if m_qn:
            return (m_qn, "Function")
    return target


def _resolve_ts_builder(builder: _GraphBuilder) -> None:
    contexts = builder.ts_contexts
    tsconfig = builder.tsconfig_paths
    known = set(contexts)
    for ctx in contexts.values():
        for imp in ctx.imports:
            target_path = _resolve_ts_specifier(imp.specifier, ctx.relative_path, known, tsconfig)
            if target_path and target_path in contexts:
                builder.add_edge("IMPORTS", ctx.module_node, contexts[target_path].module_node.qualified_name, "CodeModule")
        for reexp in ctx.reexports:
            target_path = _resolve_ts_specifier(reexp.specifier, ctx.relative_path, known, tsconfig)
            if target_path and target_path in contexts:
                builder.add_edge("IMPORTS", ctx.module_node, contexts[target_path].module_node.qualified_name, "CodeModule")

    resolved_bases: dict[str, list[str]] = {}
    for ctx in contexts.values():
        for class_node, base_name in ctx.pending_inherits:
            resolved = _ts_resolve_symbol_in_ctx(ctx, base_name, contexts, tsconfig)
            if resolved and resolved[1] == "Class":
                builder.add_edge("INHERITS", class_node, resolved[0], "Class")
                resolved_bases.setdefault(class_node.qualified_name, []).append(resolved[0])

    for ctx in contexts.values():
        for call in ctx.pending_calls:
            target = _resolve_ts_call_target(ctx, call, contexts, known, tsconfig, resolved_bases)
            if target is not None:
                builder.add_edge("CALLS", call.caller, target[0], target[1])


def _go_find_struct_method(
    by_pkg_dir: dict[str, list[_GoFileContext]],
    pkg_dir: str,
    struct_name: str,
    method_name: str,
) -> str | None:
    for fctx in by_pkg_dir.get(pkg_dir, ()):
        struct_qn = fctx.structs.get(struct_name)
        if not struct_qn:
            continue
        for mctx in by_pkg_dir.get(pkg_dir, ()):
            methods = mctx.struct_methods.get(struct_qn)
            if methods and method_name in methods:
                return methods[method_name]
    for mctx in by_pkg_dir.get(pkg_dir, ()):
        by_name = mctx.struct_methods_by_name.get(struct_name)
        if by_name and method_name in by_name:
            return by_name[method_name]
    return None


def _go_pkg_dir_for_import(mod_prefix: str | None, import_path: str) -> str | None:
    if mod_prefix and import_path == mod_prefix:
        return "."
    if mod_prefix and import_path.startswith(mod_prefix + "/"):
        return import_path[len(mod_prefix) + 1 :]
    return None


def _go_find_in_pkg(
    by_pkg_dir: dict[str, list[_GoFileContext]], pkg_dir: str, sym: str
) -> tuple[str, str] | None:
    for fctx in by_pkg_dir.get(pkg_dir, ()):
        if sym in fctx.top_defs:
            return fctx.top_defs[sym]
    return None


def _resolve_go_call_target(
    ctx: _GoFileContext,
    call: Any,
    by_pkg_dir: dict[str, list[_GoFileContext]],
    mod_prefix: str | None,
) -> tuple[str, str] | None:
    if call.receiver is None:
        return _go_find_in_pkg(by_pkg_dir, ctx.package_dir, call.name)
    if call.receiver in call.var_types:
        type_ref = call.var_types[call.receiver]
        if "." in type_ref:
            pkg_alias, struct_name = type_ref.split(".", 1)
            resolved_imp = ctx.imports.get(pkg_alias)
            pkg_dir = _go_pkg_dir_for_import(mod_prefix, resolved_imp) if resolved_imp else None
            target_qn = _go_find_struct_method(by_pkg_dir, pkg_dir, struct_name, call.name) if pkg_dir else None
        else:
            target_qn = _go_find_struct_method(by_pkg_dir, ctx.package_dir, type_ref, call.name)
        return (target_qn, "Function") if target_qn else None
    if call.receiver in ctx.imports:
        pkg_dir = _go_pkg_dir_for_import(mod_prefix, ctx.imports[call.receiver])
        return _go_find_in_pkg(by_pkg_dir, pkg_dir, call.name) if pkg_dir else None
    return None


def _resolve_go_builder(builder: _GraphBuilder) -> None:
    contexts = builder.go_contexts
    by_pkg_dir: dict[str, list[_GoFileContext]] = {}
    for ctx in contexts.values():
        by_pkg_dir.setdefault(ctx.package_dir, []).append(ctx)
    mod_prefix = builder.go_module_prefix

    for ctx in contexts.values():
        resolved_raw_imports: set[tuple[str, str]] = set()
        for imp_path in ctx.imports.values():
            pkg_dir = _go_pkg_dir_for_import(mod_prefix, imp_path)
            if pkg_dir and pkg_dir in by_pkg_dir:
                resolved_raw_imports.add((ctx.module_node.qualified_name, imp_path))
                for target_ctx in by_pkg_dir[pkg_dir]:
                    builder.add_edge("IMPORTS", ctx.module_node, target_ctx.module_node.qualified_name, "CodeModule")
        for src_qn, imp_path in resolved_raw_imports:
            builder.edges.pop(("IMPORTS", src_qn, imp_path), None)
        for call in ctx.pending_calls:
            resolved = _resolve_go_call_target(ctx, call, by_pkg_dir, mod_prefix)
            if resolved:
                builder.add_edge("CALLS", call.caller, resolved[0], resolved[1])


