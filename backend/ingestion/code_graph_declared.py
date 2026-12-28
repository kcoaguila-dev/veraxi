"""Regex fallback parser for declared classes, functions, and imports."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING

from backend.ingestion.code_graph import (
    _CLASS_PATTERN,
    _DART_FUNCTION_PATTERN,
    _IMPORT_PATTERNS,
    _JS_FUNCTION_PATTERNS,
    _NON_FUNCTION_NAMES,
    CodeNode,
)

if TYPE_CHECKING:
    from backend.ingestion.code_graph import _GraphBuilder

logger = logging.getLogger(__name__)


def _parse_declared_file(
    builder: _GraphBuilder,
    file_node: CodeNode,
    module_node: CodeNode,
    path: Path,
    relative_path: str,
    language: str,
) -> None:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        logger.warning("Skipping unreadable file %s: %s", relative_path, exc)
        return
    module_qn = module_node.qualified_name
    defined_classes: dict[str, str] = {}
    # (class node, brace depth at which its body closes) stack
    class_stack: list[tuple[CodeNode, int]] = []
    depth = 0
    for lineno, line in enumerate(lines, start=1):
        while class_stack and depth < class_stack[-1][1]:
            class_stack.pop()
        _record_declared_imports(builder, module_node, line)
        class_match = _CLASS_PATTERN.search(line)
        if class_match:
            depth = _handle_declared_class(
                builder, module_node, module_qn, relative_path, language,
                class_match, lineno, line, depth, class_stack, defined_classes,
            )
            continue
        _record_declared_function(
            builder, module_node, module_qn, relative_path, language,
            line, lineno, class_stack,
        )
        depth += line.count("{") - line.count("}")


def _record_declared_imports(
    builder: _GraphBuilder, module_node: CodeNode, line: str
) -> None:
    for pattern in _IMPORT_PATTERNS:
        match = pattern.search(line)
        if match:
            builder.add_edge("IMPORTS", module_node, match.group(1), "CodeModule")
            return


def _handle_declared_class(
    builder: _GraphBuilder,
    module_node: CodeNode,
    module_qn: str,
    relative_path: str,
    language: str,
    match: re.Match[str],
    lineno: int,
    line: str,
    depth: int,
    class_stack: list[tuple[CodeNode, int]],
    defined_classes: dict[str, str],
) -> int:
    name, base = match.group(1), match.group(2)
    class_qn = f"{module_qn}.{name}"
    class_node = builder.add_node(
        CodeNode(
            label="Class",
            name=name,
            qualified_name=class_qn,
            path=relative_path,
            line=lineno,
            language=language,
        )
    )
    builder.add_edge("DEFINES", module_node, class_qn, "Class")
    defined_classes[name] = class_qn
    if base:
        target = defined_classes.get(base.split(".")[-1], base)
        builder.add_edge("INHERITS", class_node, target, "Class")
    depth += line.count("{") - line.count("}")
    if "{" in line:
        class_stack.append((class_node, depth))
    return depth


def _record_declared_function(
    builder: _GraphBuilder,
    module_node: CodeNode,
    module_qn: str,
    relative_path: str,
    language: str,
    line: str,
    lineno: int,
    class_stack: list[tuple[CodeNode, int]],
) -> None:
    name = _declared_function_name(line, language)
    if name is None:
        return
    container = class_stack[-1][0] if class_stack else module_node
    func_qn = f"{container.qualified_name}.{name}"
    builder.add_node(
        CodeNode(
            label="Function",
            name=name,
            qualified_name=func_qn,
            path=relative_path,
            line=lineno,
            language=language,
        )
    )
    builder.add_edge("DEFINES", container, func_qn, "Function")


def _declared_function_name(line: str, language: str) -> str | None:
    for pattern in _JS_FUNCTION_PATTERNS:
        match = pattern.search(line)
        if match and match.group(1) not in _NON_FUNCTION_NAMES:
            return match.group(1)
    if language == "dart":
        match = _DART_FUNCTION_PATTERN.match(line)
        if match and match.group(1) not in _NON_FUNCTION_NAMES:
            return match.group(1)
    return None


