"""Python AST parser for the Veraxi code intelligence graph."""

from __future__ import annotations

import ast
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from backend.ingestion.code_graph import CodeNode

if TYPE_CHECKING:
    from backend.ingestion.code_graph import _GraphBuilder

logger = logging.getLogger(__name__)


def _pre_scan_python(
    tree: ast.Module, module_qn: str = ""
) -> tuple[dict[str, tuple[str, str]], dict[str, set[str]]]:
    """Collect definitions in one file before resolving references.

    Returns (module-level definitions by simple name -> (qualified
    suffix, node label), class methods by class qualified name ->
    method names).
    """
    module_defs: dict[str, tuple[str, str]] = {}
    class_methods: dict[str, set[str]] = {}

    def _scan_class(node: ast.ClassDef, prefix: str) -> None:
        class_qn = f"{prefix}.{node.name}" if prefix else node.name
        methods: set[str] = set()
        for child in node.body:
            if isinstance(child, ast.ClassDef):
                _scan_class(child, class_qn)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                methods.add(child.name)
        class_methods[class_qn] = methods

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            module_defs[node.name] = (node.name, "Class")
            _scan_class(node, module_qn)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            module_defs[node.name] = (node.name, "Function")
    return module_defs, class_methods


class _PythonFileParser:
    """Parses one Python file into builder nodes/edges."""

    def __init__(
        self,
        builder: _GraphBuilder,
        module_node: CodeNode,
        module_qn: str,
        relative_path: str,
    ) -> None:
        self.builder = builder
        self.module_node = module_node
        self.module_qn = module_qn
        self.relative_path = relative_path
        # simple name -> qualified target for from-imported symbols
        self.imported_symbols: dict[str, str] = {}
        # alias -> module qualified name for `import x.y as alias`
        self.module_aliases: dict[str, str] = {}
        # simple name -> (qualified target, label) for module-level
        # assignment aliases: `public = _private`, `alias = imported`
        self.assignment_aliases: dict[str, tuple[str, str]] = {}
        self.module_defs: dict[str, tuple[str, str]] = {}
        self.class_methods: dict[str, set[str]] = {}

    # -- resolution helpers -------------------------------------------------

    def _resolve_name(self, name: str) -> tuple[str, str] | None:
        """Resolve a simple name to (qualified name, node label)."""
        if name in self.module_defs:
            suffix, label = self.module_defs[name]
            return f"{self.module_qn}.{suffix}", label
        if name in self.assignment_aliases:
            return self.assignment_aliases[name]
        if name in self.imported_symbols:
            # Label is a guess here ("Function"); _GraphBuilder.build()
            # corrects it to the parsed node's label when the target
            # symbol was itself parsed (e.g. an imported class).
            return self.imported_symbols[name], "Function"
        return None

    def _resolve_base(self, expr: ast.expr) -> str | None:
        if isinstance(expr, ast.Name):
            resolved = self._resolve_name(expr.id)
            return resolved[0] if resolved else None
        if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
            alias = expr.value.id
            if alias in self.module_aliases:
                return f"{self.module_aliases[alias]}.{expr.attr}"
            if alias in self.imported_symbols:
                return f"{self.imported_symbols[alias]}.{expr.attr}"
        return None

    def _resolve_call(
        self, func: ast.expr, enclosing_class_qn: str | None
    ) -> tuple[str, str] | None:
        """Resolve a call target to (qualified name, node label), or None."""
        if isinstance(func, ast.Name):
            return self._resolve_name(func.id)
        if not isinstance(func, ast.Attribute):
            return None
        if isinstance(func.value, ast.Name) and func.value.id in ("self", "cls"):
            if enclosing_class_qn is None:
                return None
            methods = self.class_methods.get(enclosing_class_qn, set())
            if func.attr in methods:
                return f"{enclosing_class_qn}.{func.attr}", "Function"
            return None
        if isinstance(func.value, ast.Name) and func.value.id in self.module_aliases:
            return f"{self.module_aliases[func.value.id]}.{func.attr}", "Function"
        return None

    # -- AST walking ----------------------------------------------------------

    def parse(self, tree: ast.Module) -> None:
        self.module_defs, self.class_methods = _pre_scan_python(
            tree, self.module_qn
        )
        self._collect_imports(tree)
        self._collect_assignment_aliases(tree)
        for node in tree.body:
            self._visit_top_level(node)

    # -- assignment aliases --------------------------------------------

    def _alias_value_target(self, value: ast.expr) -> tuple[str, str] | None:
        """Resolve the right-hand side of an assignment alias, if simple."""
        if isinstance(value, ast.Name):
            if value.id in self.assignment_aliases:
                return self.assignment_aliases[value.id]
            return self._resolve_name(value.id)
        if isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):
            alias = value.value.id
            if alias in self.module_aliases:
                return f"{self.module_aliases[alias]}.{value.attr}", "Function"
        return None

    def _collect_assignment_aliases(self, tree: ast.Module) -> None:
        """Record module-level `name = <resolvable symbol>` bindings.

        Iterated to a fixpoint so chained aliases (`b = a` after
        `a = imported`) resolve regardless of statement order. Each
        binding is also registered with the builder under this
        module's qualified name, which is what makes an assignment in
        a package ``__init__`` act as a re-export for other modules.
        """
        pending: list[tuple[str, ast.expr]] = []
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target = node.targets[0]
                if isinstance(target, ast.Name):
                    pending.append((target.id, node.value))
            elif (
                isinstance(node, ast.AnnAssign)
                and node.value is not None
                and isinstance(node.target, ast.Name)
            ):
                pending.append((node.target.id, node.value))
        changed = True
        while changed:
            changed = False
            remaining: list[tuple[str, ast.expr]] = []
            for name, value in pending:
                if name in self.assignment_aliases or name in self.module_defs:
                    continue
                resolved = self._alias_value_target(value)
                if resolved is None:
                    remaining.append((name, value))
                    continue
                self.assignment_aliases[name] = resolved
                if self.module_qn:
                    self.builder.register_symbol_alias(
                        f"{self.module_qn}.{name}", resolved[0]
                    )
                changed = True
            pending = remaining

    def _collect_imports(self, tree: ast.Module) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self._record_import(node)
            elif isinstance(node, ast.ImportFrom):
                self._record_import_from(node)

    def _record_import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.builder.add_edge(
                "IMPORTS", self.module_node, alias.name, "CodeModule"
            )
            if alias.asname:
                self.module_aliases[alias.asname] = alias.name
            else:
                self.module_aliases[alias.name.split(".")[0]] = alias.name.split(".")[0]

    def _record_import_from(self, node: ast.ImportFrom) -> None:
        target_module = self._import_from_target(node)
        if not target_module:
            return
        self.builder.add_edge(
            "IMPORTS", self.module_node, target_module, "CodeModule"
        )
        for alias in node.names:
            if alias.name == "*":
                continue
            local_name = alias.asname or alias.name
            self.imported_symbols[local_name] = f"{target_module}.{alias.name}"
            # A from-import binds the symbol in this module's namespace,
            # so other modules may reach it through this module (the
            # `__init__` re-export pattern). Register the binding so
            # build() can rewrite edges aimed at the re-export name.
            if self.module_qn:
                self.builder.register_symbol_alias(
                    f"{self.module_qn}.{local_name}",
                    f"{target_module}.{alias.name}",
                )

    def _import_from_target(self, node: ast.ImportFrom) -> str:
        if node.level:
            package_parts = self.module_qn.split(".")
            # For a package __init__ the module qn IS the package; for a
            # plain module the package is its parent.
            if Path(self.relative_path).name == "__init__.py":
                keep = len(package_parts) - node.level + 1
            else:
                keep = len(package_parts) - node.level
            base = package_parts[:keep] if keep > 0 else []
            if node.module:
                base = base + node.module.split(".")
            return ".".join(base)
        return node.module or ""

    def _visit_top_level(self, node: ast.stmt) -> None:
        if isinstance(node, ast.ClassDef):
            self._visit_class(node, self.module_node, self.module_qn)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self._visit_function(node, self.module_node, self.module_qn, None)
        else:
            self._visit_calls(node, self.module_node, None)

    def _visit_class(
        self, node: ast.ClassDef, container: CodeNode, container_qn: str
    ) -> CodeNode:
        class_qn = f"{container_qn}.{node.name}" if container_qn else node.name
        class_node = self.builder.add_node(
            CodeNode(
                label="Class",
                name=node.name,
                qualified_name=class_qn,
                path=self.relative_path,
                line=node.lineno,
                language="python",
                end_line=node.end_lineno,
            )
        )
        self.builder.add_edge("DEFINES", container, class_qn, "Class")
        for base in node.bases:
            resolved = self._resolve_base(base)
            if resolved is not None:
                self.builder.add_edge("INHERITS", class_node, resolved, "Class")
        for child in node.body:
            if isinstance(child, ast.ClassDef):
                self._visit_class(child, class_node, class_qn)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._visit_function(child, class_node, class_qn, class_qn)
            else:
                self._visit_calls(child, class_node, class_qn)
        return class_node

    def _visit_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        container: CodeNode,
        container_qn: str,
        enclosing_class_qn: str | None,
    ) -> None:
        func_qn = f"{container_qn}.{node.name}"
        func_node = self.builder.add_node(
            CodeNode(
                label="Function",
                name=node.name,
                qualified_name=func_qn,
                path=self.relative_path,
                line=node.lineno,
                language="python",
                end_line=node.end_lineno,
            )
        )
        self.builder.add_edge("DEFINES", container, func_qn, "Function")
        for child in node.body:
            self._visit_calls(child, func_node, enclosing_class_qn)

    def _visit_calls(
        self, node: ast.AST, caller: CodeNode, enclosing_class_qn: str | None
    ) -> None:
        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                resolved = self._resolve_call(child.func, enclosing_class_qn)
                if resolved is not None:
                    target_qn, target_label = resolved
                    self.builder.add_edge("CALLS", caller, target_qn, target_label)


def _parse_python_file(
    builder: _GraphBuilder,
    file_node: CodeNode,
    module_node: CodeNode,
    path: Path,
    relative_path: str,
) -> None:
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source, filename=relative_path)
    except (OSError, SyntaxError) as exc:
        logger.warning("Skipping unparseable Python file %s: %s", relative_path, exc)
        return
    parser = _PythonFileParser(builder, module_node, module_node.qualified_name, relative_path)
    parser.parse(tree)


# ---------------------------------------------------------------------------
# Dart / JS / TS parsing (conservative regexes)
