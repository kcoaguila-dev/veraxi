"""Incremental diff planning and Neo4j graph update helpers."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from backend.ingestion.code_graph import (
    EDGE_TYPES,
    CodeEdge,
    CodeGraph,
    CodeNode,
    _load_config,
    derive_repo_key,
    git_changed_paths,
    git_head_sha,
    parse_files,
    read_index_meta,
    write_index_meta,
)
from backend.ingestion.code_graph_writer import (
    _write_edge,
    _write_node,
    _write_placeholder_node,
    write_repo_code_graph,
)

logger = logging.getLogger(__name__)


def load_stored_code_graph(
    client: Any, tenant_id: str, repo_key: str | None = None
) -> CodeGraph:
    """Read the tenant's stored code graph back into parse-space form.

    Placeholder nodes (``resolved = false``) are excluded: in
    parse-space they are not nodes at all, only edge targets, and the
    writer recreates them deterministically from the edge set. Edge
    target labels come from the stored target node (parsed or
    placeholder), which is exactly the label a full parse's build()
    correction would have produced. With ``repo_key`` given, only
    that repo's nodes and edges are loaded (nodes ingested before
    repo namespacing, whose ``repo_key`` is absent, match only the
    empty key — they belong to no repo until re-indexed).
    """
    node_rows = client.execute_read(
        """
        MATCH (n)
        WHERE n.tenant_id = $tenant_id
          AND (n:CodeFile OR n:CodeModule OR n:Class OR n:Function)
          AND coalesce(n.resolved, true) = true
          AND ($repo_key IS NULL OR coalesce(n.repo_key, '') = $repo_key)
        RETURN labels(n)[0] AS label, n.name AS name,
               n.qualified_name AS qualified_name, n.path AS path,
               n.line AS line, n.end_line AS end_line,
               n.language AS language, coalesce(n.repo_key, '') AS repo_key
        """,
        {"tenant_id": tenant_id, "repo_key": repo_key},
    )
    nodes = [
        CodeNode(
            label=str(row["label"]),
            name=str(row.get("name") or ""),
            qualified_name=str(row["qualified_name"]),
            path=str(row.get("path") or ""),
            line=int(row.get("line") or 0),
            language=str(row.get("language") or ""),
            resolved=True,
            end_line=(
                int(row["end_line"])
                if isinstance(row.get("end_line"), int) and row["end_line"] > 0
                else None
            ),
            repo_key=str(row.get("repo_key") or ""),
        )
        for row in node_rows
    ]
    parsed_keys = {(node.repo_key, node.qualified_name) for node in nodes}
    edge_rows = client.execute_read(
        """
        MATCH (a)-[r]->(b)
        WHERE a.tenant_id = $tenant_id
          AND b.tenant_id = $tenant_id
          AND type(r) IN $edge_types
          AND ($repo_key IS NULL OR (coalesce(a.repo_key, '') = $repo_key
               AND coalesce(b.repo_key, '') = $repo_key))
        RETURN type(r) AS type, a.qualified_name AS source_qn,
               labels(a)[0] AS source_label, b.qualified_name AS target_qn,
               labels(b)[0] AS target_label, coalesce(a.repo_key, '') AS repo_key
        """,
        {"tenant_id": tenant_id, "edge_types": list(EDGE_TYPES), "repo_key": repo_key},
    )
    edges = [
        CodeEdge(
            type=str(row["type"]),
            source_qn=str(row["source_qn"]),
            source_label=str(row["source_label"]),
            target_qn=str(row["target_qn"]),
            target_label=str(row["target_label"]),
            repo_key=str(row.get("repo_key") or ""),
        )
        for row in edge_rows
        if (str(row.get("repo_key") or ""), str(row.get("source_qn") or ""))
        in parsed_keys
    ]
    return CodeGraph(nodes=nodes, edges=edges)


def plan_incremental_update(
    stored: CodeGraph, changed_paths: set[str]
) -> set[str]:
    """File paths that must be re-parsed for an incremental update.

    The changed files themselves, plus every file that owns an edge
    INTO a changed file's nodes: deleting a changed file's nodes
    deletes those incoming edges with them, and only re-parsing the
    owner recomputes them against the new definitions (a renamed
    callee must not leave its callers' CALLS edges dangling or
    pointing at the old name). One hop suffices because an edge's
    existence and target are determined solely by its source file's
    own content plus the target's node label — both stable for files
    outside this set.
    """
    reparse = set(changed_paths)
    changed_qns = {
        node.qualified_name for node in stored.nodes if node.path in changed_paths
    }
    if not changed_qns:
        return reparse
    path_by_qn = {node.qualified_name: node.path for node in stored.nodes}
    for edge in stored.edges:
        if edge.target_qn in changed_qns:
            source_path = path_by_qn.get(edge.source_qn)
            if source_path:
                reparse.add(source_path)
    return reparse


def update_code_graph_incremental(
    stored: CodeGraph,
    root: str | Path,
    changed_paths: set[str],
    *,
    repo_key: str | None = None,
) -> tuple[CodeGraph, set[str]]:
    """Apply an incremental update to ``stored`` purely, in memory.

    Returns ``(updated_graph, reparse_paths)``. Nodes owned by
    re-parsed files are dropped together with every edge they source;
    the files are re-parsed from disk with target-label correction
    seeded from the surviving nodes, so the result equals a full
    :func:`parse_repo` of the current tree (asserted by the
    equivalence test in ``backend/tests/test_code_freshness.py``).
    """
    reparse_paths = plan_incremental_update(stored, changed_paths)
    survivors = [node for node in stored.nodes if node.path not in reparse_paths]
    survivor_qns = {node.qualified_name for node in survivors}
    kept_edges = [edge for edge in stored.edges if edge.source_qn in survivor_qns]
    known_labels = {node.qualified_name: node.label for node in survivors}
    effective_key = repo_key if repo_key is not None else derive_repo_key(root)
    fresh = parse_files(
        root,
        sorted(reparse_paths),
        known_target_labels=known_labels,
        repo_key=effective_key,
    )
    merged: dict[tuple[str, str, str], CodeEdge] = {}
    for edge in kept_edges + fresh.edges:
        merged[(edge.type, edge.source_qn, edge.target_qn)] = edge
    return (
        CodeGraph(nodes=survivors + fresh.nodes, edges=list(merged.values())),
        reparse_paths,
    )


def _delete_nodes_for_paths(
    client: Any, tenant_id: str, paths: list[str], repo_key: str = ""
) -> None:
    """DETACH DELETE every code node owned by one of ``paths``.

    Scoped to ``repo_key`` as well as tenant and path: another repo
    in the same tenant may own nodes at the very same relative
    paths, and an update of one repo must never delete the other's.
    """
    if not paths:
        return
    client.execute_write(
        """
        MATCH (n)
        WHERE n.tenant_id = $tenant_id
          AND n.path IN $paths
          AND coalesce(n.repo_key, '') = $repo_key
          AND (n:CodeFile OR n:CodeModule OR n:Class OR n:Function)
        DETACH DELETE n
        """,
        {"tenant_id": tenant_id, "paths": paths, "repo_key": repo_key},
    )


def _delete_orphan_placeholders(
    client: Any, tenant_id: str, repo_key: str = ""
) -> None:
    """Delete one repo's placeholder nodes no remaining edge references.

    A full write only ever creates a placeholder because some edge
    targets it; after an incremental delete/rewrite, a placeholder
    whose last referencing edge disappeared must go too, or the
    stored graph would keep nodes a full re-parse never produces.
    Scoped to ``repo_key`` so one repo's cleanup never touches
    another repo's placeholders.
    """
    client.execute_write(
        """
        MATCH (n)
        WHERE n.tenant_id = $tenant_id
          AND (n:CodeFile OR n:CodeModule OR n:Class OR n:Function)
          AND coalesce(n.resolved, true) = false
          AND coalesce(n.repo_key, '') = $repo_key
          AND NOT (n)--()
        DELETE n
        """,
        {"tenant_id": tenant_id, "repo_key": repo_key},
    )


def apply_incremental_files(
    root: str | Path,
    *,
    tenant_id: str,
    repo_key: str,
    changed_paths: set[str],
    head_sha: str | None,
    repo_root: str | None = None,
    kind: str = "repo",
    client: Any = None,
) -> dict[str, Any]:
    """Incrementally update Neo4j for an explicit set of ``changed_paths``.

    Shared by local ``git diff`` updates and remote GitHub Compare API
    updates so Neo4j node deletion, re-parsing, placeholder cleanup, and
    index stamping stay in one place.
    """
    if client is None:
        from backend.storage.neo4j_client import Neo4jStorageClient

        client = Neo4jStorageClient.from_config(_load_config())
    root_path = Path(os.path.realpath(root))
    if not changed_paths:
        return {
            "nodes_written": 0,
            "edges_written": 0,
            "changed_files": 0,
            "reparsed_files": 0,
            "mode": "incremental",
            "source_commit": head_sha,
            "repo_key": repo_key,
        }
    stored = load_stored_code_graph(client, tenant_id, repo_key=repo_key)
    updated, reparse_paths = update_code_graph_incremental(
        stored, root_path, changed_paths, repo_key=repo_key
    )
    _delete_nodes_for_paths(
        client, tenant_id, sorted(reparse_paths), repo_key=repo_key
    )
    path_by_qn = {node.qualified_name: node.path for node in updated.nodes}
    sub_nodes = [node for node in updated.nodes if node.path in reparse_paths]
    sub_edges = [
        edge for edge in updated.edges if path_by_qn.get(edge.source_qn) in reparse_paths
    ]
    known_keys = {node.key for node in updated.nodes}
    for node in sub_nodes:
        _write_node(client, node, tenant_id)
    for edge in sub_edges:
        _write_placeholder_node(client, edge, tenant_id, known_keys)
    for edge in sub_edges:
        _write_edge(client, edge, tenant_id)
    _delete_orphan_placeholders(client, tenant_id, repo_key=repo_key)
    stamp = write_index_meta(
        client,
        tenant_id,
        repo_key=repo_key,
        repo_root=repo_root or str(root_path),
        source_commit=head_sha,
        kind=kind,
    )
    return {
        "nodes_written": len(sub_nodes),
        "edges_written": len(sub_edges),
        "changed_files": len(changed_paths),
        "reparsed_files": len(reparse_paths),
        "mode": "incremental",
        "source_commit": head_sha,
        "indexed_at": stamp["indexed_at"],
        "repo_key": repo_key,
    }


def delete_repo_code_graph(client: Any, tenant_id: str, repo_key: str) -> None:
    """Purge all code-graph nodes and index metadata for ``(tenant_id, repo_key)``."""
    client.execute_write(
        """
        MATCH (n)
        WHERE n.tenant_id = $tenant_id
          AND coalesce(n.repo_key, '') = $repo_key
          AND (n:CodeFile OR n:CodeModule OR n:Class OR n:Function OR n:CodeIndexMeta)
        DETACH DELETE n
        """,
        {"tenant_id": tenant_id, "repo_key": repo_key},
    )


def update_repo_code_graph(
    root: str | Path, tenant_id: str = "default", client: Any = None
) -> dict[str, Any]:
    """Incrementally refresh the stored code graph for ``root``.

    Diffs the stored index stamp's commit against the checkout's
    current state (see :func:`git_changed_paths`), re-parses only the
    changed files and their incoming-edge owners, syncs Neo4j to the
    result, and re-stamps the index at the new HEAD. Falls back to a
    full re-parse — with a log line saying so — whenever the
    incremental inputs are unavailable: no stamp, a non-git repo, an
    unknown stamped SHA, or an undeterminable change set.

    Everything — the stamp lookup, the stored-graph load, the
    deletes and the re-stamp — is scoped to this repo's key, so
    updating one repo never reads, deletes or re-stamps another
    repo sharing the tenant.
    """
    if client is None:
        from backend.storage.neo4j_client import Neo4jStorageClient

        client = Neo4jStorageClient.from_config(_load_config())
    root_path = Path(os.path.realpath(root))
    repo_key = derive_repo_key(root_path)
    meta = read_index_meta(client, tenant_id, repo_key=repo_key)
    indexed_sha = (meta or {}).get("source_commit")
    head_sha = git_head_sha(root_path)
    changed = git_changed_paths(root_path, indexed_sha) if indexed_sha else None
    if changed is None or head_sha is None:
        logger.info(
            "Incremental update unavailable for %s (indexed_sha=%s, head=%s); "
            "falling back to a full re-parse",
            root_path,
            indexed_sha,
            head_sha,
        )
        counts = write_repo_code_graph(root_path, tenant_id=tenant_id, client=client)
        return {**counts, "mode": "full", "changed_files": None, "repo_key": repo_key}
    return apply_incremental_files(
        root_path,
        tenant_id=tenant_id,
        repo_key=repo_key,
        changed_paths=changed,
        head_sha=head_sha,
        repo_root=str(root_path),
        kind="repo",
        client=client,
    )


