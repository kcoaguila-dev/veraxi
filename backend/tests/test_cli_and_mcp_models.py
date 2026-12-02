"""Tests for PR 4: vx CLI models command and mcp_list_models MCP tool."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

# Ensure packages/veraxi-cli/src is importable in backend pytest runs
_CLI_SRC = str(
    Path(__file__).resolve().parents[2] / "packages" / "veraxi-cli" / "src"
)
if _CLI_SRC not in sys.path:
    sys.path.insert(0, _CLI_SRC)


def test_cli_models_list_json_uses_dynamic_catalog(capsys, monkeypatch):
    from veraxi.cli.models import run_models_list

    monkeypatch.setenv("MODEL_CATALOG_OFFLINE", "true")
    with patch("veraxi.cli.models._fetch_server_catalog", return_value=None):
        run_models_list(provider_filter="groq", as_json=True)

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert "providers" in data
    assert "groq" in data["providers"]
    models = data["providers"]["groq"]["models"]
    assert "openai/gpt-oss-20b" in models
    assert "canopylabs/orpheus-v1-english" not in models


def test_mcp_list_models_returns_structured_catalog(monkeypatch):
    from backend.mcp_server.server import mcp_list_models

    monkeypatch.setenv("MODEL_CATALOG_OFFLINE", "true")
    raw = mcp_list_models(provider="google", include_legacy=False)
    payload = json.loads(raw)
    assert "providers" in payload
    assert "google" in payload["providers"]
    assert len(payload["providers"]["google"]) > 0
    first = payload["providers"]["google"][0]
    assert "id" in first
    assert "context_window" in first
    assert "supports_tools" in first
