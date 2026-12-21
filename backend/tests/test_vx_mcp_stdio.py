"""Tests for the zero-Docker vx mcp stdio JSON-RPC 2.0 server."""

import io
import json
import sys
from pathlib import Path

CLI_SRC = Path(__file__).resolve().parents[2] / "packages" / "veraxi-cli" / "src"
if str(CLI_SRC) not in sys.path:
    sys.path.insert(0, str(CLI_SRC))

from veraxi.cli.mcp_stdio import LocalMcpStdioServer


def test_mcp_stdio_initialize_list_and_tool_calls(tmp_path: Path):
    pkg = tmp_path / "svc"
    pkg.mkdir()
    (pkg / "core.py").write_text("def compute_score(x):\n    return x * 2\n", encoding="utf-8")
    (pkg / "handler.py").write_text(
        "from svc.core import compute_score\n\ndef route(x):\n    return compute_score(x)\n",
        encoding="utf-8",
    )

    server = LocalMcpStdioServer(tmp_path)

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "code_overview", "arguments": {}},
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "code_impact", "arguments": {"symbol": "compute_score"}},
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "code_search", "arguments": {"query": "compute score"}},
        },
    ]

    stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    stdout = io.StringIO()
    rc = server.serve(stdin=stdin, stdout=stdout)
    assert rc == 0

    responses = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
    assert len(responses) == 5

    # 1. initialize
    assert responses[0]["result"]["serverInfo"]["name"] == "veraxi-local-code-graph"
    # 2. tools/list -> lean 7-tool code profile
    tool_names = {t["name"] for t in responses[1]["result"]["tools"]}
    assert len(tool_names) == 7
    assert {"code_overview", "code_symbol", "code_impact", "code_search", "code_read_lines"}.issubset(
        tool_names
    )
    # 3. code_overview
    ov = json.loads(responses[2]["result"]["content"][0]["text"])
    assert ov["file_count"] == 2
    # 4. code_impact
    imp = json.loads(responses[3]["result"]["content"][0]["text"])
    assert any(c["name"] == "route" for c in imp["callers"])
    # 5. code_search
    hits = json.loads(responses[4]["result"]["content"][0]["text"])
    assert any("core.py" in h["file_path"] for h in hits)
