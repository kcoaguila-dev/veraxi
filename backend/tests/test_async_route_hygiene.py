"""AST hygiene guard: prevent synchronous DB/storage calls directly on the FastAPI asyncio loop."""

from __future__ import annotations

import ast
from pathlib import Path

ROUTES_DIR = Path(__file__).resolve().parents[1] / "routes"

_BLOCKING_CALL_NAMES = frozenset(
    {
        "build_briefing",
        "check_tenant_hard_cap",
        "dataset_discovery",
        "delete_tenant_source",
        "execute_read",
        "execute_write",
        "list_tenant_sources",
        "write_dbt_graph",
    }
)


def _direct_blocking_calls(async_fn: ast.AsyncFunctionDef) -> list[tuple[int, str]]:
    """Return blocking calls made directly inside ``async_fn`` (skipping nested sync closures)."""
    found: list[tuple[int, str]] = []

    def _visit(node: ast.AST) -> None:
        if isinstance(node, ast.FunctionDef):
            # Nested synchronous helper intended for asyncio.to_thread(...)
            return
        if isinstance(node, ast.Call):
            fn = node.func
            name = (
                fn.attr
                if isinstance(fn, ast.Attribute)
                else (fn.id if isinstance(fn, ast.Name) else "")
            )
            if name in _BLOCKING_CALL_NAMES:
                found.append((node.lineno, name))
        for child in ast.iter_child_nodes(node):
            _visit(child)

    for stmt in async_fn.body:
        _visit(stmt)
    return found


def test_async_routes_do_not_call_blocking_storage_directly():
    violations: list[str] = []
    for route_file in sorted(ROUTES_DIR.glob("*.py")):
        tree = ast.parse(route_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef):
                for lineno, call_name in _direct_blocking_calls(node):
                    violations.append(
                        f"{route_file.name}:{lineno} in async {node.name}() calls {call_name}()"
                    )
    assert violations == [], "Blocking storage calls found on asyncio loop:\n" + "\n".join(
        violations
    )
