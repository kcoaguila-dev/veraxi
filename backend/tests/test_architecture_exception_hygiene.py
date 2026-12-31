"""Architecture hygiene gate: enforce narrow, honest exception handling across backend/.

Verifies via AST and source inspection that production modules in ``backend/``:
1. Contain zero blanket ``noqa: BLE001 — external SDK/IO boundary`` placeholders.
2. Contain zero unauthorized ``noqa: BLE001`` suppressions outside an explicit,
   ratcheted allowlist of true top-level worker/rollback boundaries.
3. Never combine I/O/transport errors (``OSError``, ``httpx.HTTPError``,
   ``DriverError``, ``Neo4jError``, ``psycopg.Error``) with programming-bug types
   (``AttributeError``, ``TypeError``, ``KeyError``) in the same ``except (...)``
   tuple, which would silently mask logic bugs.
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_MARKER = "noqa: BLE001 — external SDK/IO boundary"

IO_ERROR_NAMES = frozenset(
    {"OSError", "HTTPError", "DriverError", "Neo4jError", "Error", "RequestException"}
)
BUG_ERROR_NAMES = frozenset({"AttributeError", "TypeError", "KeyError"})

# Explicit, ratcheted allowlist of files with justified top-level worker/rollback
# BLE001 boundaries. Never add new files here without ADR/review justification.
ALLOWED_BLE001_FILES: dict[str, int] = {
    "backend/api_gateway.py": 1,
    "backend/ingestion/__main__.py": 2,
    "backend/ingestion/extract.py": 1,
    "backend/ingestion/section_summaries.py": 1,
    "backend/ingestion/vision.py": 1,
    "backend/retrieval/graph_analytics.py": 1,
    "backend/routes/code_intel.py": 2,
    "backend/routes/integrations.py": 2,
    "backend/routes/sandboxes.py": 1,
    "backend/sandbox/e2b_provider.py": 1,
    "backend/security/api_keys.py": 1,
    "backend/services/mcp_probe.py": 1,
    "backend/services/oauth_service.py": 1,
    "backend/worker.py": 4,
}


def _iter_prod_files() -> list[Path]:
    return [
        p
        for p in sorted(BACKEND_ROOT.rglob("*.py"))
        if "tests" not in p.parts and ".venv" not in p.parts and "build" not in p.parts
    ]


def _extract_handler_names(node: ast.expr | None) -> set[str]:
    names: set[str] = set()
    if node is None:
        return names
    if isinstance(node, ast.Tuple):
        for elt in node.elts:
            names |= _extract_handler_names(elt)
    elif isinstance(node, ast.Name):
        names.add(node.id)
    elif isinstance(node, ast.Attribute):
        names.add(node.attr)
    return names


def test_zero_blanket_ble001_placeholders_in_backend() -> None:
    """Zero blanket BLE001 placeholder comments may exist in production backend/."""
    offenders: list[str] = []
    for py_file in _iter_prod_files():
        text = py_file.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            if FORBIDDEN_MARKER in line:
                rel = py_file.relative_to(BACKEND_ROOT.parent)
                offenders.append(f"{rel}:{lineno}")
    assert not offenders, (
        f"Found {len(offenders)} blanket BLE001 placeholder(s): "
        + ", ".join(offenders[:10])
    )


def test_ble001_suppressions_within_ratcheted_allowlist() -> None:
    """No new # noqa: BLE001 suppressions may be introduced outside ALLOWED_BLE001_FILES."""
    offenders: list[str] = []
    for py_file in _iter_prod_files():
        rel = str(py_file.relative_to(BACKEND_ROOT.parent))
        count = sum(
            1
            for line in py_file.read_text(encoding="utf-8").splitlines()
            if "noqa: BLE001" in line
        )
        allowed = ALLOWED_BLE001_FILES.get(rel, 0)
        if count > allowed:
            offenders.append(f"{rel}: found {count}, allowed {allowed}")
    assert not offenders, "Unauthorized BLE001 suppressions: " + ", ".join(offenders)


def test_no_io_plus_bug_masking_catch_tuples() -> None:
    """No except (...) tuple may combine I/O errors with AttributeError/TypeError/KeyError."""
    offenders: list[str] = []
    for py_file in _iter_prod_files():
        rel = str(py_file.relative_to(BACKEND_ROOT.parent))
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            names = _extract_handler_names(node.type)
            if (names & IO_ERROR_NAMES) and (names & BUG_ERROR_NAMES):
                offenders.append(f"{rel}:{node.lineno} ({sorted(names)})")
    assert not offenders, (
        f"Found {len(offenders)} I/O+bug-masking catch tuple(s): "
        + ", ".join(offenders[:10])
    )


def test_all_storage_error_tuples_have_production_callers() -> None:
    """Every exported *_ERRORS tuple in backend/storage/errors.py must have >= 1 production caller."""
    errors_file = BACKEND_ROOT / "storage" / "errors.py"
    tree = ast.parse(errors_file.read_text(encoding="utf-8"))
    exported: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id.endswith("_ERRORS"):
                exported.append(node.target.id)
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id.endswith("_ERRORS"):
                    exported.append(tgt.id)

    prod_texts = [
        p.read_text(encoding="utf-8")
        for p in _iter_prod_files()
        if p.resolve() != errors_file.resolve()
    ]
    unused = [name for name in exported if not any(name in txt for txt in prod_texts)]
    assert not unused, (
        "Unused error tuple(s) exported by backend/storage/errors.py: "
        + ", ".join(unused)
    )
