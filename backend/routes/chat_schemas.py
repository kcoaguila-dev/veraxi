"""Pydantic request/response schemas and validation helpers for chat routes."""

from __future__ import annotations

from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    """Request payload for chat and code-mode completions."""

    question: str
    calculate_grounding: bool = False
    thread_id: str | None = None
    stream: bool = False
    is_temporary: bool = False
    api_key: str | None = None
    base_url: str | None = None
    model: str | None = None
    provider: str | None = None
    tool_settings: dict | None = None
    custom_system_prompt: str | None = None
    mode: str = "fast"
    # Code Mode (Phase 1) — all optional / defaulted so existing chat
    # clients keep working unchanged.
    workspace_mode: Literal["chat", "code"] = "chat"
    repo_key: str | None = None
    branch: str | None = None
    thinking_level: (
        Literal["off", "minimal", "low", "medium", "high", "xhigh", "max", "on"]
        | None
    ) = None
    execution_mode: Literal["plan", "act"] = "act"
    autonomy_mode: (
        Literal[
            "ask_all",
            "auto_read_test",
            "auto_workspace_writes",
            "autonomous",
        ]
        | None
    ) = None
    source_scope: dict | None = None
    agent_runtime: Literal["veraxi", "antigravity_acp"] = "veraxi"
    attach_veraxi_mcp: bool = True


class ChatResponse(BaseModel):
    """Non-streaming response payload returned by chat endpoints."""

    answer: str
    context: str | None = None
    grounding_score: float | None = None
    metrics: dict[str, float | str | None] | None = None
    thread_id: str | None = None


class FeedbackRequest(BaseModel):
    """Thumbs-up/down feedback payload for a chat message."""

    value: int


class EditRequest(BaseModel):
    """Request payload for editing an existing user message in a thread."""

    content: str
    thread_id: str


class TitleRequest(BaseModel):
    """Request payload for renaming a chat thread."""

    title: str


class CompactPreviewRequest(BaseModel):
    """Request payload to preview thread compaction before applying."""

    model: str | None = None
    api_key: str | None = None
    base_url: str | None = None
    keep_recent_turns: int = 4
    focus: str | None = None


class CompactApplyRequest(BaseModel):
    """Request payload to apply a generated compaction summary to a thread."""

    summary: str
    keep_recent_turns: int = 4


class ClearToolResultsRequest(BaseModel):
    """Request payload to prune older tool-result payloads from a thread."""

    keep_recent_turns: int = 4


class ImportedMessage(BaseModel):
    """Single message record inside an imported chat thread."""

    id: str
    role: Literal["user", "assistant"]
    content: str
    feedback: int = 0
    model_name: str | None = None
    metrics: dict | None = None
    activity: list[dict] = Field(default_factory=list)
    reasoning: str | None = None
    reasoning_duration_seconds: float | None = None


class ImportedThread(BaseModel):
    """Thread metadata and message list for bulk thread import."""

    thread_id: str
    title: str
    is_pinned: bool = False
    is_archived: bool = False
    project_id: str | None = None
    timestamp: float | None = None
    messages: list[ImportedMessage] = Field(default_factory=list)


class ImportThreadsRequest(BaseModel):
    """Request payload for importing one or more chat threads."""

    threads: list[ImportedThread]


class ConfirmToolRequest(BaseModel):
    """User approval or rejection payload for a gated tool invocation."""

    tool_name: str
    args: dict = {}
    approve: bool = False


def _validate_acp_chat_request(chat_request: ChatRequest) -> None:
    """Enforce Section 6 & architecture guardrails for external ACP runtimes."""
    if chat_request.mode == "deep":
        raise HTTPException(
            status_code=400,
            detail="Deep multi-agent debate mode is not supported with Antigravity ACP. Switch to Fast mode or use a BYOK API key.",
        )
    if chat_request.calculate_grounding:
        raise HTTPException(
            status_code=400,
            detail="Grounding evaluation is not supported with Antigravity ACP. Disable grounding or use a BYOK API key.",
        )
    if chat_request.custom_system_prompt:
        raise HTTPException(
            status_code=400,
            detail="Custom system prompts cannot be injected into Antigravity ACP (Antigravity owns its system prompt).",
        )
    if not chat_request.stream:
        raise HTTPException(
            status_code=400,
            detail="Antigravity ACP requires streaming (stream=true).",
        )


def _friendly_provider_error(error: Exception) -> str:
    """Return actionable provider errors without exposing raw SDK payloads."""
    message = str(error).lower()
    exc_name = type(error).__name__.lower()

    if (
        "ratelimiterror" in exc_name
        or "ratelimit" in message
        or "rate limit" in message
        or "resource_exhausted" in message
        or "resourceexhausted" in message
        or "too many requests" in message
        or "429" in message
        or "quota" in message
        or "requests per minute" in message
    ):
        if (
            "request too large" in message
            or "tokens per minute" in message
            or "tpm" in message
        ):
            return (
                "This request exceeded the provider's tokens-per-minute (TPM) limit. "
                "Please switch to a higher-limit model or start a shorter thread."
            )
        return (
            "Rate limit or quota reached (429 / RPM). "
            "Please wait a moment, check your quota, or switch models."
        )

    if (
        "notfounderror" in exc_name
        or "model_not_found" in message
        or "does not have access to model" in message
        or "is not found" in message
        or ("404" in message and "model" in message)
    ):
        return (
            "The selected model is unavailable or not enabled for this API key. "
            "Please choose another model."
        )

    if (
        "authenticationerror" in exc_name
        or "authentication" in message
        or "401" in message
        or "invalid_api_key" in message
        or "invalid api key" in message
    ):
        return (
            "Authentication failed for the selected provider. "
            "Please check your API key or choose another model."
        )

    if (
        "permissiondeniederror" in exc_name
        or "permission_denied" in message
        or "permission denied" in message
        or "403" in message
        or "billing" in message
    ):
        return (
            "Access denied or billing inactive for this provider (403). "
            "Please check your API key permissions and billing."
        )

    if (
        "contextwindowexceedederror" in exc_name
        or "context_length_exceeded" in message
        or "maximum context length" in message
        or "exceeds the maximum" in message
    ):
        return (
            "This conversation exceeds the model's context window. "
            "Please compact the thread or start a new chat."
        )

    if (
        "serviceunavailableerror" in exc_name
        or "overloaded" in message
        or "503" in message
        or "service unavailable" in message
    ):
        return (
            "The AI provider is temporarily overloaded (503). "
            "Please try again in a moment or switch models."
        )

    if "timeout" in exc_name or "timeout" in message or "timed out" in message:
        return "The provider took too long to respond. Please try again later."

    if (
        "tool_use_failed" in message
        or "failed_generation" in message
        or "tool choice is none" in message
        or "model called a tool" in message
    ):
        return (
            "The selected model encountered a tool-calling error. "
            "Please try again or switch models."
        )
    # Raw exception details are captured server-side via Sentry/logging;
    # clients only ever receive this generic message.
    return "Internal server error. Please try again later."


