"""Architectural complexity and module-size budget guards for refactored modules."""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _max_nesting_depth(node: ast.AST, depth: int = 0) -> int:
    best = depth
    for child in ast.iter_child_nodes(node):
        inc = (
            1
            if isinstance(
                child,
                (
                    ast.If,
                    ast.For,
                    ast.AsyncFor,
                    ast.While,
                    ast.Try,
                    ast.With,
                    ast.AsyncWith,
                    ast.Match,
                ),
            )
            else 0
        )
        best = max(best, _max_nesting_depth(child, depth + inc))
    return best


def test_tool_dispatch_stays_flat_and_within_budget():
    path = BACKEND_ROOT / "mcp_server" / "tool_dispatch.py"
    source = path.read_text(encoding="utf-8")
    assert len(source.splitlines()) <= 300

    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_execute_single_tool":
            length = (node.end_lineno or node.lineno) - node.lineno + 1
            depth = _max_nesting_depth(node)
            assert length <= 50, f"_execute_single_tool grew to {length} LOC"
            assert depth <= 3, f"_execute_single_tool nesting depth grew to {depth}"
            return
    raise AssertionError("_execute_single_tool not found")


def test_extracted_submodules_stay_under_size_budget():
    budgets = {
        "routes/chat_compaction.py": 200,
        "routes/chat_metadata.py": 250,
        "routes/chat_history.py": 650,
        "ingestion/code_graph_git.py": 250,
        "ingestion/code_graph_meta.py": 150,
        "mcp_server/dispatch/formatting.py": 200,
        "mcp_server/dispatch/tool_catalog.py": 450,
    }
    for rel, max_loc in budgets.items():
        loc = len((BACKEND_ROOT / rel).read_text(encoding="utf-8").splitlines())
        assert loc <= max_loc, f"{rel} exceeded budget: {loc} > {max_loc} LOC"


def _iter_production_python_files():
    for path in sorted(BACKEND_ROOT.rglob("*.py")):
        if "tests" in path.parts or ".venv" in path.parts or "build" in path.parts:
            continue
        yield path


def test_no_backend_production_file_exceeds_1000_loc():
    offenders: list[str] = []
    for path in _iter_production_python_files():
        loc = len(path.read_text(encoding="utf-8").splitlines())
        if loc > 1000:
            offenders.append(f"{path.relative_to(BACKEND_ROOT)}: {loc} LOC")
    assert not offenders, "Backend production files exceeding 1000 LOC:\n" + "\n".join(
        offenders
    )


def test_no_backend_production_function_exceeds_nesting_depth_6():
    offenders: list[str] = []
    for path in _iter_production_python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                depth = _max_nesting_depth(node)
                if depth > 6:
                    rel = path.relative_to(BACKEND_ROOT)
                    offenders.append(f"{rel}:{node.lineno} {node.name} (depth={depth})")
    assert not offenders, (
        "Backend production functions exceeding nesting depth 6:\n"
        + "\n".join(offenders)
    )
