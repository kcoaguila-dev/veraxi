"""Architecture hygiene gate: forbid blanket BLE001 placeholder comments in backend/."""

from __future__ import annotations

from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_MARKER = "noqa: BLE001 — external SDK/IO boundary"


def test_zero_blanket_ble001_placeholders_in_backend() -> None:
    """Every production module in backend/ must catch typed exceptions, never blanket placeholders."""
    offenders: list[str] = []
    for py_file in sorted(BACKEND_ROOT.rglob("*.py")):
        if "tests" in py_file.parts or ".venv" in py_file.parts:
            continue
        text = py_file.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            if FORBIDDEN_MARKER in line:
                rel = py_file.relative_to(BACKEND_ROOT.parent)
                offenders.append(f"{rel}:{lineno}")
    assert not offenders, (
        f"Found {len(offenders)} blanket BLE001 placeholder(s): "
        + ", ".join(offenders[:10])
    )
