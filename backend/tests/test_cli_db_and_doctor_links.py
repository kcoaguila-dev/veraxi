"""Tests for `vx db` and `vx doctor links` CLI registration."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass

from veraxi.cli import main as cli_main


def test_vx_db_status_delegates_to_backend_cli_db(monkeypatch) -> None:
    """`vx db status --dsn ...` forwards arguments to `backend.cli.db.main`."""
    captured: list[list[str]] = []

    import backend.cli.db as db_cli

    def _fake_db_main(argv: list[str] | None = None) -> int:
        captured.append(list(argv or []))
        return 0

    monkeypatch.setattr(db_cli, "main", _fake_db_main)
    monkeypatch.setattr(
        sys, "argv", ["veraxi", "db", "--dsn", "postgresql://test", "status"]
    )

    cli_main.main()
    assert captured == [["--dsn", "postgresql://test", "status"]]


def test_vx_db_migrate_baseline_delegates_to_backend_cli_db(monkeypatch) -> None:
    """`vx db migrate --baseline 012` forwards baseline option."""
    captured: list[list[str]] = []

    import backend.cli.db as db_cli

    def _fake_db_main(argv: list[str] | None = None) -> int:
        captured.append(list(argv or []))
        return 0

    monkeypatch.setattr(db_cli, "main", _fake_db_main)
    monkeypatch.setattr(
        sys, "argv", ["veraxi", "db", "migrate", "--baseline", "012"]
    )

    cli_main.main()
    assert captured == [["migrate", "--baseline", "012"]]


def test_vx_doctor_links_json_and_repair(monkeypatch, capsys) -> None:
    """`vx doctor links --tenant t1 --repair --json` runs reconciler and repair."""

    @dataclass
    class _FakeReport:
        tenant_id: str = "t1"
        neo4j_nodes_checked: int = 3
        qdrant_points_checked: int = 5
        dangling_neo4j_refs: list = None  # type: ignore[assignment]
        dangling_qdrant_refs: list = None  # type: ignore[assignment]

        def __post_init__(self) -> None:
            self.dangling_neo4j_refs = []
            self.dangling_qdrant_refs = []

    @dataclass
    class _FakeRepair:
        neo4j_nodes_updated: int = 1
        qdrant_points_updated: int = 2

    class _FakeNeo4j:
        def close(self) -> None:
            pass

    class _FakeQdrant:
        pass

    from types import SimpleNamespace

    import backend.config as cfg_mod
    import backend.services.link_reconciler as lr_mod
    import backend.storage.neo4j_client as neo_mod
    import backend.storage.qdrant_client as qd_mod

    monkeypatch.setattr(
        cfg_mod, "get_config", lambda: SimpleNamespace(qdrant_collection_name="docs")
    )
    monkeypatch.setattr(
        neo_mod.Neo4jStorageClient, "from_config", classmethod(lambda cls, _c: _FakeNeo4j())
    )
    monkeypatch.setattr(
        qd_mod.QdrantStorageClient, "from_config", classmethod(lambda cls, _c: _FakeQdrant())
    )
    monkeypatch.setattr(
        lr_mod, "reconcile_tenant_links", lambda *_a, **_kw: _FakeReport()
    )
    monkeypatch.setattr(
        lr_mod, "repair_tenant_links", lambda *_a, **_kw: _FakeRepair()
    )
    monkeypatch.setattr(
        sys, "argv", ["veraxi", "doctor", "links", "--tenant", "t1", "--repair", "--json"]
    )

    cli_main.main()
    out = json.loads(capsys.readouterr().out)
    assert out["report"]["tenant_id"] == "t1"
    assert out["repair"]["neo4j_nodes_updated"] == 1
    assert out["repair"]["qdrant_points_updated"] == 2
