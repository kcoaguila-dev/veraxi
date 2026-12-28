# ADR-0012: Document Re-Ingestion and Deletion Semantics

- **Status:** Proposed
- **Date:** 2026-12-28

## Context

Code repositories in Veraxi already support incremental updates and stale-symbol pruning (`merkle.py`, `code_graph_incremental.py`). Unstructured documents (PDFs, Markdown, Office files) currently rely on `file_hash` deduplication during ingestion: unchanged files are skipped, while modified files with a new hash can leave behind stale Qdrant chunks and Neo4j nodes from earlier versions of the same logical document.

## Decision

1. **Logical document identity:** Key document versions by `(tenant_id, source_key)` where `source_key` is the normalized upload path or external URI.
2. **Replace-on-change semantics:** When ingesting a document whose `source_key` already exists for `tenant_id` with a different `file_hash`:
   - Write the new chunks and graph nodes tagged with the new `document_id` and `file_hash`.
   - After the new write succeeds, prune prior `document_id` chunks from Qdrant (`delete_by_document`) and prune Neo4j nodes whose `qdrant_point_ids` become empty.
3. **Drift safety net:** Run `backend.services.link_reconciler.reconcile_tenant_links` (report-only) and guarded `repair_tenant_links` (with dry-run, per-run cap, and freshness check) to catch any historical or crash-induced orphans.

## Consequences

- Re-ingesting an updated document becomes atomic from a reader's perspective (new version written before old version pruned).
- No stale chunks or orphaned Neo4j nodes accumulate across document revisions.
