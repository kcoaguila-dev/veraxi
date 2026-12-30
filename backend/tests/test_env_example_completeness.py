"""Architecture guard ensuring every env var in backend/config.py is documented in backend/.env.example."""

from __future__ import annotations

import pathlib
import re

BACKEND_ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_all_config_env_vars_are_documented_in_env_example() -> None:
    """Every os.getenv / os.environ.get key in backend/config.py must appear in backend/.env.example."""
    cfg_text = (BACKEND_ROOT / "config.py").read_text(encoding="utf-8")
    env_example_text = (BACKEND_ROOT / ".env.example").read_text(encoding="utf-8")

    cfg_vars = set(
        re.findall(r"os\.(?:getenv|environ\.get)\([\"']([A-Z0-9_]+)[\"']", cfg_text)
    )
    documented_vars = set(
        re.findall(r"^#?\s*([A-Z0-9_]+)=", env_example_text, re.MULTILINE)
    )

    missing = sorted(cfg_vars - documented_vars)
    assert not missing, (
        "Environment variable(s) referenced in backend/config.py are missing from "
        f"backend/.env.example: {', '.join(missing)}"
    )
