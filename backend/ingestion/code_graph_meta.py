"""Neo4j CodeIndexMeta stamp persistence and lookup helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

INDEX_META_LABEL = "CodeIndexMeta"


def write_index_meta(
    client: Any,
    tenant_id: str,
    *,
    repo_key: str,
    repo_root: str,
    source_commit: str | None,
    kind: str,
) -> dict[str, Any]:
    """Upsert the tenant's index-provenance stamp for one repo.

    The stamp is a ``CodeIndexMeta`` node in the same graph (keyed by
    the structural ``code_key`` like every code node), chosen over a
    side store because it inherits the writer's tenant scoping and
    parameterized-Cypher discipline and is readable through the same
    client as the graph itself. One stamp per (tenant, repo_key);
    re-ingesting overwrites it. An unknown ``source_commit`` is
    stored as null (which clears any previous SHA) — never a guess.

    The MERGE is issued directly rather than via
    ``upsert_structural_node`` so the metadata write stays visibly
    distinct from code-node writes: the stamp is not a code node and
    carries no ``qualified_name``.
    """
    from backend.ingestion.graph_write import structural_key

    indexed_at = datetime.now(UTC).isoformat()
    properties: dict[str, Any] = {
        "tenant_id": tenant_id,
        "repo_key": repo_key,
        "repo_root": repo_root,
        "indexed_at": indexed_at,
        "kind": kind,
        # Always present in the map: with SET +=, a null value clears
        # a previously stamped SHA instead of leaving it behind when
        # the new provenance is unknown.
        "source_commit": source_commit,
    }
    client.execute_write(
        f"""
        MERGE (m:{INDEX_META_LABEL} {{code_key: $code_key}})
        SET m += $properties
        """,
        {
            "code_key": structural_key(tenant_id, INDEX_META_LABEL, repo_key),
            "properties": properties,
        },
    )
    return {
        "repo_key": repo_key,
        "repo_root": repo_root,
        "source_commit": source_commit,
        "indexed_at": indexed_at,
        "kind": kind,
    }


def read_index_meta(
    client: Any, tenant_id: str, repo_key: str | None = None
) -> dict[str, Any] | None:
    """The tenant's most recent index stamp (or one repo's), or None.

    None means nothing was ever stamped for the tenant (graphs
    ingested before index metadata existed) — consumers disclose
    provenance as unknown rather than inventing it.
    """
    query = """
    MATCH (m:CodeIndexMeta)
    WHERE m.tenant_id = $tenant_id
      AND ($repo_key IS NULL OR m.repo_key = $repo_key)
    RETURN m.repo_key AS repo_key, m.repo_root AS repo_root,
           m.source_commit AS source_commit, m.indexed_at AS indexed_at,
           m.kind AS kind
    ORDER BY m.indexed_at DESC
    LIMIT 1
    """
    rows = client.execute_read(query, {"tenant_id": tenant_id, "repo_key": repo_key})
    return rows[0] if rows else None


def find_index_meta_for_root(client: Any, repo_root: str) -> list[dict[str, Any]]:
    """All tenants' index stamps for one on-disk repo root.

    Used by the GitHub push webhook to resolve which tenant(s) indexed
    a local checkout: the stamp is the only durable tenant ↔ repo-root
    association the code graph keeps.
    """
    query = """
    MATCH (m:CodeIndexMeta)
    WHERE m.repo_root = $repo_root
    RETURN m.tenant_id AS tenant_id, m.repo_key AS repo_key,
           m.repo_root AS repo_root, m.source_commit AS source_commit,
           m.indexed_at AS indexed_at, m.kind AS kind
    ORDER BY m.indexed_at DESC
    """
    return client.execute_read(query, {"repo_root": repo_root})


