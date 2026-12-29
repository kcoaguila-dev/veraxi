"""Tests verifying QdrantStorageClient.search_hybrid strict tenant isolation."""

from __future__ import annotations

from types import SimpleNamespace

from backend.storage.qdrant_client import QdrantStorageClient


class _CapturingRawQdrant:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def query_points(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(points=[])


def _make_client() -> tuple[QdrantStorageClient, _CapturingRawQdrant]:
    raw = _CapturingRawQdrant()
    client = QdrantStorageClient.__new__(QdrantStorageClient)
    client.client = raw
    return client, raw


def test_search_hybrid_excludes_public_tenant_by_default() -> None:
    client, raw = _make_client()
    client.search_hybrid(
        "veraxi_docs",
        [0.1, 0.2],
        {"indices": [1], "values": [1.0]},
        limit=5,
        tenant_id="tenant-a",
    )

    assert len(raw.calls) == 1
    qfilter = raw.calls[0]["prefetch"][0].filter
    assert qfilter.should is None
    assert len(qfilter.must) == 1
    assert qfilter.must[0].key == "tenant_id"
    assert qfilter.must[0].match.value == "tenant-a"


def test_search_hybrid_opt_in_public_intel_includes_public_filter() -> None:
    client, raw = _make_client()
    client.search_hybrid(
        "veraxi_docs",
        [0.1, 0.2],
        {"indices": [1], "values": [1.0]},
        limit=5,
        tenant_id="tenant-a",
        include_public_intel=True,
    )

    assert len(raw.calls) == 1
    qfilter = raw.calls[0]["prefetch"][0].filter
    assert qfilter.should is not None
    assert len(qfilter.should) == 2
