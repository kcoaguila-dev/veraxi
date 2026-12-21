"""Tests for the zero-Docker SQLite WAL + FTS5 local code graph store."""

import json
import sys
from pathlib import Path

CLI_SRC = Path(__file__).resolve().parents[2] / "packages" / "veraxi-cli" / "src"
if str(CLI_SRC) not in sys.path:
    sys.path.insert(0, str(CLI_SRC))

from veraxi.cli.local_graph_store import LocalGraphStore


def _make_sample_repo(tmp_path: Path) -> Path:
    pkg = tmp_path / "demo"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "leaf.py").write_text(
        "def merge_rank(items):\n"
        "    return sorted(items)\n",
        encoding="utf-8",
    )
    (pkg / "mid.py").write_text(
        "from demo.leaf import merge_rank\n\n"
        "def run_pipeline(data):\n"
        "    return merge_rank(data)\n",
        encoding="utf-8",
    )
    (pkg / "api.py").write_text(
        "from demo.mid import run_pipeline\n\n"
        "def handle_request(payload):\n"
        "    return run_pipeline(payload)\n",
        encoding="utf-8",
    )
    return tmp_path


def test_index_overview_symbol_and_transitive_impact(tmp_path: Path):
    repo = _make_sample_repo(tmp_path)
    store = LocalGraphStore(repo)
    stats = store.index_repo()

    assert stats["files_indexed"] == 4
    assert stats["files_skipped"] == 0

    # Incremental second run skips unchanged files
    stats2 = store.index_repo()
    assert stats2["files_indexed"] == 0
    assert stats2["files_skipped"] == 4

    ov = store.overview()
    assert ov["file_count"] == 4
    assert ov["symbol_count"] >= 3
    assert ov["edge_count"] >= 2

    syms = store.symbol_lookup("merge_rank")
    assert any(s["qualified_name"].endswith("merge_rank") for s in syms)

    impact = store.impact_analysis("merge_rank", max_depth=4)
    caller_names = {c["name"] for c in impact["callers"]}
    assert "run_pipeline" in caller_names
    assert "handle_request" in caller_names
    assert impact["confidence"] in ("medium", "low", "high")


def test_fts5_identifier_split_code_search_and_read_lines(tmp_path: Path):
    repo = _make_sample_repo(tmp_path)
    store = LocalGraphStore(repo)
    store.index_repo()

    hits = store.search_code("merge rank", limit=5)
    assert hits
    assert any("leaf.py" in h["file_path"] for h in hits)

    snippet = store.read_lines("demo/leaf.py", 1, 2)
    assert "def merge_rank" in snippet["content"]
    assert snippet["start_line"] == 1
    assert snippet["end_line"] == 2


def test_import_scip_json_marks_high_confidence_provenance(tmp_path: Path):
    repo = _make_sample_repo(tmp_path)
    store = LocalGraphStore(repo)
    store.index_repo()

    scip_payload = {
        "documents": [
            {
                "relativePath": "demo/leaf.py",
                "symbols": [
                    {
                        "symbol": "scip-python python demo 0.1 `demo.leaf`/merge_rank().",
                        "displayName": "merge_rank",
                    }
                ],
                "occurrences": [
                    {
                        "symbol": "scip-python python demo 0.1 `demo.leaf`/merge_rank().",
                        "range": [0, 4, 14],
                        "symbolRoles": 1,
                    }
                ],
            },
            {
                "relativePath": "demo/mid.py",
                "occurrences": [
                    {
                        "symbol": "scip-python python demo 0.1 `demo.leaf`/merge_rank().",
                        "range": [3, 11, 21],
                        "symbolRoles": 0,
                    }
                ],
            },
        ]
    }
    scip_file = tmp_path / "index.scip.json"
    scip_file.write_text(json.dumps(scip_payload), encoding="utf-8")

    imported = store.import_scip_json(scip_file)
    assert imported["scip_symbols"] >= 1
    assert imported["scip_edges"] >= 1

    impact = store.impact_analysis("merge_rank", max_depth=3)
    assert impact["resolution"] == "scip"
    assert impact["confidence"] == "high"


def test_polyglot_ts_and_go_symbol_and_call_extraction(tmp_path: Path):
    (tmp_path / "auth.ts").write_text(
        "export function verifyJwt(tok: string) {\n  return tok.length > 0;\n}\n",
        encoding="utf-8",
    )
    (tmp_path / "route.ts").write_text(
        "import { verifyJwt } from './auth';\nexport function handleApi(tok: string) {\n  return verifyJwt(tok);\n}\n",
        encoding="utf-8",
    )
    store = LocalGraphStore(tmp_path)
    store.index_repo()

    impact = store.impact_analysis("verifyJwt", max_depth=2)
    assert any(c["name"] == "handleApi" for c in impact["callers"])
