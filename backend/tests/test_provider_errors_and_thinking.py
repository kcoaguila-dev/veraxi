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
    for model in ("gemini-4-neon", "gemini-4-hydrogen", "gemini-flash-latest"):
        cap = resolve_thinking_capability(model)
        assert cap.supports_reasoning is True
        assert cap.mode == "level"
        assert "medium" in cap.levels

    pro_cap = resolve_thinking_capability("gemini-pro-latest")
    assert pro_cap.supports_reasoning is True
    assert pro_cap.mode == "level"
