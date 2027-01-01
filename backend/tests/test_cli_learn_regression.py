"""Regression tests for vx learn and CLI None-safety bugs caught by strict mypy."""

from __future__ import annotations

from unittest.mock import patch

from veraxi.cli import learn as cli_learn


def test_run_learn_calls_run_remember_with_insight_keyword() -> None:
    """vx learn must pass `insight=` (not `name=`) to `run_remember`."""
    captured: dict[str, object] = {}

    def _fake_remember(
        insight: str,
        tag: str | None = None,
        memory_type: str = "rule",
        supersedes: str | None = None,
        project: str | None = None,
        is_global: bool = False,
        tenant_id: str = "default",
        endpoint: str = "https://api.veraxi.me",
        key: str | None = None,
        as_json: bool = False,
    ) -> None:
        captured["insight"] = insight
        captured["tag"] = tag
        captured["project"] = project
        captured["tenant_id"] = tenant_id
        captured["as_json"] = as_json

    fake_lesson = {
        "commit": "abc123456789",
        "short_hash": "abc12345",
        "subject": "fix: parameterized cypher",
        "body": "",
        "rule": "Always use parameterized Cypher queries",
        "tag": "security",
        "files_count": 1,
    }
    with (
        patch.object(cli_learn, "extract_commit_lesson", return_value=fake_lesson),
        patch.object(cli_learn, "run_remember", side_effect=_fake_remember),
    ):
        cli_learn.run_learn(
            yes=True,
            sync=False,
            tenant_id="t1",
            as_json=True,
        )

    assert captured["insight"] == "Always use parameterized Cypher queries"
    assert captured["tenant_id"] == "t1"
