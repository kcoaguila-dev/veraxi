"""Tests for the Repo X-Ray query layer and MCP tools.

The query layer runs against an in-memory fake implementing the
CodeGraphClient protocol over a parsed fixture graph — no Neo4j,
no network. The Neo4j adapter is exercised with a recording stub to
prove its Cypher stays parameterized.
"""

import asyncio
from collections import Counter
from pathlib import Path

import pytest
from backend.ingestion.code_graph import CodeGraph, parse_repo
from backend.retrieval.code_queries import (
    Neo4jCodeGraphClient,
    code_source_url,
    impact_analysis,
    indexed_file,
    list_code_files,
    repo_overview,
    symbol_lookup,
)
from backend.tests.test_code_graph import FIXTURE_FILES


@pytest.fixture()
def parsed(tmp_path: Path) -> CodeGraph:
    root = tmp_path / "repo"
    for relative, content in FIXTURE_FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return parse_repo(root)


class FakeCodeGraphClient:
    """In-memory CodeGraphClient over a parsed CodeGraph."""

    def __init__(self, graph: CodeGraph):
        self.graph = graph
        self._by_qn = {node.qualified_name: node for node in graph.nodes}

    def _row(self, node):
        return {
            "label": node.label,
            "name": node.name,
            "qualified_name": node.qualified_name,
            "path": node.path,
            "line": node.line,
            "end_line": node.end_line,
            "language": node.language,
            "repo_key": node.repo_key,
        }

    def find_symbols(self, tenant_id, *, qualified_name=None, name=None, repo_key=None):
        return [
            self._row(node)
            for node in self.graph.nodes
            if (
                (qualified_name is not None and node.qualified_name == qualified_name)
                or (qualified_name is None and name is not None and node.name == name)
            )
            and (repo_key is None or node.repo_key == repo_key)
        ]

    def find_file(self, tenant_id, path, repo_key=None):
        for node in self.graph.nodes:
            if (
                node.label == "CodeFile"
                and node.path == path
                and (repo_key is None or node.repo_key == repo_key)
            ):
                return self._row(node)
        return None

    def list_files(self, tenant_id, repo_key=None, q=None, limit=50):
        rows = [
            self._row(node)
            for node in self.graph.nodes
            if node.label == "CodeFile"
            and (repo_key is None or node.repo_key == repo_key)
            and (
                q is None
                or q.lower() in node.path.lower()
                or q.lower() in (node.name or "").lower()
            )
        ]
        rows.sort(key=lambda r: r["path"])
        return rows[:limit]

    def incoming_edges(self, tenant_id, target_qns, repo_key=None):
        rows = []
        for edge in self.graph.edges:
            if edge.type not in ("CALLS", "IMPORTS"):
                continue
            if edge.target_qn not in target_qns:
                continue
            if repo_key is not None and edge.repo_key != repo_key:
                continue
            source = self._by_qn.get(edge.source_qn)
            if source is None:
                continue
            rows.append(
                {
                    "source_qn": edge.source_qn,
                    "source_name": source.name,
                    "source_label": source.label,
                    "source_path": source.path,
                    "source_line": source.line,
                    "source_end_line": source.end_line,
                    "source_repo_key": source.repo_key,
                    "edge_type": edge.type,
                    "target_qn": edge.target_qn,
                }
            )
        return rows

    def index_meta(self, tenant_id, repo_key=None):
        # The fixture graph is parsed in memory and never ingested:
        # no provenance stamp exists for it.
        return None

    def index_metas(self, tenant_id):
        return []

    def _scoped_nodes(self, path_prefix, repo_key=None):
        return [
            node
            for node in self.graph.nodes
            if (path_prefix is None or node.path.startswith(path_prefix))
            and (repo_key is None or node.repo_key == repo_key)
        ]

    def node_counts(self, tenant_id, path_prefix=None, repo_key=None):
        return dict(Counter(n.label for n in self._scoped_nodes(path_prefix, repo_key)))

    def edge_counts(self, tenant_id, path_prefix=None, repo_key=None):
        scoped = {
            (n.repo_key, n.qualified_name)
            for n in self._scoped_nodes(path_prefix, repo_key)
        }
        return dict(
            Counter(
                edge.type
                for edge in self.graph.edges
                if (edge.repo_key, edge.source_qn) in scoped
            )
        )

    def top_connected(self, tenant_id, path_prefix=None, limit=10, repo_key=None):
        degree: Counter = Counter()
        for edge in self.graph.edges:
            degree[(edge.repo_key, edge.source_qn)] += 1
            degree[(edge.repo_key, edge.target_qn)] += 1
        rows = []
        for node in self._scoped_nodes(path_prefix, repo_key):
            rows.append(
                {
                    "qualified_name": node.qualified_name,
                    "name": node.name,
                    "label": node.label,
                    "path": node.path,
                    "repo_key": node.repo_key,
                    "connections": degree[(node.repo_key, node.qualified_name)],
                }
            )
        rows.sort(key=lambda r: (-r["connections"], r["qualified_name"]))
        return rows[:limit]


@pytest.fixture()
def fake(parsed) -> FakeCodeGraphClient:
    return FakeCodeGraphClient(parsed)


def test_symbol_lookup_exact_qualified_first(fake):
    result = symbol_lookup("pkg.helpers.shout", tenant_id="t", client=fake)
    assert result["match_type"] == "qualified_name"
    assert [m["qualified_name"] for m in result["matches"]] == ["pkg.helpers.shout"]


def test_symbol_lookup_simple_name_fallback(fake):
    result = symbol_lookup("shout", tenant_id="t", client=fake)
    assert result["match_type"] == "name"
    assert {m["qualified_name"] for m in result["matches"]} == {
        "pkg.helpers.shout",
        "pkg.other.shout",
    }


def test_symbol_lookup_missing(fake):
    result = symbol_lookup("does_not_exist", tenant_id="t", client=fake)
    assert result["match_type"] is None
    assert result["matches"] == []


def test_indexed_file_returns_code_file_row(fake):
    row = indexed_file("pkg/helpers.py", tenant_id="t", client=fake)
    assert row is not None
    assert row["path"] == "pkg/helpers.py"
    assert row["label"] == "CodeFile"
    assert row["language"] == "python"


def test_indexed_file_missing_path(fake):
    assert indexed_file("pkg/nope.py", tenant_id="t", client=fake) is None


def test_indexed_file_blank_path(fake):
    assert indexed_file("", tenant_id="t", client=fake) is None
    assert indexed_file("   ", tenant_id="t", client=fake) is None


def test_impact_transitive_callers(fake):
    result = impact_analysis("pkg.helpers.shout", tenant_id="t", client=fake)
    assert result["found"] is True
    by_qn = {item["qualified_name"]: item for item in result["impacted"]}
    assert by_qn["pkg.core.render"]["depth"] == 1
    assert by_qn["pkg.core.render"]["via_edge"] == "CALLS"
    assert by_qn["pkg.core.LoudGreeter.greet"]["depth"] == 1
    assert by_qn["pkg.app.main"]["depth"] == 2
    assert by_qn["cli.run"]["depth"] == 3
    # The symbol itself is never reported as impacted.
    assert "pkg.helpers.shout" not in by_qn


def test_impact_respects_max_depth(fake):
    result = impact_analysis(
        "pkg.helpers.shout", tenant_id="t", max_depth=1, client=fake
    )
    qns = {item["qualified_name"] for item in result["impacted"]}
    assert "pkg.core.render" in qns
    assert "pkg.app.main" not in qns


def test_impact_via_imports_on_module(fake):
    result = impact_analysis("pkg.helpers", tenant_id="t", client=fake)
    by_qn = {item["qualified_name"]: item for item in result["impacted"]}
    assert by_qn["pkg.core"]["depth"] == 1
    assert by_qn["pkg.core"]["via_edge"] == "IMPORTS"
    assert by_qn["pkg.app"]["depth"] == 2
    assert by_qn["cli"]["depth"] == 3


def test_impact_unknown_symbol(fake):
    result = impact_analysis("nope", tenant_id="t", client=fake)
    assert result["found"] is False
    assert result["impacted"] == []


def test_repo_overview_counts(fake, parsed):
    result = repo_overview(tenant_id="t", client=fake)
    assert result["total_nodes"] == len(parsed.nodes)
    assert result["total_edges"] == len(parsed.edges)
    assert result["node_counts"]["Class"] >= 3
    assert result["node_counts"]["Function"] >= 6
    assert result["edge_counts"]["CALLS"] >= 5
    assert result["edge_counts"]["IMPORTS"] >= 5
    connections = [row["connections"] for row in result["top_connected"]]
    assert connections == sorted(connections, reverse=True)
    assert connections[0] > 0


def test_edge_counts_includes_references():
    """edge_counts() must include REFERENCES so SCIP-backed graphs report reference edges."""
    from backend.retrieval.code_queries import Neo4jCodeGraphClient

    captured: list[str] = []

    class _RecordingClient:
        def execute_read(self, query, parameters=None):
            captured.append(query)
            return [{"edge_type": "REFERENCES", "count": 42}, {"edge_type": "CALLS", "count": 7}]

    adapter = Neo4jCodeGraphClient(neo4j_client=_RecordingClient())
    counts = adapter.edge_counts(tenant_id="t")
    assert counts["REFERENCES"] == 42
    assert counts["CALLS"] == 7
    assert "'REFERENCES'" in captured[0]


def test_repo_overview_path_prefix(fake):
    result = repo_overview(tenant_id="t", path_prefix="lib/", client=fake)
    assert result["node_counts"] == {"CodeFile": 1, "CodeModule": 1, "Class": 1, "Function": 1}


# ---------------------------------------------------------------------------
# Citation URLs (file:// with line anchors)
# ---------------------------------------------------------------------------


def test_code_source_url_variants():
    # Full range when both lines are known.
    assert (
        code_source_url("pkg/helpers.py", 1, 2) == "file://pkg/helpers.py#L1-L2"
    )
    # Start line only: single-line anchor, no invented end.
    assert code_source_url("pkg/helpers.py", 5, None) == "file://pkg/helpers.py#L5"
    assert code_source_url("pkg/helpers.py", 5, 5) == "file://pkg/helpers.py#L5"
    # No usable line data: plain file URL, no anchor.
    assert code_source_url("pkg/helpers.py", None, None) == "file://pkg/helpers.py"
    assert code_source_url("pkg/helpers.py", 0, None) == "file://pkg/helpers.py"
    # No path: no citation target at all.
    assert code_source_url("", 1, 2) is None
    assert code_source_url(None, 1, 2) is None


def test_symbol_lookup_match_carries_line_anchored_url(fake):
    result = symbol_lookup("pkg.helpers.shout", tenant_id="t", client=fake)
    match = result["matches"][0]
    assert match["line"] == 1
    assert match["end_line"] == 2
    assert match["url"] == "file://pkg/helpers.py#L1-L2"


def test_impact_entries_carry_line_anchored_urls(fake):
    result = impact_analysis("pkg.helpers.shout", tenant_id="t", client=fake)
    assert result["roots"][0]["url"] == "file://pkg/helpers.py#L1-L2"
    by_qn = {item["qualified_name"]: item for item in result["impacted"]}
    render = by_qn["pkg.core.render"]
    assert render["line"] == 10
    assert render["end_line"] == 11
    assert render["url"] == "file://pkg/core.py#L10-L11"
    greet = by_qn["pkg.core.LoudGreeter.greet"]
    assert greet["url"] == "file://pkg/core.py#L6-L7"


def test_repo_overview_top_connected_plain_file_urls(fake):
    result = repo_overview(tenant_id="t", client=fake)
    assert result["top_connected"]
    for row in result["top_connected"]:
        # top_connected rows carry a path but no line: plain file:// URL.
        assert row["url"] == f"file://{row['path']}"
        assert "#" not in row["url"]


# ---------------------------------------------------------------------------
# MCP tool wrappers + registration
# ---------------------------------------------------------------------------


def test_mcp_tools_return_dicts(fake):
    from backend.mcp_server.tools.code_tools import (
        code_impact,
        code_overview,
        code_symbol,
        tool_schemas,
    )

    assert {d["function"]["name"] for d in tool_schemas()} == {
        "code_symbol",
        "code_impact",
        "code_overview",
    }
    symbol = code_symbol("pkg.helpers.shout", tenant_id="t", client=fake)
    assert symbol["matches"][0]["qualified_name"] == "pkg.helpers.shout"
    impact = code_impact("shout", tenant_id="t", client=fake)
    assert impact["found"] is True
    overview = code_overview(tenant_id="t", client=fake)
    assert overview["total_nodes"] > 0


def test_tools_registered_in_dispatch_and_mcp_server(fake, monkeypatch):
    from backend.mcp_server.handlers.tool_registry import TOOL_HANDLERS
    from backend.mcp_server.handlers.tool_schemas import REGISTERED_TOOLS
    from backend.mcp_server.tool_dispatch import get_tools

    names = {tool.name for tool in REGISTERED_TOOLS}
    assert {"mcp_code_symbol", "mcp_code_impact", "mcp_code_overview"} <= names
    assert {"mcp_code_symbol", "mcp_code_impact", "mcp_code_overview"} <= set(
        TOOL_HANDLERS
    )

    tools = asyncio.run(get_tools({"file_search_enabled": True}, tenant_id="t"))
    function_names = {t["function"]["name"] for t in tools}
    assert {"code_symbol", "code_impact", "code_overview"} <= function_names


def test_dispatch_execute_single_tool(monkeypatch, fake):
    import backend.mcp_server.tools.code_tools as code_tools_module
    from backend.mcp_server.tool_dispatch import _execute_single_tool

    original = code_tools_module.code_symbol
    monkeypatch.setattr(
        code_tools_module,
        "code_symbol",
        lambda name, tenant_id="default", client=None: original(
            name, tenant_id=tenant_id, client=fake
        ),
    )
    hits, graph_hits = _execute_single_tool(
        "code_symbol",
        {"name": "pkg.helpers.shout"},
        "t",
        {"file_search_enabled": True},
    )
    assert graph_hits == []
    assert hits[0].payload["matches"][0]["name"] == "shout"
    assert hits[0].sources == ["Repo X-Ray"]

    # Gated off like query_graph when file search is disabled.
    hits, graph_hits = _execute_single_tool(
        "code_symbol", {"name": "x"}, "t", {"file_search_enabled": False}
    )
    assert hits == [] and graph_hits == []


# ---------------------------------------------------------------------------
# Neo4j adapter: parameterized Cypher only
# ---------------------------------------------------------------------------


class RecordingNeo4jStub:
    def __init__(self):
        self.calls = []

    def execute_read(self, query, parameters=None):
        self.calls.append((query, parameters or {}))
        return []


def test_neo4j_adapter_parameterized():
    stub = RecordingNeo4jStub()
    client = Neo4jCodeGraphClient(stub)
    client.find_symbols("tenant-a", qualified_name="pkg.helpers.shout")
    client.find_symbols("tenant-a", name="shout")
    client.incoming_edges("tenant-a", ["pkg.helpers.shout"])
    client.node_counts("tenant-a", "pkg/")
    client.edge_counts("tenant-a")
    client.top_connected("tenant-a", limit=5)

    assert len(stub.calls) == 6
    for query, params in stub.calls:
        assert "tenant-a" not in query
        assert "pkg.helpers.shout" not in query
        assert params["tenant_id"] == "tenant-a"
    assert stub.calls[2][1]["target_qns"] == ["pkg.helpers.shout"]
    assert stub.calls[2][1]["edge_types"] == ["CALLS", "IMPORTS", "REFERENCES"]


# ---------------------------------------------------------------------------
# Code Mode Phase 1: list_code_files + source_scope propagation
# ---------------------------------------------------------------------------


class TestListCodeFiles:
    def test_lists_all_code_files(self, fake):
        rows = list_code_files(tenant_id="t", client=fake)
        paths = [r["path"] for r in rows]
        assert paths == sorted(paths)
        assert "pkg/helpers.py" in paths
        assert all(r["label"] == "CodeFile" for r in rows)

    def test_q_substring_filters_path_and_name(self, fake):
        rows = list_code_files(tenant_id="t", q="HELPERS", client=fake)
        assert [r["path"] for r in rows] == ["pkg/helpers.py"]
        assert list_code_files(tenant_id="t", q="nope", client=fake) == []

    def test_limit_is_respected(self, fake):
        rows = list_code_files(tenant_id="t", limit=1, client=fake)
        assert len(rows) == 1

    def test_neo4j_adapter_parameterized(self):
        stub = RecordingNeo4jStub()
        client = Neo4jCodeGraphClient(stub)
        evil = "x' OR 1=1 //"
        client.list_files("tenant-a", repo_key=evil, q=evil, limit=5)
        assert len(stub.calls) == 1
        query, params = stub.calls[0]
        # Injection attempt travels only as a parameter, never in Cypher.
        assert evil not in query
        assert params["tenant_id"] == "tenant-a"
        assert params["repo_key"] == evil
        assert params["q"] == evil.lower()
        assert params["limit"] == 5
        assert "(n:CodeFile)" in query


def test_query_graph_source_scope_is_parameterized():
    from unittest.mock import patch

    from backend.mcp_server.tools import query_graph as qg_module

    evil_repo = "repo' OR 1=1 //"
    with (
        patch.object(qg_module, "get_config", lambda: object()),
        patch.object(qg_module, "Neo4jStorageClient") as mock_client,
    ):
        instance = mock_client.from_config.return_value
        instance.execute_read.return_value = []
        qg_module.query_graph(
            "Alice",
            tenant_id="t1",
            source_scope={"repo_key": evil_repo},
        )
        query, params = instance.execute_read.call_args[0]
        assert evil_repo not in query
        assert params["repo_key"] == evil_repo
        assert "$repo_key" in query
        # Shared public nodes are NOT repo-filtered: the filter only
        # applies to code labels, and the public CVE clause survives.
        assert "start:CVE" in query
        assert "NOT (start:CodeFile" in query
        assert "NOT (end:CodeFile" in query

    # Without a scope, repo_key stays None (unfiltered).
    with (
        patch.object(qg_module, "get_config", lambda: object()),
        patch.object(qg_module, "Neo4jStorageClient") as mock_client,
    ):
        instance = mock_client.from_config.return_value
        instance.execute_read.return_value = []
        qg_module.query_graph("Alice", tenant_id="t1")
        _query, params = instance.execute_read.call_args[0]
        assert params["repo_key"] is None


def test_search_vectors_passes_source_scope_to_qdrant():
    from unittest.mock import patch

    from backend.mcp_server.tools import search_vectors as sv_module
    from backend.storage.qdrant_client import scope_filter_values

    captured = {}

    class FakeQdrant:
        def search_hybrid(self, **kwargs):
            captured.update(kwargs)
            return [{"id": "1", "score": 0.9, "payload": {"content": "x"}}]

    with (
        patch.object(sv_module, "embed_text", lambda text: [0.1]),
        patch.object(
            sv_module, "embed_text_sparse", lambda text: {"indices": [], "values": []}
        ),
        patch.object(
            sv_module.QdrantStorageClient, "from_config", lambda cfg: FakeQdrant()
        ),
    ):
        hits = sv_module.search_vectors(
            "query", tenant_id="t1", source_scope={"repo_key": "owner/repo"}
        )
    assert hits[0].payload == {"content": "x"}
    assert captured["source_scope"] == {"repo_key": "owner/repo"}
    assert captured["tenant_id"] == "t1"

    # Scope extraction accepts singular/plural + selected_sources shapes.
    assert scope_filter_values({"repo_key": "a/b"}) == (["a/b"], [])
    assert scope_filter_values(
        {"repo_keys": ["a/b", "c/d"], "source_ids": ["s1"]}
    ) == (["a/b", "c/d"], ["s1"])
    assert scope_filter_values({"selected_sources": {"source_id": "s9"}}) == (
        [],
        ["s9"],
    )
    assert scope_filter_values(None) == ([], [])


def test_search_hybrid_scoped_filter_matches_ingestion_payload_keys():
    """Phase 1 (1.3): scoped search must filter on keys ingestion writes.

    Document points carry `source` / `document_id` (never `source_id`),
    and code points do not exist in Qdrant, so a `repo_key` condition
    must never be emitted — it silently returned zero hits.
    """
    from unittest.mock import MagicMock

    from backend.storage.qdrant_client import QdrantStorageClient

    storage = QdrantStorageClient.__new__(QdrantStorageClient)
    mock_client = MagicMock()
    mock_resp = MagicMock()
    mock_resp.points = []
    mock_client.query_points.return_value = mock_resp
    storage.client = mock_client

    def _filter_keys(flt, acc):
        for cond in (flt.must or []) + (flt.should or []) + (flt.must_not or []):
            key = getattr(cond, "key", None)
            if key:
                acc.add(key)
            if hasattr(cond, "must") or hasattr(cond, "should"):
                _filter_keys(cond, acc)
        return acc

    storage.search_hybrid(
        collection_name="c",
        query_vector=[0.1, 0.2],
        sparse_query_vector={"indices": [], "values": []},
        tenant_id="t1",
        source_scope={"source_ids": ["guide.pdf"], "repo_keys": ["a/b"]},
    )
    flt = mock_client.query_points.call_args.kwargs["prefetch"][0].filter
    keys = _filter_keys(flt, set())
    assert "source" in keys
    assert "document_id" in keys
    assert "source_id" not in keys
    assert "repo_key" not in keys

    # Repo-only scope must not narrow the tenant document search.
    mock_client.query_points.reset_mock()
    storage.search_hybrid(
        collection_name="c",
        query_vector=[0.1, 0.2],
        sparse_query_vector={"indices": [], "values": []},
        tenant_id="t1",
        source_scope={"repo_key": "a/b"},
    )
    flt2 = mock_client.query_points.call_args.kwargs["prefetch"][0].filter
    keys2 = _filter_keys(flt2, set())
    assert "repo_key" not in keys2
    assert "source" not in keys2


def test_scope_filter_values_accepts_selected_sources_list():
    from backend.storage.qdrant_client import scope_filter_values

    assert scope_filter_values({"selected_sources": ["guide.pdf", "a/b"]}) == (
        [],
        ["guide.pdf", "a/b"],
    )
    assert scope_filter_values(
        {"selected_sources": [{"repo_key": "a/b"}, {"source_id": "s1"}]}
    ) == (["a/b"], ["s1"])


def test_query_graph_multi_repo_scope_is_parameterized():
    """Phase 1 (1.4): multi-repo scopes must not widen to all repos."""
    from unittest.mock import patch

    from backend.mcp_server.tools import query_graph as qg_module

    with (
        patch.object(qg_module, "get_config", lambda: object()),
        patch.object(qg_module, "Neo4jStorageClient") as mock_client,
    ):
        instance = mock_client.from_config.return_value
        instance.execute_read.return_value = []
        qg_module.query_graph(
            "Alice",
            tenant_id="t1",
            source_scope={"repo_keys": ["a/b", "c/d"]},
        )
        query, params = instance.execute_read.call_args[0]
        assert params["repo_keys"] == ["a/b", "c/d"]
        assert "a/b" not in query and "c/d" not in query
        assert "$repo_keys" in query
        # Every node in the path is repo-scoped, not just start/end.
        assert "all(n IN nodes(path)" in query
        assert "coalesce(n.repo_key, '') IN $repo_keys" in query
        assert params["exclude_code_nodes"] is False


def test_query_graph_source_ids_only_scope_excludes_code_nodes():
    """Phase 1 (1.4): a sources-only scope must not traverse code repos."""
    from unittest.mock import patch

    from backend.mcp_server.tools import query_graph as qg_module

    with (
        patch.object(qg_module, "get_config", lambda: object()),
        patch.object(qg_module, "Neo4jStorageClient") as mock_client,
    ):
        instance = mock_client.from_config.return_value
        instance.execute_read.return_value = []
        qg_module.query_graph(
            "Alice",
            tenant_id="t1",
            source_scope={"selected_sources": ["guide.pdf"]},
        )
        query, params = instance.execute_read.call_args[0]
        assert params["repo_keys"] == []
        assert params["exclude_code_nodes"] is True
        assert "$exclude_code_nodes" in query


@pytest.mark.asyncio
async def test_code_list_files_and_read_file_auto_select_single_repo():
    from unittest.mock import AsyncMock, patch

    from backend.mcp_server.tools.code_tools import code_list_files, code_read_file

    with (
        patch(
            "backend.retrieval.code_queries.list_indexed_repos",
            return_value=[{"repo_key": "owner/only-repo"}],
        ),
        patch(
            "backend.services.repo_files.list_repo_entries",
            new=AsyncMock(return_value={"repo_key": "owner/only-repo", "entries": []}),
        ) as mock_list,
        patch(
            "backend.services.repo_files.read_repo_file",
            new=AsyncMock(return_value={"repo_key": "owner/only-repo", "path": "README.md", "content": "hi"}),
        ) as mock_read,
    ):
        listed = await code_list_files(tenant_id="default")
        assert listed["repo_key"] == "owner/only-repo"
        mock_list.assert_awaited_once_with("default", "owner/only-repo", path="", pattern=None, limit=80)

        read = await code_read_file("README.md", tenant_id="default")
        assert read["repo_key"] == "owner/only-repo"
        mock_read.assert_awaited_once()


@pytest.mark.asyncio
async def test_code_list_files_hints_available_repos_when_multiple_indexed():
    from unittest.mock import patch

    from backend.mcp_server.tools.code_tools import code_list_files

    with patch(
        "backend.retrieval.code_queries.list_indexed_repos",
        return_value=[{"repo_key": "owner/repo-a"}, {"repo_key": "owner/repo-b"}],
    ):
        res = await code_list_files(tenant_id="default")
        assert "owner/repo-a" in res["error"]
        assert "owner/repo-b" in res["error"]
