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
    _dart_collect_calls_in_children,
    _dart_extract_directive,
    _DartFileContext,
)
from backend.ingestion.code_graph_ts_go import (
    _GoFileContext,
    _GoPendingCall,
    _ts_extract_export_stmt,
    _ts_extract_import_stmt,
    _TsJsFileContext,
    _TsJsPendingCall,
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


class _TreeSitterFileWalker:
    """Stateful AST walker that extracts symbols and edges from one tree-sitter file."""

    def __init__(
        self,
        builder: _GraphBuilder,
        module_node: CodeNode,
        source: bytes,
        relative_path: str,
        language: str,
    ) -> None:
        self.builder = builder
        self.module_node = module_node
        self.source = source
        self.relative_path = relative_path
        self.language = language
        self.defined_funcs: dict[str, str] = {}
        self.imported_aliases: dict[str, str] = {}
        self.pending_calls: list[tuple[CodeNode, Any]] = []
        self.dart_ctx = (
            _DartFileContext(relative_path=relative_path, module_node=module_node)
            if language == "dart"
            else None
        )
        self.ts_ctx = (
            _TsJsFileContext(relative_path=relative_path, module_node=module_node)
            if language in ("typescript", "javascript")
            else None
        )
        self.go_ctx = (
            _GoFileContext(
                relative_path=relative_path,
                package_dir=str(Path(relative_path).parent).replace("\\", "/") or ".",
                module_node=module_node,
            )
            if language == "go"
            else None
        )
        self.var_types_stack: list[dict[str, str]] = [{}]

    def _current_vars(self) -> dict[str, str]:
        return self.var_types_stack[-1]

    def _make_node(self, label: str, name: str, qn: str, node: Any) -> CodeNode:
        return self.builder.add_node(
            CodeNode(
                label=label,
                name=name,
                qualified_name=qn,
                path=self.relative_path,
                line=node.start_point[0] + 1,
                language=self.language,
                end_line=node.end_point[0] + 1,
            )
        )

    def _ts_record_new_var(self, decl_node: Any) -> None:
        for child in decl_node.children:
            if child.type != "variable_declarator":
                continue
            name_n = child.child_by_field_name("name")
            val_n = child.child_by_field_name("value")
            if name_n is None or val_n is None or val_n.type != "new_expression":
                continue
            vname = _ts_node_text(name_n, self.source).strip()
            ctor_n = val_n.child_by_field_name("constructor") or (
                val_n.children[1] if len(val_n.children) > 1 else None
            )
            if ctor_n is not None and vname:
                self._current_vars()[vname] = _ts_node_text(ctor_n, self.source).strip()

    def _go_record_short_var(self, node: Any) -> None:
        left_n = node.child_by_field_name("left")
        right_n = node.child_by_field_name("right")
        if left_n is None or right_n is None:
            return
        vname = _ts_node_text(left_n, self.source).strip().split(",")[0].strip()
        raw_rhs = _ts_node_text(right_n, self.source).strip()
        m = re.match(
            r"^&?\s*([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?)\s*\{",
            raw_rhs,
        )
        if m and vname:
            self._current_vars()[vname] = m.group(1)

    def _walk_children(
        self, children: list[Any], container: CodeNode, enclosing_class_qn: str | None
    ) -> None:
        last_func_node: CodeNode | None = None
        for child in children:
            if (
                self.dart_ctx is not None
                and child.type == "function_body"
                and last_func_node is not None
            ):
                self.walk(child, last_func_node, enclosing_class_qn)
                last_func_node = None
                continue
            last_func_node = self.walk(child, container, enclosing_class_qn)

    def _handle_go_node(
        self, node: Any, container: CodeNode
    ) -> tuple[bool, CodeNode | None]:
        go_ctx = self.go_ctx
        assert go_ctx is not None
        ntype = node.type
        if ntype == "package_clause":
            for child in node.children:
                if child.type == "package_identifier":
                    go_ctx.package_name = _ts_node_text(child, self.source).strip()
            return True, None
        if ntype == "import_spec":
            self._handle_go_import_spec(node, go_ctx)
            return True, None
        if ntype == "type_spec":
            return True, self._handle_go_type_spec(node, container, go_ctx)
        if ntype == "method_declaration":
            res = self._handle_go_method_decl(node, go_ctx)
            return (res is not None), res
        if ntype == "short_var_declaration":
            self._go_record_short_var(node)
        return False, None

    def _handle_go_import_spec(self, node: Any, go_ctx: _GoFileContext) -> None:
        alias: str | None = None
        imp_path = ""
        for child in node.children:
            if child.type == "package_identifier":
                alias = _ts_node_text(child, self.source).strip()
            elif child.type == "interpreted_string_literal":
                imp_path = _ts_node_text(child, self.source).strip().strip('"')
        if imp_path:
            pkg_alias = alias or imp_path.rsplit("/", 1)[-1]
            go_ctx.imports[pkg_alias] = imp_path
            self.builder.add_edge("IMPORTS", self.module_node, imp_path, "CodeModule")

    def _handle_go_type_spec(
        self, node: Any, container: CodeNode, go_ctx: _GoFileContext
    ) -> CodeNode | None:
        name_n = node.child_by_field_name("name")
        type_n = node.child_by_field_name("type")
        if name_n is None or type_n is None or type_n.type != "struct_type":
            return None
        sname = _ts_node_text(name_n, self.source).strip()
        if not sname:
            return None
        sqn = f"{container.qualified_name}.{sname}"
        snode = self._make_node("Class", sname, sqn, node)
        self.builder.add_edge("DEFINES", container, sqn, "Class")
        go_ctx.structs[sname] = sqn
        go_ctx.top_defs[sname] = (sqn, "Class")
        go_ctx.struct_methods.setdefault(sqn, {})
        return snode

    def _handle_go_method_decl(
        self, node: Any, go_ctx: _GoFileContext
    ) -> CodeNode | None:
        recv_n = node.child_by_field_name("receiver")
        name_n = node.child_by_field_name("name")
        if recv_n is None or name_n is None:
            return None
        mname = _ts_node_text(name_n, self.source).strip()
        recv_text = _ts_node_text(recv_n, self.source).strip()
        m = re.search(r"\*?\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)$", recv_text)
        struct_name = m.group(1) if m else ""
        recv_var_m = re.match(r"^\(\s*([A-Za-z_][A-Za-z0-9_]*)\s+", recv_text)
        recv_var = recv_var_m.group(1) if recv_var_m else ""
        if not (struct_name and mname):
            return None
        struct_qn = (
            go_ctx.structs.get(struct_name)
            or f"{self.module_node.qualified_name}.{struct_name}"
        )
        func_qn = f"{struct_qn}.{mname}"
        func_node = self._make_node("Function", mname, func_qn, node)
        self.builder.add_edge("DEFINES", self.module_node, func_qn, "Function")
        go_ctx.struct_methods.setdefault(struct_qn, {})[mname] = func_qn
        go_ctx.struct_methods_by_name.setdefault(struct_name, {})[mname] = func_qn
        self.var_types_stack.append({recv_var: struct_name} if recv_var else {})
        self._walk_children(node.children, func_node, struct_qn)
        self.var_types_stack.pop()
        return func_node

    def _handle_ts_decl(
        self, node: Any, container: CodeNode, enclosing_class_qn: str | None
    ) -> tuple[bool, CodeNode | None]:
        ts_ctx = self.ts_ctx
        assert ts_ctx is not None
        if node.type == "export_statement":
            reexp = _ts_extract_export_stmt(node, self.source)
            if reexp is not None:
                ts_ctx.reexports.append(reexp)
                self.builder.add_edge(
                    "IMPORTS", self.module_node, reexp.specifier, "CodeModule"
                )
                return True, None
            return False, None
        if node.type not in ("lexical_declaration", "variable_declaration"):
            return False, None
        if container.label == "Function":
            self._ts_record_new_var(node)
        last_func: CodeNode | None = None
        for child in node.children:
            if child.type != "variable_declarator":
                continue
            name_n = child.child_by_field_name("name")
            val_n = child.child_by_field_name("value")
            if (
                name_n is None
                or val_n is None
                or val_n.type not in ("arrow_function", "function_expression")
            ):
                continue
            fname = _ts_node_text(name_n, self.source).strip()
            if not fname or fname in _NON_FUNCTION_NAMES:
                continue
            func_qn = f"{container.qualified_name}.{fname}"
            func_node = self._make_node("Function", fname, func_qn, node)
            self.builder.add_edge("DEFINES", container, func_qn, "Function")
            self.defined_funcs[fname] = func_qn
            if container is self.module_node:
                ts_ctx.top_defs[fname] = (func_qn, "Function")
            self.var_types_stack.append({})
            self._walk_children(val_n.children, func_node, enclosing_class_qn)
            self.var_types_stack.pop()
            last_func = func_node
        return (last_func is not None), last_func

    def _handle_import(
        self, node: Any, container: CodeNode, enclosing_class_qn: str | None
    ) -> None:
        if self.dart_ctx is not None:
            directive = _dart_extract_directive(node, self.source)
            if directive is not None:
                self.dart_ctx.directives.append(directive)
                if directive.kind in ("import", "export"):
                    self.builder.add_edge(
                        "IMPORTS", self.module_node, directive.uri, "CodeModule"
                    )
            return
        if self.ts_ctx is not None:
            imp = _ts_extract_import_stmt(node, self.source)
            if imp is not None:
                self.ts_ctx.imports.append(imp)
                self.builder.add_edge(
                    "IMPORTS", self.module_node, imp.specifier, "CodeModule"
                )
            return
        if self.go_ctx is not None:
            self._walk_children(node.children, container, enclosing_class_qn)
            return
        for target in _ts_extract_import_targets(node, self.source):
            self.builder.add_edge("IMPORTS", self.module_node, target, "CodeModule")
            alias = target.rsplit("/", 1)[-1].rsplit(".", 1)[-1]
            if alias:
                self.imported_aliases[alias] = target

    def _handle_class(self, node: Any, container: CodeNode) -> bool:
        name = _ts_child_name(node, self.source)
        if not name:
            return False
        class_qn = f"{container.qualified_name}.{name}"
        class_node = self._make_node("Class", name, class_qn, node)
        self.builder.add_edge("DEFINES", container, class_qn, "Class")
        if self.dart_ctx is not None:
            self.dart_ctx.classes[name] = class_qn
            self.dart_ctx.class_methods.setdefault(class_qn, {})
        if self.ts_ctx is not None:
            self.ts_ctx.classes[name] = class_qn
            self.ts_ctx.top_defs[name] = (class_qn, "Class")
            self.ts_ctx.class_methods.setdefault(class_qn, {})
        for base in _ts_extract_superclasses(node, self.source):
            if self.ts_ctx is not None:
                self.ts_ctx.pending_inherits.append((class_node, base))
            else:
                self.builder.add_edge("INHERITS", class_node, base, "Class")
                if self.dart_ctx is not None:
                    self.dart_ctx.pending_inherits.append((class_node, base))
        self._walk_children(node.children, class_node, class_qn)
        return True

    def _handle_function(
        self, node: Any, container: CodeNode, enclosing_class_qn: str | None
    ) -> CodeNode | None:
        name = _ts_child_name(node, self.source)
        if not name or name in _NON_FUNCTION_NAMES:
            return None
        func_qn = f"{container.qualified_name}.{name}"
        func_node = self._make_node("Function", name, func_qn, node)
        self.builder.add_edge("DEFINES", container, func_qn, "Function")
        self.defined_funcs[name] = func_qn
        if self.dart_ctx is not None:
            if container.label == "Class":
                self.dart_ctx.class_methods.setdefault(container.qualified_name, {})[
                    name
                ] = func_qn
            else:
                self.dart_ctx.top_defs[name] = (func_qn, "Function")
            return func_node
        if self.ts_ctx is not None:
            if container.label == "Class":
                self.ts_ctx.class_methods.setdefault(container.qualified_name, {})[
                    name
                ] = func_qn
            else:
                self.ts_ctx.top_defs[name] = (func_qn, "Function")
        if self.go_ctx is not None:
            self.go_ctx.top_defs[name] = (func_qn, "Function")
        self.var_types_stack.append({})
        self._walk_children(node.children, func_node, enclosing_class_qn)
        self.var_types_stack.pop()
        return func_node

    def _record_call(
        self, node: Any, container: CodeNode, enclosing_class_qn: str | None
    ) -> None:
        if self.dart_ctx is not None:
            _dart_collect_calls_in_children(
                node.children,
                self.source,
                container,
                enclosing_class_qn,
                self.dart_ctx.pending_calls,
            )
            return
        if node.type not in _TS_CALL_TYPES:
            return
        if self.ts_ctx is not None or self.go_ctx is not None:
            fn_node = node.child_by_field_name("function") or (
                node.children[0] if node.children else None
            )
            if fn_node is None:
                return
            raw_fn = _ts_node_text(fn_node, self.source).strip()
            if not raw_fn:
                return
            recv, cname = (
                tuple(p.strip() for p in raw_fn.rsplit(".", 1))
                if "." in raw_fn
                else (None, raw_fn)
            )
            if self.ts_ctx is not None:
                self.ts_ctx.pending_calls.append(
                    _TsJsPendingCall(
                        container, enclosing_class_qn, recv, cname, dict(self._current_vars())
                    )
                )
            elif self.go_ctx is not None:
                self.go_ctx.pending_calls.append(
                    _GoPendingCall(container, recv, cname, dict(self._current_vars()))
                )
            return
        self.pending_calls.append((container, node))

    def walk(
        self, node: Any, container: CodeNode, enclosing_class_qn: str | None = None
    ) -> CodeNode | None:
        if self.go_ctx is not None:
            handled, res = self._handle_go_node(node, container)
            if handled:
                return res
        if self.ts_ctx is not None:
            handled, res = self._handle_ts_decl(node, container, enclosing_class_qn)
            if handled:
                return res
        ntype = node.type
        if ntype in _TS_IMPORT_TYPES:
            self._handle_import(node, container, enclosing_class_qn)
            return None
        if ntype in _TS_CLASS_TYPES and self._handle_class(node, container):
            return None
        if ntype in _TS_FUNC_TYPES:
            res = self._handle_function(node, container, enclosing_class_qn)
            if res is not None:
                return res
        if container.label == "Function":
            self._record_call(node, container, enclosing_class_qn)
        self._walk_children(node.children, container, enclosing_class_qn)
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
    except (ImportError, LookupError, OSError, RuntimeError, ValueError) as exc:
        logger.debug("Tree-sitter unavailable for %s (%s): %s", relative_path, language, exc)
        return False

    tree = parser.parse(source)
    walker = _TreeSitterFileWalker(builder, module_node, source, relative_path, language)
    walker.walk(tree.root_node, module_node, None)
    if walker.dart_ctx is not None:
        builder.dart_contexts[relative_path] = walker.dart_ctx
    if walker.ts_ctx is not None:
        builder.ts_contexts[relative_path] = walker.ts_ctx
    if walker.go_ctx is not None:
        builder.go_contexts[relative_path] = walker.go_ctx
    for caller_node, call_node in walker.pending_calls:
        resolved = _ts_extract_call_target(
            call_node, source, walker.defined_funcs, walker.imported_aliases
        )
        if resolved is not None:
            target_qn, target_label = resolved
            builder.add_edge("CALLS", caller_node, target_qn, target_label)
    return True


