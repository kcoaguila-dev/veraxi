"""Tests for actionable provider error messages and Gemini 4 thinking support."""

from __future__ import annotations

import litellm

from backend.routes.chat import _friendly_provider_error
from backend.thinking_policy import resolve_thinking_capability


def test_friendly_provider_error_maps_429_rpm_and_resource_exhausted():
    msg_429 = _friendly_provider_error(
        Exception("litellm.RateLimitError: 429 RESOURCE_EXHAUSTED: Quota exceeded for requests per minute")
    )
    assert "rate limit" in msg_429.lower() or "rpm" in msg_429.lower()
    assert "internal server error" not in msg_429.lower()

    msg_exc = _friendly_provider_error(
        litellm.RateLimitError(
            message="Too many requests", llm_provider="gemini", model="gemini-4-hydrogen"
        )
    )
    assert "rate limit" in msg_exc.lower() or "quota" in msg_exc.lower()


def test_friendly_provider_error_maps_not_found_overloaded_context_and_auth():
    msg_404 = _friendly_provider_error(
        Exception("404 models/gemini-4-hydrogen is not found for API version v1beta")
    )
    assert "unavailable" in msg_404.lower()

    msg_503 = _friendly_provider_error(
        Exception("503 Service Unavailable: The model is overloaded")
    )
    assert "overloaded" in msg_503.lower() or "503" in msg_503.lower()

    msg_ctx = _friendly_provider_error(
        Exception("context_length_exceeded: maximum context length is 128000 tokens")
    )
    assert "context" in msg_ctx.lower()

    msg_403 = _friendly_provider_error(
        Exception("403 PERMISSION_DENIED: billing account not active")
    )
    assert "access denied" in msg_403.lower() or "billing" in msg_403.lower()


def test_gemini_4_thinking_capabilities():
    from backend.thinking_policy import build_litellm_thinking_params

    for model in ("gemini-4-neon", "gemini-4-hydrogen"):
        cap = resolve_thinking_capability(model)
        assert cap.supports_reasoning is True
        assert cap.mode == "level"
        assert cap.levels == ("low", "medium", "high", "xhigh")

        translated = build_litellm_thinking_params(model, "xhigh")
        assert translated.model_kwargs == {"reasoning_effort": "xhigh"}

    flash_latest = resolve_thinking_capability("gemini-flash-latest")
    assert flash_latest.supports_reasoning is True
    assert flash_latest.mode == "level"
    assert flash_latest.levels == ("low", "medium", "high")

    pro_cap = resolve_thinking_capability("gemini-pro-latest")
    assert pro_cap.supports_reasoning is True
    assert pro_cap.mode == "level"
    assert pro_cap.levels == ("low", "medium", "high")


def test_data_driven_thinking_capabilities_across_all_providers():
    # OpenAI GPT-6.2 Astra -> ['low', 'medium', 'high', 'xhigh', 'max']
    gpt6 = resolve_thinking_capability("gpt-6.2-astra")
    assert gpt6.supports_reasoning is True
    assert "xhigh" in gpt6.levels
    assert "max" in gpt6.levels

    # Anthropic Claude Sonnet 5.5 -> ['low', 'medium', 'high', 'xhigh', 'max']
    claude55 = resolve_thinking_capability("claude-sonnet-5-5")
    assert claude55.supports_reasoning is True
    assert claude55.mode == "adaptive_effort"
    assert "xhigh" in claude55.levels

    # DeepSeek V4 Pro -> ['off', 'low', 'high', 'max']
    ds_v4 = resolve_thinking_capability("deepseek-v4-pro")
    assert ds_v4.supports_reasoning is True
    assert ds_v4.levels == ("off", "low", "high", "max")

    # Kimi K3 -> ['low', 'high', 'max']
    kimi_k3 = resolve_thinking_capability("kimi-k3")
    assert kimi_k3.supports_reasoning is True
    assert kimi_k3.levels == ("low", "high", "max")

    # Mistral Large Latest -> ['low', 'medium', 'high']
    mistral_cap = resolve_thinking_capability("mistral-large-latest")
    assert mistral_cap.supports_reasoning is True
    assert mistral_cap.levels == ("low", "medium", "high")


def test_extract_messages_restores_persisted_error_on_reload():
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from backend.routes.chat import _extract_messages_from_state

    raw = [
        HumanMessage(content="do a summary of the book"),
        AIMessage(
            content="",
            tool_calls=[{"id": "call_1", "name": "mcp_query_graph", "args": {}}],
        ),
        ToolMessage(content="chunk", tool_call_id="call_1"),
    ]
    extracted = _extract_messages_from_state(
        raw,
        activity_history=[[{"name": "Checked your corpus", "status": "error"}]],
        error_history=["Rate limit or quota reached (429 / RPM)."],
    )
    assistants = [m for m in extracted if m["role"] == "assistant"]
    assert len(assistants) == 1
    assert assistants[0]["is_error"] is True
    assert assistants[0]["content"].startswith("Error: Rate limit or quota reached")
    assert len(assistants[0]["activity"]) == 1
