"""Neo4j batched persistence and payload ingestion for code intelligence graphs."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from backend.ingestion.code_graph import (
    EDGE_TYPES,
    NODE_LABELS,
    CodeEdge,
    CodeGraph,
    CodeNode,
    ProgressCallback,
    _load_config,
    _parse_shard,
    collect_parseable_files,
    derive_repo_key,
    git_head_sha,
    parse_repo,
    write_index_meta,
)
from backend.ingestion.graph_write import (
    structural_key,
    upsert_structural_edge,
    upsert_structural_node,
)

logger = logging.getLogger(__name__)


def _key_identifier(repo_key: str, qualified_name: str) -> str:
    """Identifier segment of a code node's structural key.

    Namespaced by repo — ``<repo_key>::<qualified_name>`` — so two
    repos in one tenant never share a node identity. An empty
    ``repo_key`` (a graph built by hand, outside every ingestion
    path) keeps the historical un-namespaced identifier.
    """
    return f"{repo_key}::{qualified_name}" if repo_key else qualified_name


def _write_node(client: Any, node: CodeNode, tenant_id: str) -> None:

    upsert_structural_node(
        client,
        label=node.label,
        allowed_labels=NODE_LABELS,
        key_field="code_key",
        key_value=structural_key(
            tenant_id, node.label, _key_identifier(node.repo_key, node.qualified_name)
        ),
        properties=node.properties(tenant_id),
    )


def _write_placeholder_node(
    client: Any,
    edge: CodeEdge,
    tenant_id: str,
    parsed_keys: set[tuple[str, str, str]],
) -> None:
    """Create a bare node for a resolved target outside the parsed tree."""
    if (edge.repo_key, edge.target_label, edge.target_qn) in parsed_keys:
        return
    if edge.target_label not in NODE_LABELS:
        return
    name = edge.target_qn.rsplit(".", 1)[-1].rsplit("/", 1)[-1]
    placeholder = CodeNode(
        label=edge.target_label,
        name=name,
        qualified_name=edge.target_qn,
        path="",
        line=0,
        language="",
        resolved=False,
        repo_key=edge.repo_key,
    )
    _write_node(client, placeholder, tenant_id)


def _write_edge(client: Any, edge: CodeEdge, tenant_id: str) -> None:

    upsert_structural_edge(
        client,
        edge_type=edge.type,
        allowed_edge_types=EDGE_TYPES,
        key_field="code_key",
        from_key=structural_key(
            tenant_id, edge.source_label, _key_identifier(edge.repo_key, edge.source_qn)
        ),
        to_key=structural_key(
            tenant_id, edge.target_label, _key_identifier(edge.repo_key, edge.target_qn)
        ),
        tenant_id=tenant_id,
    )


_BATCH_WRITE_THRESHOLD = 100


def _collect_placeholder_nodes(
    edges: list[CodeEdge],
    parsed_keys: set[tuple[str, str, str]],
) -> list[CodeNode]:
    """Deduplicate bare placeholder nodes for resolved targets outside the parsed tree."""
    seen: set[tuple[str, str, str]] = set()
    placeholders: list[CodeNode] = []
    for edge in edges:
        key = (edge.repo_key, edge.target_label, edge.target_qn)
        if key in parsed_keys or key in seen or edge.target_label not in NODE_LABELS:
            continue
        seen.add(key)
        name = edge.target_qn.rsplit(".", 1)[-1].rsplit("/", 1)[-1]
        placeholders.append(
            CodeNode(
                label=edge.target_label,
                name=name,
                qualified_name=edge.target_qn,
                path="",
                line=0,
                language="",
                resolved=False,
                repo_key=edge.repo_key,
            )
        )
    return placeholders


def _write_code_graph_batched(
    client: Any,
    graph: CodeGraph,
    placeholders: list[CodeNode],
    tenant_id: str,
    progress_callback: ProgressCallback | None = None,
) -> None:
    """Persist nodes and edges in UNWIND batches grouped by label/edge type."""
    from backend.ingestion.graph_write import (
        ensure_structural_indexes,
        upsert_structural_edges_batch,
        upsert_structural_nodes_batch,
    )

    nodes_by_label: dict[str, list[dict[str, Any]]] = {}
    for node in (*graph.nodes, *placeholders):
        key = structural_key(
            tenant_id, node.label, _key_identifier(node.repo_key, node.qualified_name)
        )
        props = node.properties(tenant_id)
        props["code_key"] = key
        nodes_by_label.setdefault(node.label, []).append(
            {"key": key, "properties": props}
        )

    ensure_structural_indexes(
        client,
        labels=tuple(nodes_by_label.keys()),
        allowed_labels=NODE_LABELS,
        key_field="code_key",
    )

    total_nodes = sum(len(rows) for rows in nodes_by_label.values())
    written_nodes = 0
    for label, rows in nodes_by_label.items():
        upsert_structural_nodes_batch(
            client,
            label=label,
            allowed_labels=NODE_LABELS,
            key_field="code_key",
            rows=rows,
        )
        written_nodes += len(rows)
        if progress_callback is not None and total_nodes > 0:
            progress_callback(
                "writing_graph", f"Writing graph ({written_nodes}/{total_nodes} nodes)…"
            )

    edges_by_group: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for edge in graph.edges:
        edges_by_group.setdefault(
            (edge.type, edge.source_label, edge.target_label), []
        ).append(
            {
                "from_key": structural_key(
                    tenant_id,
                    edge.source_label,
                    _key_identifier(edge.repo_key, edge.source_qn),
                ),
                "to_key": structural_key(
                    tenant_id,
                    edge.target_label,
                    _key_identifier(edge.repo_key, edge.target_qn),
                ),
            }
        )

    total_edges = sum(len(rows) for rows in edges_by_group.values())
    written_edges = 0
    for (edge_type, source_label, target_label), rows in edges_by_group.items():
        upsert_structural_edges_batch(
            client,
            edge_type=edge_type,
            allowed_edge_types=EDGE_TYPES,
            key_field="code_key",
            rows=rows,
            tenant_id=tenant_id,
            source_label=source_label,
            target_label=target_label,
            allowed_labels=NODE_LABELS,
        )
        written_edges += len(rows)
        if progress_callback is not None and total_edges > 0:
            progress_callback(
                "writing_graph", f"Linking edges ({written_edges}/{total_edges})…"
            )


def write_code_graph(
    client: Any,
    graph: CodeGraph,
    tenant_id: str = "default",
    progress_callback: ProgressCallback | None = None,
) -> dict[str, int]:
    """Persist a parsed :class:`CodeGraph` to Neo4j via ``client``.

    ``client`` is the existing Neo4j storage client (anything exposing
    ``execute_write(query, parameters)``, e.g. ``Neo4jStorageClient``).
    Every query is parameterized; labels/relationship types are
    interpolated only from this module's whitelists. Code nodes carry
    no Qdrant point ID (see module docstring). Returns write counts.
    """
    parsed_keys = {node.key for node in graph.nodes}
    if len(graph.nodes) + len(graph.edges) >= _BATCH_WRITE_THRESHOLD:
        placeholders = _collect_placeholder_nodes(graph.edges, parsed_keys)
        _write_code_graph_batched(
            client, graph, placeholders, tenant_id, progress_callback=progress_callback
        )
        return {"nodes_written": len(graph.nodes), "edges_written": len(graph.edges)}

    for node in graph.nodes:
        _write_node(client, node, tenant_id)
    for edge in graph.edges:
        _write_placeholder_node(client, edge, tenant_id, parsed_keys)
    for edge in graph.edges:
        _write_edge(client, edge, tenant_id)
    return {"nodes_written": len(graph.nodes), "edges_written": len(graph.edges)}


MAX_INGEST_NODES = 200_000
MAX_INGEST_EDGES = 500_000


def graph_from_payload(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    repo_key: str = "",
) -> CodeGraph:
    """Build a :class:`CodeGraph` from a pre-parsed payload.

    Used by ``POST /api/v1/code/ingest-graph``: a client (the CLI's
    ``xray index --local``) parses a repo it can read and uploads the
    graph, so the server needs no filesystem access to that repo.
    Labels / edge types are validated against this module's whitelists;
    anything else is dropped (fail closed). ``resolved`` defaults to
    True and is only False for client-marked external placeholders.
    The whole payload is one repo: every node and edge is stamped
    with ``repo_key`` (the payload's repo identity, supplied by the
    caller — see :func:`write_parsed_code_graph`).
    """
    parsed_nodes: list[CodeNode] = []
    seen: set[tuple[str, str]] = set()
    for raw in nodes or []:
        label = raw.get("label")
        qualified_name = raw.get("qualified_name")
        if not isinstance(label, str) or label not in NODE_LABELS or not qualified_name:
            continue
        key = (label, str(qualified_name))
        if key in seen:
            continue
        seen.add(key)
        parsed_nodes.append(
            CodeNode(
                label=label,
                name=str(raw.get("name") or str(qualified_name).rsplit(".", 1)[-1]),
                qualified_name=str(qualified_name),
                path=str(raw.get("path") or ""),
                line=int(raw.get("line") or 0),
                language=str(raw.get("language") or ""),
                resolved=bool(raw.get("resolved", True)),
                end_line=(
                    int(raw["end_line"])
                    if isinstance(raw.get("end_line"), int)
                    and raw["end_line"] > 0
                    else None
                ),
                repo_key=repo_key,
                resolution=(
                    str(raw["resolution"])
                    if raw.get("resolution") in ("scip", "heuristic")
                    else "heuristic"
                ),
            )
        )
    parsed_edges: list[CodeEdge] = []
    for raw in edges or []:
        edge_type = raw.get("type")
        if edge_type not in EDGE_TYPES:
            continue
        if not raw.get("source_qn") or not raw.get("target_qn"):
            continue
        if raw.get("source_label") not in NODE_LABELS:
            continue
        if raw.get("target_label") not in NODE_LABELS:
            continue
        parsed_edges.append(
            CodeEdge(
                type=edge_type,
                source_qn=str(raw["source_qn"]),
                source_label=str(raw["source_label"]),
                target_qn=str(raw["target_qn"]),
                target_label=str(raw["target_label"]),
                repo_key=repo_key,
            )
        )
    return CodeGraph(nodes=parsed_nodes, edges=parsed_edges)


def write_parsed_code_graph(
    client: Any,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    tenant_id: str = "default",
    repo_name: str | None = None,
    source_commit: str | None = None,
) -> dict[str, int]:
    """Persist a pre-parsed graph payload (see :func:`graph_from_payload`).

    Stamps the index metadata (see :func:`write_index_meta`) with the
    client-reported ``repo_name`` / ``source_commit``: the parsing
    client runs where the repo lives, so its git HEAD is the honest
    provenance; the server never invents one. Both default to unknown.
    The ``repo_name`` is also the graph's repo key: an uploaded graph
    has no server-side checkout to derive one from, so the payload's
    own repo identity namespaces its nodes (defaulting to the single
    ``"uploaded-graph"`` bucket when the client reports none).
    """
    repo_key = repo_name or "uploaded-graph"
    graph = graph_from_payload(nodes, edges, repo_key=repo_key)
    counts = write_code_graph(client, graph, tenant_id=tenant_id)
    write_index_meta(
        client,
        tenant_id,
        repo_key=repo_key,
        repo_root="",
        source_commit=source_commit,
        kind="upload",
    )
    return counts


_STREAMING_FILE_THRESHOLD = 2000
_STREAMING_SHARD_SIZE = 500


def _write_repo_streaming(
    root_path: Path,
    files: list[Path],
    *,
    repo_key: str,
    tenant_id: str,
    client: Any,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, int]:
    """Parse and write huge repos in bounded-memory file shards."""
    total_files = len(files)
    total_nodes = 0
    total_edges = 0
    for start in range(0, total_files, _STREAMING_SHARD_SIZE):
        shard_files = files[start : start + _STREAMING_SHARD_SIZE]
        done = min(start + len(shard_files), total_files)
        if progress_callback is not None:
            progress_callback(
                "parsing", f"Streaming monorepo ({done}/{total_files} files)…"
            )
        shard_graph = _parse_shard(root_path, shard_files, repo_key)
        counts = write_code_graph(client, shard_graph, tenant_id=tenant_id)
        total_nodes += counts["nodes_written"]
        total_edges += counts["edges_written"]
    return {"nodes_written": total_nodes, "edges_written": total_edges}


def write_repo_code_graph_with_key(
    root: str | Path,
    *,
    repo_key: str,
    repo_root: str | None = None,
    source_commit: str | None = None,
    kind: str = "repo",
    tenant_id: str = "default",
    client: Any = None,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, int]:
    """Parse ``root`` and persist its code graph under an explicit ``repo_key``.

    Used by remote connectors (such as the GitHub App ephemeral tarball
    ingestor) where the canonical identity is ``owner/repo`` rather than
    a persistent local checkout path.
    """
    if client is None:
        from backend.storage.neo4j_client import Neo4jStorageClient

        client = Neo4jStorageClient.from_config(_load_config())
    root_path = Path(os.path.realpath(root))
    files = collect_parseable_files(root_path)
    if len(files) >= _STREAMING_FILE_THRESHOLD:
        counts = _write_repo_streaming(
            root_path,
            files,
            repo_key=repo_key,
            tenant_id=tenant_id,
            client=client,
            progress_callback=progress_callback,
        )
    else:
        graph = parse_repo(
            root_path, repo_key=repo_key, progress_callback=progress_callback
        )
        counts = write_code_graph(
            client, graph, tenant_id=tenant_id, progress_callback=progress_callback
        )
    write_index_meta(
        client,
        tenant_id,
        repo_key=repo_key,
        repo_root=repo_root or repo_key,
        source_commit=source_commit,
        kind=kind,
    )
    return counts


def write_repo_code_graph(
    root: str | Path, tenant_id: str = "default", client: Any = None
) -> dict[str, int]:
    """Parse ``root`` and persist its code graph for ``tenant_id``.

    Also stamps the index metadata with the repo's current git HEAD
    (``None`` when ``root`` is not a git checkout — never fabricated).
    The graph and the stamp share one repo key, derived from the
    checkout (see :func:`derive_repo_key`).
    """
    root_path = Path(os.path.realpath(root))
    return write_repo_code_graph_with_key(
        root_path,
        repo_key=derive_repo_key(root_path),
        repo_root=str(root_path),
        source_commit=git_head_sha(root_path),
        kind="repo",
        tenant_id=tenant_id,
        client=client,
    )


