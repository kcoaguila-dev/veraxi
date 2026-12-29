"""Backward-compatibility forwarding to veraxi.cli.

Single source of truth resides in packages/veraxi-cli/src/veraxi/cli/.
"""

import importlib
import sys

import veraxi.cli

sys.modules[__name__] = veraxi.cli

# Pre-populate all known CLI submodules so `backend.cli.<submodule>` directly maps to `veraxi.cli.<submodule>`
_SUBMODULES = [
    "auth",
    "chat",
    "check",
    "client_configs",
    "cluster",
    "code_intel",
    "completion",
    "config",
    "context",
    "corpus",
    "db",
    "doctor",
    "evals",
    "hook",
    "http_client",
    "impact",
    "ingest",
    "init_project",
    "learn",
    "main",
    "memories",
    "memory",
    "models",
    "query",
    "review",
    "rules",
    "schema",
    "stats",
    "trace",
    "utils",
    "web",
]

for _sub in _SUBMODULES:
    try:
        _mod = importlib.import_module(f"veraxi.cli.{_sub}")
        sys.modules[f"{__name__}.{_sub}"] = _mod
    except ImportError:
        pass
