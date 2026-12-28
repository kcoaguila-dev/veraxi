"""Tree-sitter multi-language AST parser for JS/TS, Go, Rust, Java, Dart, C/C++."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from backend.ingestion.code_graph import (
    _NON_FUNCTION_NAMES,
    _TS_CALL_TYPES,
    _TS_CLASS_TYPES,
    _TS_FUNC_TYPES,
    _TS_IMPORT_TYPES,
    CodeNode,
)
from backend.ingestion.code_graph_dart import (
    _DartFileContext,
    _dart_collect_calls_in_children,
    _dart_extract_directive,
)
from backend.ingestion.code_graph_ts_go import (
    _GoFileContext,
    _GoPendingCall,
    _TsJsFileContext,
    _TsJsPendingCall,
    _ts_extract_export_stmt,
    _ts_extract_import_stmt,
)

if TYPE_CHECKING:
    from backend.ingestion.code_graph import _GraphBuilder

logger = logging.getLogger(__name__)


def _ts_language_name(path: Path, language: str) -> str:
    if path.suffix.lower() == ".tsx":
        return "tsx"
    return language


def _ts_node_text(node: Any, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _ts_child_name(node: Any, source: bytes) -> str | None:
    if node.type == "method_signature":
        for child in node.children:
            if child.type in ("function_signature", "factory_constructor_signature", "getter_signature", "setter_signature"):
                return _ts_child_name(child, source)
    if node.type == "factory_constructor_signature":
        ids = [_ts_node_text(c, source).strip() for c in node.children if c.type == "identifier"]
        return ids[-1] if ids else None
    name_node = node.child_by_field_name("name")
    if name_node is not None:
        return _ts_node_text(name_node, source).strip()
    for child in node.children:
        if child.type in (
            "identifier",
            "simple_identifier",
            "type_identifier",
            "property_identifier",
        ):
            return _ts_node_text(child, source).strip()
    return None


def _ts_extract_superclasses(node: Any, source: bytes) -> list[str]:
    """Extract base class/interface names from heritage/superclass children."""
    bases: list[str] = []
    for child in node.children:
        if child.type in ("type_identifier", "identifier") and node.type in (
            "extends_clause",
            "extends_type_clause",
            "implements_clause",
        ):
            val = _ts_node_text(child, source).strip()
            if val:
                bases.append(val)
        elif child.type in (
            "superclass",
            "class_heritage",
            "extends_clause",
            "extends_type_clause",
            "super_interfaces",
            "mixins",
            "interfaces",
        ):
            for sub in child.children:
                if sub.type in ("type_identifier", "identifier"):
                    val = _ts_node_text(sub, source).strip()
                    if val:
                        bases.append(val)
                elif sub.type in ("extends_clause", "type_identifier", "mixins", "interfaces"):
                    bases.extend(_ts_extract_superclasses(sub, source))
    return bases


def _ts_extract_import_targets(node: Any, source: bytes) -> list[str]:
    targets: list[str] = []
    for child in node.children:
        if child.type in ("string", "string_literal", "interpreted_string_literal", "uri"):
            val = _ts_node_text(child, source).strip().strip("'\"`")
            if val:
                targets.append(val)
        elif child.type == "identifier" and node.type in ("use_declaration", "import_declaration"):
            val = _ts_node_text(child, source).strip()
            if val:
                targets.append(val)
        else:
            targets.extend(_ts_extract_import_targets(child, source))
    return targets


def _ts_extract_call_target(
    node: Any,
    source: bytes,
    defined_funcs: dict[str, str],
    imported_aliases: dict[str, str],
) -> tuple[str, str] | None:
    func_node = node.child_by_field_name("function") or node.child_by_field_name("name")
    if func_node is None and node.children:
        func_node = node.children[0]
    if func_node is None:
        return None
    raw = _ts_node_text(func_node, source).strip()
    if not raw:
        return None
    if raw in defined_funcs:
        return defined_funcs[raw], "Function"
    if "." in raw:
        head, tail = raw.split(".", 1)
        if head in imported_aliases:
            return f"{imported_aliases[head]}.{tail}", "Function"
    return None


def _parse_treesitter_file(
    builder: _GraphBuilder,
    module_node: CodeNode,
    path: Path,
    relative_path: str,
    language: str,
) -> bool:
    """Parse non-Python files via tree-sitter; returns False if unavailable."""
    try:
        from tree_sitter_language_pack import get_parser

        parser = get_parser(_ts_language_name(path, language))
        source = path.read_bytes()
    except Exception as exc:
        logger.debug("Tree-sitter unavailable for %s (%s): %s", relative_path, language, exc)
        return False

    tree = parser.parse(source)
    defined_funcs: dict[str, str] = {}
    imported_aliases: dict[str, str] = {}
    pending_calls: list[tuple[CodeNode, Any]] = []
    dart_ctx = (
        _DartFileContext(relative_path=relative_path, module_node=module_node)
        if language == "dart"
        else None
    )
    ts_ctx = (
        _TsJsFileContext(relative_path=relative_path, module_node=module_node)
        if language in ("typescript", "javascript")
        else None
    )
    go_ctx = (
        _GoFileContext(
            relative_path=relative_path,
            package_dir=str(Path(relative_path).parent).replace("\\", "/") or ".",
            module_node=module_node,
        )
        if language == "go"
        else None
    )
    var_types_stack: list[dict[str, str]] = [{}]

    def _current_vars() -> dict[str, str]:
        return var_types_stack[-1]

    def _ts_record_new_var(decl_node: Any) -> None:
        for child in decl_node.children:
            if child.type != "variable_declarator":
                continue
            name_n = child.child_by_field_name("name")
            val_n = child.child_by_field_name("value")
            if name_n is None or val_n is None:
                continue
            vname = _ts_node_text(name_n, source).strip()
            if val_n.type == "new_expression":
                ctor_n = val_n.child_by_field_name("constructor") or (
                    val_n.children[1] if len(val_n.children) > 1 else None
                )
                if ctor_n is not None and vname:
                    _current_vars()[vname] = _ts_node_text(ctor_n, source).strip()

    def _go_record_short_var(node: Any) -> None:
        left_n = node.child_by_field_name("left")
        right_n = node.child_by_field_name("right")
        if left_n is None or right_n is None:
            return
        vname = _ts_node_text(left_n, source).strip().split(",")[0].strip()
        raw_rhs = _ts_node_text(right_n, source).strip()
        m = re.match(r"^&?\s*([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?)\s*\{", raw_rhs)
        if m and vname:
            _current_vars()[vname] = m.group(1)

    def _walk_children(
        children: list[Any], container: CodeNode, enclosing_class_qn: str | None
    ) -> None:
        last_func_node: CodeNode | None = None
        for child in children:
            if (
                dart_ctx is not None
                and child.type == "function_body"
                and last_func_node is not None
            ):
                walk(child, last_func_node, enclosing_class_qn)
                last_func_node = None
                continue
            last_func_node = walk(child, container, enclosing_class_qn)

    def walk(
        node: Any, container: CodeNode, enclosing_class_qn: str | None = None
    ) -> CodeNode | None:
        ntype = node.type
        if go_ctx is not None and ntype == "package_clause":
            for child in node.children:
                if child.type == "package_identifier":
                    go_ctx.package_name = _ts_node_text(child, source).strip()
            return None

        if go_ctx is not None and ntype == "import_spec":
            alias: str | None = None
            imp_path = ""
            for child in node.children:
                if child.type == "package_identifier":
                    alias = _ts_node_text(child, source).strip()
                elif child.type == "interpreted_string_literal":
                    imp_path = _ts_node_text(child, source).strip().strip('"')
            if imp_path:
                pkg_alias = alias or imp_path.rsplit("/", 1)[-1]
                go_ctx.imports[pkg_alias] = imp_path
                builder.add_edge("IMPORTS", module_node, imp_path, "CodeModule")
            return None

        if go_ctx is not None and ntype == "type_spec":
            name_n = node.child_by_field_name("name")
            type_n = node.child_by_field_name("type")
            if name_n is not None and type_n is not None and type_n.type == "struct_type":
                sname = _ts_node_text(name_n, source).strip()
                if sname:
                    sqn = f"{container.qualified_name}.{sname}"
                    snode = builder.add_node(
                        CodeNode(
                            label="Class",
                            name=sname,
                            qualified_name=sqn,
                            path=relative_path,
                            line=node.start_point[0] + 1,
                            language=language,
                            end_line=node.end_point[0] + 1,
                        )
                    )
                    builder.add_edge("DEFINES", container, sqn, "Class")
                    go_ctx.structs[sname] = sqn
                    go_ctx.top_defs[sname] = (sqn, "Class")
                    go_ctx.struct_methods.setdefault(sqn, {})
                    return snode
            return None

        if go_ctx is not None and ntype == "method_declaration":
            recv_n = node.child_by_field_name("receiver")
            name_n = node.child_by_field_name("name")
            if recv_n is not None and name_n is not None:
                mname = _ts_node_text(name_n, source).strip()
                recv_text = _ts_node_text(recv_n, source)
                m = re.search(r"\*?\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)$", recv_text.strip())
                struct_name = m.group(1) if m else ""
                recv_var_m = re.match(r"^\(\s*([A-Za-z_][A-Za-z0-9_]*)\s+", recv_text.strip())
                recv_var = recv_var_m.group(1) if recv_var_m else ""
                if struct_name and mname:
                    struct_qn = go_ctx.structs.get(struct_name) or f"{module_node.qualified_name}.{struct_name}"
                    func_qn = f"{struct_qn}.{mname}"
                    func_node = builder.add_node(
                        CodeNode(
                            label="Function",
                            name=mname,
                            qualified_name=func_qn,
                            path=relative_path,
                            line=node.start_point[0] + 1,
                            language=language,
                            end_line=node.end_point[0] + 1,
                        )
                    )
                    builder.add_edge("DEFINES", module_node, func_qn, "Function")
                    go_ctx.struct_methods.setdefault(struct_qn, {})[mname] = func_qn
                    go_ctx.struct_methods_by_name.setdefault(struct_name, {})[mname] = func_qn
                    var_types_stack.append({recv_var: struct_name} if recv_var else {})
                    _walk_children(node.children, func_node, struct_qn)
                    var_types_stack.pop()
                    return func_node

        if go_ctx is not None and ntype == "short_var_declaration":
            _go_record_short_var(node)

        if ts_ctx is not None and ntype == "export_statement":
            reexp = _ts_extract_export_stmt(node, source)
            if reexp is not None:
                ts_ctx.reexports.append(reexp)
                builder.add_edge("IMPORTS", module_node, reexp.specifier, "CodeModule")
                return None

        if ts_ctx is not None and ntype in ("lexical_declaration", "variable_declaration"):
            if container.label == "Function":
                _ts_record_new_var(node)
            last_func: CodeNode | None = None
            for child in node.children:
                if child.type != "variable_declarator":
                    continue
                name_n = child.child_by_field_name("name")
                val_n = child.child_by_field_name("value")
                if name_n is not None and val_n is not None and val_n.type in ("arrow_function", "function_expression"):
                    fname = _ts_node_text(name_n, source).strip()
                    if fname and fname not in _NON_FUNCTION_NAMES:
                        func_qn = f"{container.qualified_name}.{fname}"
                        func_node = builder.add_node(
                            CodeNode(
                                label="Function",
                                name=fname,
                                qualified_name=func_qn,
                                path=relative_path,
                                line=node.start_point[0] + 1,
                                language=language,
                                end_line=node.end_point[0] + 1,
                            )
                        )
                        builder.add_edge("DEFINES", container, func_qn, "Function")
                        defined_funcs[fname] = func_qn
                        if container is module_node:
                            ts_ctx.top_defs[fname] = (func_qn, "Function")
                        var_types_stack.append({})
                        _walk_children(val_n.children, func_node, enclosing_class_qn)
                        var_types_stack.pop()
                        last_func = func_node
            if last_func is not None:
                return last_func

        if ntype in _TS_IMPORT_TYPES:
            if dart_ctx is not None:
                directive = _dart_extract_directive(node, source)
                if directive is not None:
                    dart_ctx.directives.append(directive)
                    if directive.kind in ("import", "export"):
                        builder.add_edge("IMPORTS", module_node, directive.uri, "CodeModule")
                return None
            if ts_ctx is not None:
                imp = _ts_extract_import_stmt(node, source)
                if imp is not None:
                    ts_ctx.imports.append(imp)
                    builder.add_edge("IMPORTS", module_node, imp.specifier, "CodeModule")
                return None
            if go_ctx is not None:
                _walk_children(node.children, container, enclosing_class_qn)
                return None
            for target in _ts_extract_import_targets(node, source):
                builder.add_edge("IMPORTS", module_node, target, "CodeModule")
                alias = target.rsplit("/", 1)[-1].rsplit(".", 1)[-1]
                if alias:
                    imported_aliases[alias] = target
            return None

        if ntype in _TS_CLASS_TYPES:
            name = _ts_child_name(node, source)
            if name:
                class_qn = f"{container.qualified_name}.{name}"
                class_node = builder.add_node(
                    CodeNode(
                        label="Class",
                        name=name,
                        qualified_name=class_qn,
                        path=relative_path,
                        line=node.start_point[0] + 1,
                        language=language,
                        end_line=node.end_point[0] + 1,
                    )
                )
                builder.add_edge("DEFINES", container, class_qn, "Class")
                if dart_ctx is not None:
                    dart_ctx.classes[name] = class_qn
                    dart_ctx.class_methods.setdefault(class_qn, {})
                if ts_ctx is not None:
                    ts_ctx.classes[name] = class_qn
                    ts_ctx.top_defs[name] = (class_qn, "Class")
                    ts_ctx.class_methods.setdefault(class_qn, {})
                for base in _ts_extract_superclasses(node, source):
                    if ts_ctx is not None:
                        ts_ctx.pending_inherits.append((class_node, base))
                    else:
                        builder.add_edge("INHERITS", class_node, base, "Class")
                        if dart_ctx is not None:
                            dart_ctx.pending_inherits.append((class_node, base))
                _walk_children(node.children, class_node, class_qn)
                return None

        if ntype in _TS_FUNC_TYPES:
            name = _ts_child_name(node, source)
            if name and name not in _NON_FUNCTION_NAMES:
                func_qn = f"{container.qualified_name}.{name}"
                func_node = builder.add_node(
                    CodeNode(
                        label="Function",
                        name=name,
                        qualified_name=func_qn,
                        path=relative_path,
                        line=node.start_point[0] + 1,
                        language=language,
                        end_line=node.end_point[0] + 1,
                    )
                )
                builder.add_edge("DEFINES", container, func_qn, "Function")
                defined_funcs[name] = func_qn
                if dart_ctx is not None:
                    if container.label == "Class":
                        dart_ctx.class_methods.setdefault(container.qualified_name, {})[name] = func_qn
                    else:
                        dart_ctx.top_defs[name] = (func_qn, "Function")
                    # Dart's function_body is a sibling of method_signature /
                    # function_signature, not a child; recursing here would
                    # visit function_signature inside method_signature twice.
                    return func_node
                if ts_ctx is not None:
                    if container.label == "Class":
                        ts_ctx.class_methods.setdefault(container.qualified_name, {})[name] = func_qn
                    else:
                        ts_ctx.top_defs[name] = (func_qn, "Function")
                if go_ctx is not None:
                    go_ctx.top_defs[name] = (func_qn, "Function")
                var_types_stack.append({})
                _walk_children(node.children, func_node, enclosing_class_qn)
                var_types_stack.pop()
                return func_node

        if dart_ctx is not None and container.label == "Function":
            _dart_collect_calls_in_children(
                node.children, source, container, enclosing_class_qn, dart_ctx.pending_calls
            )
        elif ts_ctx is not None and ntype in _TS_CALL_TYPES and container.label == "Function":
            fn_node = node.child_by_field_name("function") or (node.children[0] if node.children else None)
            if fn_node is not None:
                raw_fn = _ts_node_text(fn_node, source).strip()
                if "." in raw_fn:
                    recv, cname = raw_fn.rsplit(".", 1)
                    ts_ctx.pending_calls.append(
                        _TsJsPendingCall(container, enclosing_class_qn, recv.strip(), cname.strip(), dict(_current_vars()))
                    )
                elif raw_fn:
                    ts_ctx.pending_calls.append(
                        _TsJsPendingCall(container, enclosing_class_qn, None, raw_fn, dict(_current_vars()))
                    )
        elif go_ctx is not None and ntype in _TS_CALL_TYPES and container.label == "Function":
            fn_node = node.child_by_field_name("function") or (node.children[0] if node.children else None)
            if fn_node is not None:
                raw_fn = _ts_node_text(fn_node, source).strip()
                if "." in raw_fn:
                    recv, cname = raw_fn.rsplit(".", 1)
                    go_ctx.pending_calls.append(
                        _GoPendingCall(container, recv.strip(), cname.strip(), dict(_current_vars()))
                    )
                elif raw_fn:
                    go_ctx.pending_calls.append(
                        _GoPendingCall(container, None, raw_fn, dict(_current_vars()))
                    )
        elif ntype in _TS_CALL_TYPES and container.label == "Function":
            pending_calls.append((container, node))

        _walk_children(node.children, container, enclosing_class_qn)
        return None

    walk(tree.root_node, module_node, None)
    if dart_ctx is not None:
        builder.dart_contexts[relative_path] = dart_ctx
    if ts_ctx is not None:
        builder.ts_contexts[relative_path] = ts_ctx
    if go_ctx is not None:
        builder.go_contexts[relative_path] = go_ctx
    for caller_node, call_node in pending_calls:
        resolved = _ts_extract_call_target(
            call_node, source, defined_funcs, imported_aliases
        )
        if resolved is not None:
            target_qn, target_label = resolved
            builder.add_edge("CALLS", caller_node, target_qn, target_label)
    return True


