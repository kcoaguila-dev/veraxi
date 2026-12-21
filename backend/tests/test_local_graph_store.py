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


def test_read_lines_rejects_sibling_prefix_path_traversal(tmp_path: Path):
    import pytest

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "ok.py").write_text("x = 1\n", encoding="utf-8")

    sibling = tmp_path / "repo_secret"
    sibling.mkdir()
    (sibling / "leak.py").write_text("SECRET = 'top-secret'\n", encoding="utf-8")

    store = LocalGraphStore(repo)
    with pytest.raises(ValueError, match="escapes repository root"):
        store.read_lines("../repo_secret/leak.py", 1, 5)


def test_fts5_indexes_symbols_beyond_4000_chars(tmp_path: Path):
    padding = "# filler line to push symbol past 4000 chars\n" * 120
    (tmp_path / "large.py").write_text(
        padding + "\ndef deep_tail_needle_fn():\n    return 42\n",
        encoding="utf-8",
    )
    store = LocalGraphStore(tmp_path)
    store.index_repo()

    hits = store.search_code("deep_tail_needle_fn", limit=5)
    assert any("large.py" in h["file_path"] for h in hits)


def test_python_ast_resolves_relative_imports_self_methods_and_aliases(tmp_path: Path):
    pkg = tmp_path / "my_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "helpers.py").write_text(
        "def target_fn(x):\n    return x * 2\n",
        encoding="utf-8",
    )
    (pkg / "service.py").write_text(
        "from .helpers import target_fn\n"
        "aliased_target = target_fn\n\n"
        "class Worker:\n"
        "    def step_two(self, v):\n"
        "        return aliased_target(v)\n\n"
        "    def step_one(self, v):\n"
        "        return self.step_two(v)\n",
        encoding="utf-8",
    )

    store = LocalGraphStore(tmp_path)
    store.index_repo()

    impact = store.impact_analysis("target_fn", max_depth=4)
    caller_names = {c["name"] for c in impact["callers"]}
    assert "step_two" in caller_names
    assert "step_one" in caller_names


def test_fts5_search_deduplicates_multi_chunk_files(tmp_path: Path):
    big_chunk = "def needle_shared_token():\n    return 1\n" + ("# needle_shared_token pad\n" * 200)
    (tmp_path / "big.py").write_text(big_chunk + big_chunk, encoding="utf-8")
    (tmp_path / "small.py").write_text("def needle_shared_token():\n    return 2\n", encoding="utf-8")

    store = LocalGraphStore(tmp_path)
    store.index_repo()

    hits = store.search_code("needle_shared_token", limit=2)
    files = [h["file_path"] for h in hits]
    assert len(files) == 2
    assert set(files) == {"big.py", "small.py"}


def test_diff_blast_radius_uses_three_dot_merge_base_to_exclude_main_commits(tmp_path: Path):
    import subprocess

    def _git(*args: str) -> None:
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    _git("init", "-b", "main")
    _git("config", "user.email", "ci@example.com")
    _git("config", "user.name", "CI")

    (tmp_path / "core.py").write_text("def core_fn():\n    return 1\n", encoding="utf-8")
    (tmp_path / "other.py").write_text("def other_fn():\n    return 1\n", encoding="utf-8")
    _git("add", ".")
    _git("commit", "-m", "base")

    # Branch off main and modify core.py
    _git("checkout", "-b", "feat")
    (tmp_path / "core.py").write_text("def core_fn():\n    return 2\n", encoding="utf-8")
    _git("add", "core.py")
    _git("commit", "-m", "feat change")

    # Advance main with an unrelated commit to other.py
    _git("checkout", "main")
    (tmp_path / "other.py").write_text("def other_fn():\n    return 99\n", encoding="utf-8")
    _git("add", "other.py")
    _git("commit", "-m", "unrelated main change")

    # Switch back to feat and compute blast radius vs main
    _git("checkout", "feat")
    store = LocalGraphStore(tmp_path)
    store.index_repo()
    blast = store.diff_blast_radius(base_ref="main")
    assert blast["changed_files"] == ["core.py"]
