"""Native-engine tool egress policy (ADR-0013).

Classifies tools by capability tags (``reads_private``, ``reads_untrusted``,
``egress``). In hosted multi-tenant mode, if a turn has already invoked both a
``reads_private`` tool and a ``reads_untrusted`` tool, any subsequent ``egress``
tool call requires explicit user approval to prevent prompt-injection data
exfiltration.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

ToolCapability = Literal["reads_private", "reads_untrusted", "egress"]

TOOL_CAPABILITIES: dict[str, frozenset[ToolCapability]] = {
    # Private tenant data readers
    "mcp_query_graph": frozenset({"reads_private"}),
    "mcp_search_vectors": frozenset({"reads_private"}),
    "mcp_hybrid_retrieve": frozenset({"reads_private"}),
    "mcp_document_overview": frozenset({"reads_private"}),
    "mcp_code_overview": frozenset({"reads_private"}),
    "mcp_code_symbol": frozenset({"reads_private"}),
    "mcp_code_impact": frozenset({"reads_private"}),
    "mcp_code_read_file": frozenset({"reads_private"}),
    "mcp_code_list_files": frozenset({"reads_private"}),
    "mcp_corpus_briefing": frozenset({"reads_private"}),
    "mcp_vuln_report": frozenset({"reads_private"}),
    # Untrusted external content readers
    "web_search": frozenset({"reads_untrusted"}),
    "web_browser": frozenset({"reads_untrusted"}),
    "fetch_url": frozenset({"reads_untrusted"}),
    # External egress / mutation tools
    "run_code": frozenset({"egress"}),
    "sandbox_exec": frozenset({"egress"}),
    "github_create_comment": frozenset({"egress"}),
}


def capabilities_for_tool(tool_name: str) -> frozenset[ToolCapability]:
    """Return capability tags for a tool (external MCP tools default to untrusted+egress)."""
    if tool_name in TOOL_CAPABILITIES:
        return TOOL_CAPABILITIES[tool_name]
    if tool_name.startswith(("ext_", "mcp_ext_")):
        return frozenset({"reads_untrusted", "egress"})
    return frozenset()


@dataclass
class TurnEgressTracker:
    """Tracks tool capabilities observed within a single agent turn."""

    hosted_mode: bool = True
    seen_private_read: bool = False
    seen_untrusted_read: bool = False
    invoked_tools: list[str] = field(default_factory=list)

    def requires_approval(self, tool_name: str) -> bool:
        """Return True if invoking ``tool_name`` now requires explicit user approval."""
        if not self.hosted_mode:
            return False
        caps = capabilities_for_tool(tool_name)
        return (
            "egress" in caps
            and self.seen_private_read
            and self.seen_untrusted_read
        )

    def record(self, tool_name: str) -> None:
        """Record a completed tool invocation for this turn."""
        caps = capabilities_for_tool(tool_name)
        if "reads_private" in caps:
            self.seen_private_read = True
        if "reads_untrusted" in caps:
            self.seen_untrusted_read = True
        self.invoked_tools.append(tool_name)
