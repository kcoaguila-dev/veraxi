"""Structured search outcome contract distinguishing empty results from failures.

Prevents callers (CRAG evaluator, web_search tool, SSE stream) from confusing
a missing API key, upstream timeout, HTTP 5xx, or bot challenge with
"no evidence exists" (``status="empty"``).
"""

from __future__ import annotations

import urllib.error
from dataclasses import dataclass, field
from typing import Any, Literal

SearchStatus = Literal["ok", "empty", "degraded", "failed", "missing_key"]


@dataclass(frozen=True)
class SearchOutcome:
    """Structured result returned by web search providers."""

    results: list[dict[str, Any]] = field(default_factory=list)
    status: SearchStatus = "ok"
    provider: str = ""
    error_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "provider": self.provider,
            "error_code": self.error_code,
            "result_count": len(self.results),
            "results": self.results,
        }


def classify_search_exception(
    exc: BaseException, *, provider: str
) -> SearchOutcome:
    """Map a provider transport/HTTP error to a structured failed/degraded outcome."""
    if isinstance(exc, TimeoutError):
        return SearchOutcome(
            results=[], status="failed", provider=provider, error_code="timeout"
        )
    if isinstance(exc, urllib.error.HTTPError):
        code = int(getattr(exc, "code", 0) or 0)
        if code in (401, 403):
            return SearchOutcome(
                results=[],
                status="failed",
                provider=provider,
                error_code=f"http_{code}",
            )
        if code == 429:
            return SearchOutcome(
                results=[],
                status="degraded",
                provider=provider,
                error_code="rate_limited",
            )
        if code >= 500:
            return SearchOutcome(
                results=[],
                status="failed",
                provider=provider,
                error_code=f"http_{code}",
            )
        return SearchOutcome(
            results=[],
            status="failed",
            provider=provider,
            error_code=f"http_{code}" if code else "http_error",
        )
    if isinstance(exc, (urllib.error.URLError, ConnectionError, OSError)):
        return SearchOutcome(
            results=[],
            status="failed",
            provider=provider,
            error_code="network_error",
        )
    return SearchOutcome(
        results=[],
        status="failed",
        provider=provider,
        error_code=type(exc).__name__.lower(),
    )


def outcome_from_results(
    results: list[dict[str, Any]], *, provider: str
) -> SearchOutcome:
    """Build an ``ok`` or ``empty`` SearchOutcome from a successful provider call."""
    return SearchOutcome(
        results=results,
        status="ok" if results else "empty",
        provider=provider,
        error_code=None,
    )


def missing_key_outcome(*, provider: str) -> SearchOutcome:
    """Build a ``missing_key`` SearchOutcome when no scoped API key is configured."""
    return SearchOutcome(
        results=[],
        status="missing_key",
        provider=provider,
        error_code="missing_api_key",
    )
