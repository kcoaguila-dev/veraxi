"""Tests for ADR-0013 native-engine tool egress policy."""

from __future__ import annotations

from backend.security.tool_egress_policy import TurnEgressTracker, capabilities_for_tool


def test_egress_requires_approval_only_after_private_and_untrusted_reads() -> None:
    tracker = TurnEgressTracker(hosted_mode=True)

    # Egress alone or after only private read does not trigger the triad gate
    assert tracker.requires_approval("sandbox_exec") is False
    tracker.record("mcp_query_graph")
    assert tracker.requires_approval("sandbox_exec") is False

    # Once an untrusted read also occurs in the same turn, egress requires approval
    tracker.record("web_search")
    assert tracker.requires_approval("sandbox_exec") is True
    assert tracker.requires_approval("ext_slack_post") is True
    # Pure private read still does not require egress approval
    assert tracker.requires_approval("mcp_search_vectors") is False


def test_self_hosted_mode_does_not_block_egress_by_default() -> None:
    tracker = TurnEgressTracker(hosted_mode=False)
    tracker.record("mcp_code_read_file")
    tracker.record("web_search")
    assert tracker.requires_approval("sandbox_exec") is False


def test_external_mcp_tools_classified_as_untrusted_and_egress() -> None:
    assert capabilities_for_tool("ext_jira_create") == frozenset(
        {"reads_untrusted", "egress"}
    )


def test_execute_tools_internal_blocks_egress_after_private_and_untrusted_in_hosted_mode(
    monkeypatch,
) -> None:
    import asyncio
    from types import SimpleNamespace

    from backend.mcp_server import tool_dispatch

    dispatched: list[str] = []

    async def _fake_dispatch(tc, tenant_id, tool_settings):
        dispatched.append(tc["name"])
        return [], [], []

    monkeypatch.setattr(tool_dispatch, "_dispatch_single_tool", _fake_dispatch)
    monkeypatch.setattr(
        "backend.config.get_config",
        lambda: SimpleNamespace(auth_enabled=True, default_max_hops=2),
    )

    tool_calls = [
        {"name": "mcp_query_graph", "args": {}},
        {"name": "web_search", "args": {}},
        {"name": "sandbox_exec", "args": {}},
    ]
    _, merged = asyncio.run(
        tool_dispatch.execute_tools_internal(tool_calls, "tenant-a", {})
    )

    assert dispatched == ["mcp_query_graph", "web_search"]
    assert any(
        getattr(item, "payload", {}).get("approval_required") is True
        and getattr(item, "payload", {}).get("tool_name") == "sandbox_exec"
        for item in merged
    )
