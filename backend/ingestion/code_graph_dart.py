"""Dart URI resolution, pubspec package discovery, and call-graph resolution."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from backend.ingestion.code_graph import _NON_FUNCTION_NAMES, _SKIPPED_DIRS

if TYPE_CHECKING:
    from backend.ingestion.code_graph import CodeNode, _GraphBuilder

logger = logging.getLogger(__name__)


def _ts_node_text(node: Any, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _ts_extract_import_targets(node: Any, source: bytes) -> list[str]:
    targets: list[str] = []
    for child in node.children:
        if child.type in ("string", "string_literal", "interpreted_string_literal", "uri"):
            raw = _ts_node_text(child, source).strip().strip("'\"`")
            if raw:
                targets.append(raw)
        elif child.children:
            targets.extend(_ts_extract_import_targets(child, source))
    return targets


@dataclass(frozen=True)
class _DartDirective:
    uri: str
    alias: str | None
    kind: str  # "import" | "export" | "part" | "part_of"


@dataclass(frozen=True)
class _DartPendingCall:
    caller: CodeNode
    enclosing_class_qn: str | None
    receiver: str | None
    name: str


@dataclass
class _DartFileContext:
    relative_path: str
    module_node: CodeNode
    directives: list[_DartDirective] = field(default_factory=list)
    top_defs: dict[str, tuple[str, str]] = field(default_factory=dict)
    classes: dict[str, str] = field(default_factory=dict)
    class_methods: dict[str, dict[str, str]] = field(default_factory=dict)
    pending_calls: list[_DartPendingCall] = field(default_factory=list)
    pending_inherits: list[tuple[CodeNode, str]] = field(default_factory=list)


_DART_PUBSPEC_NAME_RE = re.compile(r"^\s*name\s*:\s*([A-Za-z0-9_]+)\b", re.MULTILINE)


def _discover_dart_package_roots(root_path: Path) -> dict[str, str]:
    """Map Dart package names from ``pubspec.yaml`` to their ``lib`` dir."""
    roots: dict[str, str] = {}
    candidates = [root_path / "pubspec.yaml"]
    try:
        for entry in root_path.iterdir():
            if entry.is_dir() and entry.name not in _SKIPPED_DIRS:
                candidates.append(entry / "pubspec.yaml")
    except OSError:
        pass
    for pubspec in candidates:
        if not pubspec.is_file():
            continue
        try:
            text = pubspec.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        match = _DART_PUBSPEC_NAME_RE.search(text)
        if not match:
            continue
        pkg_name = match.group(1)
        rel_dir = pubspec.parent.relative_to(root_path).as_posix()
        lib_prefix = "lib" if rel_dir == "." else f"{rel_dir}/lib"
        roots.setdefault(pkg_name, lib_prefix)
    return roots


def _resolve_dart_uri(
    uri: str,
    current_rel_path: str,
    package_roots: dict[str, str],
    known_paths: set[str],
) -> str | None:
    """Resolve a Dart import/export/part URI to a parsed repo-relative path."""
    if not uri or uri.startswith("dart:"):
        return None
    if uri.startswith("package:"):
        rest = uri[len("package:") :]
        if "/" not in rest:
            return None
        pkg_name, sub_path = rest.split("/", 1)
        lib_prefix = package_roots.get(pkg_name)
        if lib_prefix is None:
            return None
        candidate = f"{lib_prefix}/{sub_path}"
        return candidate if candidate in known_paths else None
    base_dir = Path(current_rel_path).parent
    joined = (base_dir / uri).as_posix()
    # Normalize '..' segments lexically
    parts: list[str] = []
    for seg in joined.split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(seg)
    candidate = "/".join(parts)
    return candidate if candidate in known_paths else None


def _dart_extract_directive(node: Any, source: bytes) -> _DartDirective | None:
    """Extract a Dart import/export/part directive with optional ``as`` alias."""
    uris = _ts_extract_import_targets(node, source)
    if not uris:
        return None
    uri = uris[0]
    if node.type == "part_directive":
        return _DartDirective(uri=uri, alias=None, kind="part")
    if node.type == "part_of_directive":
        return _DartDirective(uri=uri, alias=None, kind="part_of")
    text = _ts_node_text(node, source)
    kind = "export" if re.search(r"\bexport\b", text) else "import"
    alias_match = re.search(r"\bas\s+([A-Za-z_]\w*)\b", text)
    alias = alias_match.group(1) if alias_match else None
    return _DartDirective(uri=uri, alias=alias, kind=kind)


def _dart_is_arg_selector(node: Any) -> bool:
    return node.type == "selector" and any(c.type == "argument_part" for c in node.children)


def _dart_selector_member(node: Any, source: bytes) -> str | None:
    if node.type != "selector":
        return None
    for child in node.children:
        if child.type in ("unconditional_assignable_selector", "conditional_assignable_selector"):
            for sub in child.children:
                if sub.type == "identifier":
                    return _ts_node_text(sub, source).strip()
    return None


def _dart_collect_calls_in_children(
    children: list[Any],
    source: bytes,
    caller: CodeNode,
    enclosing_class_qn: str | None,
    out: list[_DartPendingCall],
) -> None:
    """Scan sibling AST nodes for ``id(...)``, ``this.m(...)``, ``recv.fn(...)``."""
    idx = 0
    count = len(children)
    while idx < count:
        head = children[idx]
        if head.type in ("identifier", "this") and idx + 1 < count:
            head_text = "this" if head.type == "this" else _ts_node_text(head, source).strip()
            nxt = children[idx + 1]
            if head.type == "identifier" and _dart_is_arg_selector(nxt):
                if head_text not in _NON_FUNCTION_NAMES:
                    out.append(_DartPendingCall(caller, enclosing_class_qn, None, head_text))
                idx += 2
                continue
            member = _dart_selector_member(nxt, source)
            if member and idx + 2 < count and _dart_is_arg_selector(children[idx + 2]):
                out.append(_DartPendingCall(caller, enclosing_class_qn, head_text, member))
                idx += 3
                continue
        idx += 1


def _dart_reachable_files(
    start_path: str,
    contexts: dict[str, _DartFileContext],
    resolved_uris: dict[tuple[str, str], str],
    *,
    include_imports: bool = True,
) -> list[str]:
    """Return parsed Dart file paths reachable via imports/exports/parts."""
    visited: set[str] = {start_path}
    ordered: list[str] = []
    queue: list[tuple[str, bool]] = [(start_path, True)]
    while queue:
        cur_path, allow_imports = queue.pop(0)
        ctx = contexts.get(cur_path)
        if ctx is None:
            continue
        for directive in ctx.directives:
            if directive.kind == "import" and not (include_imports and allow_imports):
                continue
            target_path = resolved_uris.get((cur_path, directive.uri))
            if target_path and target_path not in visited:
                visited.add(target_path)
                ordered.append(target_path)
                # Follow transitive exports and parts, not transitive imports.
                queue.append((target_path, False))
    return ordered


def _dart_find_method(
    class_qn: str,
    method_name: str,
    contexts: dict[str, _DartFileContext],
    resolved_bases: dict[str, list[str]],
) -> str | None:
    """Resolve ``method_name`` on ``class_qn`` or its resolved base classes."""
    seen: set[str] = set()
    queue = [class_qn]
    while queue:
        cur = queue.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        for ctx in contexts.values():
            methods = ctx.class_methods.get(cur)
            if methods and method_name in methods:
                return methods[method_name]
        queue.extend(resolved_bases.get(cur, ()))
    return None


def _dart_resolve_receiver_call(
    call: _DartPendingCall,
    ctx: _DartFileContext,
    contexts: dict[str, _DartFileContext],
    resolved_uris: dict[tuple[str, str], str],
    resolved_bases: dict[str, list[str]],
) -> tuple[str, str] | None:
    assert call.receiver is not None
    for directive in ctx.directives:
        if directive.kind == "import" and directive.alias == call.receiver:
            target_path = resolved_uris.get((ctx.relative_path, directive.uri))
            if target_path is None:
                return None
            for cand_path in [
                target_path,
                *_dart_reachable_files(
                    target_path, contexts, resolved_uris, include_imports=False
                ),
            ]:
                cand_ctx = contexts.get(cand_path)
                if cand_ctx and call.name in cand_ctx.top_defs:
                    return cand_ctx.top_defs[call.name]
            return None
    # Static / factory call: ClassName.method(...)
    class_qn = ctx.classes.get(call.receiver)
    if class_qn is None:
        for rpath in _dart_reachable_files(ctx.relative_path, contexts, resolved_uris):
            rctx = contexts.get(rpath)
            if rctx and call.receiver in rctx.classes:
                class_qn = rctx.classes[call.receiver]
                break
    if class_qn:
        target = _dart_find_method(class_qn, call.name, contexts, resolved_bases)
        if target:
            return target, "Function"
    return None


def _dart_resolve_call(
    call: _DartPendingCall,
    ctx: _DartFileContext,
    contexts: dict[str, _DartFileContext],
    resolved_uris: dict[tuple[str, str], str],
    resolved_bases: dict[str, list[str]],
) -> tuple[str, str] | None:
    """Resolve one Dart call site conservatively; returns (target_qn, label) or None."""
    if call.receiver == "this":
        if not call.enclosing_class_qn:
            return None
        target = _dart_find_method(
            call.enclosing_class_qn, call.name, contexts, resolved_bases
        )
        return (target, "Function") if target else None

    if call.receiver is not None:
        return _dart_resolve_receiver_call(
            call, ctx, contexts, resolved_uris, resolved_bases
        )

    # Bare call: enclosing class -> same file -> reachable imported/exported/part files
    if call.enclosing_class_qn:
        target = _dart_find_method(
            call.enclosing_class_qn, call.name, contexts, resolved_bases
        )
        if target:
            return target, "Function"
    if call.name in ctx.top_defs:
        return ctx.top_defs[call.name]
    if call.name in ctx.classes:
        return ctx.classes[call.name], "Class"
    for rpath in _dart_reachable_files(ctx.relative_path, contexts, resolved_uris):
        rctx = contexts.get(rpath)
        if rctx is None:
            continue
        if call.name in rctx.top_defs:
            return rctx.top_defs[call.name]
        if call.name in rctx.classes:
            return rctx.classes[call.name], "Class"
    return None


def _resolve_dart_builder(builder: _GraphBuilder) -> None:
    """Resolve cross-file Dart IMPORTS, INHERITS, and CALLS in ``builder``."""
    contexts = builder.dart_contexts
    known_paths = set(contexts)
    resolved_uris: dict[tuple[str, str], str] = {}
    for rel_path, ctx in contexts.items():
        for directive in ctx.directives:
            target = _resolve_dart_uri(
                directive.uri, rel_path, builder.dart_package_roots, known_paths
            )
            if target is not None:
                resolved_uris[(rel_path, directive.uri)] = target
                if directive.kind in ("import", "export"):
                    target_mod_qn = contexts[target].module_node.qualified_name
                    old_key = ("IMPORTS", ctx.module_node.qualified_name, directive.uri)
                    builder.edges.pop(old_key, None)
                    builder.add_edge("IMPORTS", ctx.module_node, target_mod_qn, "CodeModule")

    resolved_bases: dict[str, list[str]] = {}
    for rel_path, ctx in contexts.items():
        reachable = _dart_reachable_files(rel_path, contexts, resolved_uris)
        for class_node, base_name in ctx.pending_inherits:
            base_qn = ctx.classes.get(base_name)
            if base_qn is None:
                for rpath in reachable:
                    rctx = contexts.get(rpath)
                    if rctx and base_name in rctx.classes:
                        base_qn = rctx.classes[base_name]
                        break
            if base_qn is not None:
                old_key = ("INHERITS", class_node.qualified_name, base_name)
                builder.edges.pop(old_key, None)
                builder.add_edge("INHERITS", class_node, base_qn, "Class")
                resolved_bases.setdefault(class_node.qualified_name, []).append(base_qn)

    for ctx in contexts.values():
        for call in ctx.pending_calls:
            resolved = _dart_resolve_call(
                call, ctx, contexts, resolved_uris, resolved_bases
            )
            if resolved is not None:
                target_qn, target_label = resolved
                builder.add_edge("CALLS", call.caller, target_qn, target_label)
