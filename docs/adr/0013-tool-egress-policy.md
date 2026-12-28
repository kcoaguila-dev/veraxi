# ADR-0013: Native Engine Tool Egress Policy

- **Status:** Proposed
- **Date:** 2026-12-28

## Context

ADR-0005 introduced a supervised execution posture for external ACP runtimes. Veraxi's native agent loop also has access to tools that read private tenant data (Knowledge Graph, Qdrant, local/GitHub code), tools that read untrusted external content (web search, page scrapers, external MCP servers), and tools that can transmit data externally (webhooks, external MCP write tools, sandbox network egress). Combining all three in a single autonomous turn creates a prompt-injection exfiltration path.

## Decision

1. **Tool capability taxonomy:** Classify every registered tool with one or more static capability tags:
   - `reads_private` — reads tenant-scoped knowledge, code, secrets, or memories.
   - `reads_untrusted` — fetches or parses external web/third-party content.
   - `egress` — sends data to an external network destination or mutates external state.
2. **Hosted multi-tenant enforcement:** In hosted mode, if a turn has already invoked both a `reads_private` tool and a `reads_untrusted` tool, any subsequent `egress` tool call requires explicit user approval (reusing the existing `/api/chat/confirm-tool` confirmation gate).
3. **Self-hosted / local runner:** Configurable via policy, defaulting to warn/log with optional strict mode.

## Consequences

- Extends ADR-0005's defense-in-depth posture to the native Veraxi engine without breaking normal read-only RAG or web research turns.
- Adds zero latency to turns that do not combine private reads, untrusted reads, and external egress.
