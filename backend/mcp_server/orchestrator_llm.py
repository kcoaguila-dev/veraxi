"""LiteLLM model normalization, provider message sanitization, retry, and tool recovery."""

import asyncio
import copy
import logging
import re
from collections.abc import Sequence
from contextvars import ContextVar
from typing import Any

import litellm
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_litellm import ChatLiteLLM

from backend.config import get_config
from backend.mcp_server.orchestrator import (
    _PROVIDER_REASONING_KEYS,
    _THINKING_CONTENT_TYPES,
)

logger = logging.getLogger(__name__)

def _strip_thinking_content_blocks(content: Any) -> Any:
    """Drop provider-specific thinking/reasoning blocks from multipart content."""
    if not isinstance(content, list):
        return content
    filtered = [
        part
        for part in content
        if not (isinstance(part, dict) and part.get("type") in _THINKING_CONTENT_TYPES)
    ]
    if not filtered and content:
        return ""
    return filtered


def _sanitize_messages_for_provider(
    messages: Sequence[BaseMessage],
) -> list[BaseMessage]:
    sanitized = []
    for message in messages:
        message_copy = copy.deepcopy(message)
        for key in _PROVIDER_REASONING_KEYS:
            message_copy.additional_kwargs.pop(key, None)
        message_copy.content = _strip_thinking_content_blocks(message_copy.content)
        sanitized.append(message_copy)
    return sanitized


_THINK_BLOCK_RE = re.compile(r"<think>(.*?)</think>", re.DOTALL)


def _extract_think_block(response: AIMessage) -> None:
    """Move an inline ``<think>...</think>`` block into reasoning_content.

    Streaming (llm_loop.py) separates <think> blocks into reasoning events
    only while the answer is being generated, so without this the trace is
    lost for non-streamed responses and never reaches the persisted
    AIMessage. Storing it in additional_kwargs is safe for multi-turn
    replay: _sanitize_messages_for_provider and the ChatLiteLLM serializer
    both strip reasoning_content before messages are sent to a provider.
    """
    if response.additional_kwargs.get("reasoning_content"):
        return
    content = response.content
    if not isinstance(content, str) or "<think>" not in content:
        return
    match = _THINK_BLOCK_RE.search(content)
    if not match:
        return
    reasoning = match.group(1)
    if reasoning:
        response.additional_kwargs["reasoning_content"] = reasoning
    response.content = content[: match.start()] + content[match.end() :]


_request_api_key: ContextVar[str | None] = ContextVar("_request_api_key", default=None)
_request_base_url: ContextVar[str | None] = ContextVar(
    "_request_base_url", default=None
)


_PROVIDER_TO_LITELLM_PREFIX: dict[str, str] = {
    "google": "gemini/",
    "anthropic": "anthropic/",
    "deepseek": "deepseek/",
    "mistral": "mistral/",
    "kimi": "moonshot/",
    "groq": "groq/",
    "openai": "openai/",
}


def normalize_litellm_model(
    model_name: str,
    base_url: str | None = None,
    provider: str | None = None,
) -> tuple[str, str | None]:
    """
    Ensures model names have the correct provider prefix required by LiteLLM.
    LiteLLM routes bare model names (like 'gemini-3.6-flash' or 'claude-3-5-sonnet')
    to Vertex AI or raises ProviderNotFound unless properly prefixed with 'gemini/',
    'anthropic/', etc.
    """
    if not model_name:
        return model_name, base_url

    if provider:
        p = provider.strip().lower()
        if p == "local":
            if base_url and ("11434" in base_url or model_name.lower().startswith("ollama")):
                return (
                    model_name
                    if model_name.startswith(("ollama_chat/", "ollama/"))
                    else f"ollama_chat/{model_name}"
                ), base_url
            return (
                model_name
                if model_name.startswith("openai/")
                else f"openai/{model_name}"
            ), base_url
        if prefix := _PROVIDER_TO_LITELLM_PREFIX.get(p):
            if model_name.startswith(prefix):
                return model_name, None
            return f"{prefix}{model_name}", None

    from backend.models_config import DEFAULT_PROVIDER_MODELS

    if model_name in DEFAULT_PROVIDER_MODELS.get("groq", []):
        return f"groq/{model_name}", base_url

    known_prefixes = (
        "gemini/",
        "anthropic/",
        "deepseek/",
        "mistral/",
        "groq/",
        "moonshot/",
        "openai/",
        "ollama_chat/",
        "ollama/",
        "openrouter/",
        "azure/",
        "bedrock/",
        "vertex_ai/",
    )
    if any(model_name.startswith(p) for p in known_prefixes):
        return model_name, base_url

    m = model_name.lower()

    if base_url:
        if "11434" in base_url or m.startswith("ollama"):
            return f"ollama_chat/{model_name}", base_url
        return f"openai/{model_name}", base_url

    if m.startswith("gemini"):
        return f"gemini/{model_name}", None
    if m.startswith("claude"):
        return f"anthropic/{model_name}", None
    if m.startswith("deepseek"):
        return f"deepseek/{model_name}", None
    if m.startswith(("mistral", "codestral", "pixtral", "ministral", "devstral")):
        return f"mistral/{model_name}", None
    if m.startswith("moonshot"):
        return f"moonshot/{model_name}", None
    if m.startswith(("llama", "allam", "canopylabs", "meta-llama", "qwen", "groq")):
        if not model_name.startswith("groq/"):
            return f"groq/{model_name}", None
        return model_name, None
    if m.startswith(("gpt", "o1", "o3", "davinci", "babbage", "chatgpt")):
        return f"openai/{model_name}", None

    for prov_name, models in DEFAULT_PROVIDER_MODELS.items():
        if model_name in models:
            p = prov_name.lower()
            if p == "google":
                return f"gemini/{model_name}", None
            if p == "anthropic":
                return f"anthropic/{model_name}", None
            if p == "deepseek":
                return f"deepseek/{model_name}", None
            if p == "mistral":
                return f"mistral/{model_name}", None
            if p == "kimi":
                return f"moonshot/{model_name}", None
            if p == "groq":
                return f"groq/{model_name}", None
            if p == "openai":
                return f"openai/{model_name}", None

    return f"openai/{model_name}", base_url


_TOOL_GENERATION_ERROR_MARKERS = (
    "tool_use_failed",
    "failed_generation",
    "failed to call a function",
    "invalid tool call",
    "tool call validation",
    "tool choice is none",
    "model called a tool",
)

_NO_TOOL_SYNTHESIS_SUFFIX = (
    "\n\nTool execution is complete and no tools are available. "
    "Answer the user's question directly in plain text/Markdown using the retrieved context above. "
    "Do NOT call or invoke any tools or functions."
)


def _exception_chain_text(exc: BaseException) -> str:
    parts: list[str] = []
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        parts.append(str(cur).lower())
        cur = cur.__cause__ or cur.__context__
    return " ".join(parts)


def _is_tool_generation_error(exc: Exception) -> bool:
    """True if a provider error indicates a malformed or disallowed tool call."""
    text = _exception_chain_text(exc)
    return any(marker in text for marker in _TOOL_GENERATION_ERROR_MARKERS)


def _has_tool_calls(message: BaseMessage) -> bool:
    if getattr(message, "tool_calls", None):
        return True
    kwargs = getattr(message, "additional_kwargs", None)
    return isinstance(kwargs, dict) and bool(kwargs.get("tool_calls"))


def _prepare_messages_for_no_tools(
    messages: Sequence[BaseMessage],
) -> list[BaseMessage]:
    """Convert tool-protocol messages into plain messages when tools are unbound."""
    prepared: list[BaseMessage] = []
    for message in messages:
        if isinstance(message, ToolMessage) or getattr(message, "type", "") == "tool":
            prepared.append(
                HumanMessage(content=f"{message.content}{_NO_TOOL_SYNTHESIS_SUFFIX}")
            )
            continue
        if isinstance(message, AIMessage) and _has_tool_calls(message):
            content = message.content
            has_text = bool(content.strip()) if isinstance(content, str) else bool(content)
            if has_text:
                prepared.append(AIMessage(content=content))
            continue
        prepared.append(message)
    return prepared


_RATE_LIMIT_RETRY_AFTER_RE = re.compile(
    r"(?:try again in|retry after)\s+(\d+(?:\.\d+)?)s", re.IGNORECASE
)
_HARD_QUOTA_MARKERS = (
    "insufficient_quota",
    "exceeded your current quota",
)
_MAX_RATE_LIMIT_WAIT_SECONDS = 5.0
_HARD_RATE_LIMIT_CUTOFF_SECONDS = 15.0


def _extract_rate_limit_delay(exc: Exception) -> float | None:
    """Return bounded retry delay in seconds for transient rate limits, or None if non-retryable."""
    text = str(exc).lower()
    if any(marker in text for marker in _HARD_QUOTA_MARKERS):
        return None
    match = _RATE_LIMIT_RETRY_AFTER_RE.search(text)
    if match:
        requested = float(match.group(1))
        if requested > _HARD_RATE_LIMIT_CUTOFF_SECONDS:
            return None
        return min(requested + 0.25, _MAX_RATE_LIMIT_WAIT_SECONDS)
    return 2.0


async def _ainvoke_with_rate_limit_retry(
    client: Any,
    messages: list[BaseMessage],
    model_name: str,
    max_attempts: int = 3,
):
    """Invoke an LLM client with bounded backoff on transient RateLimitError.

    Strict fail-fast: never silently downgrades or strips the user's chosen
    thinking level if a provider rejects it.
    """
    for attempt in range(max_attempts):
        try:
            return await client.ainvoke(messages)
        except litellm.exceptions.RateLimitError as exc:
            delay = _extract_rate_limit_delay(exc)
            if delay is None or attempt >= max_attempts - 1:
                raise
            logger.warning(
                "Rate limit hit for %s (attempt %d/%d); retrying in %.2fs",
                model_name,
                attempt + 1,
                max_attempts,
                delay,
            )
            await asyncio.sleep(delay)


def _is_retryable_tool_error(exc: Exception, has_tools: bool = True) -> bool:
    """True when an invocation failed due to malformed or disallowed tool-call generation."""
    del has_tools
    return _is_tool_generation_error(exc)


async def _invoke_without_tools_with_recovery(
    llm: Any,
    messages: Sequence[BaseMessage],
    model_name: str,
    max_retries: int = 3,
):
    """Invoke a tool-free LLM, retrying if it still tries to emit a tool call."""
    working_messages = _prepare_messages_for_no_tools(messages)
    for attempt in range(max_retries):
        try:
            return await _ainvoke_with_rate_limit_retry(
                llm, working_messages, model_name
            )
        except Exception as exc:
            if not _is_retryable_tool_error(exc) or attempt >= max_retries - 1:
                raise
            logger.warning(
                "No-tool synthesis failed due to tool call attempt (Attempt %d/%d) for %s: %s",
                attempt + 1,
                max_retries,
                model_name,
                exc,
            )
            working_messages = list(working_messages)
            working_messages.append(
                HumanMessage(
                    content=(
                        "Tools are disabled for this response. Do NOT emit any tool or function calls. "
                        "Provide the final answer directly in plain Markdown text."
                    )
                )
            )


async def _ainvoke_with_tool_recovery(
    llm: Any,
    llm_with_tools: Any,
    messages: list[BaseMessage],
    model_name: str,
    max_retries: int = 3,
):
    """Invoke the LLM, retrying malformed tool-call errors and falling back without tools."""
    has_tools = llm_with_tools is not llm
    if not has_tools:
        return await _invoke_without_tools_with_recovery(
            llm, messages, model_name, max_retries=max_retries
        )

    working_messages = list(messages)
    for attempt in range(max_retries):
        try:
            return await _ainvoke_with_rate_limit_retry(
                llm_with_tools, working_messages, model_name
            )
        except Exception as exc:
            if not _is_retryable_tool_error(exc):
                raise
            logger.warning(
                "Tool invocation crashed (Attempt %d/%d) for %s: %s",
                attempt + 1,
                max_retries,
                model_name,
                exc,
            )
            if attempt < max_retries - 1:
                working_messages.append(
                    AIMessage(
                        content="[I attempted to use a tool but generated invalid syntax.]"
                    )
                )
                working_messages.append(
                    HumanMessage(
                        content=(
                            f"Your previous tool call failed with error: {exc}. "
                            "Please strictly follow the required JSON tool call format and try again."
                        )
                    )
                )
            else:
                logger.warning(
                    "Max retries reached. Falling back to llm without tools."
                )
                return await _invoke_without_tools_with_recovery(
                    llm, messages, model_name, max_retries=max_retries
                )


class _ReasoningStrippedChatLiteLLM(ChatLiteLLM):
    def _create_message_dicts(
        self, messages: list[BaseMessage], stop: list[str] | None
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        message_dicts, params = super()._create_message_dicts(messages, stop)
        for msg_dict in message_dicts:
            for key in _PROVIDER_REASONING_KEYS:
                msg_dict.pop(key, None)
            if "content" in msg_dict:
                msg_dict["content"] = _strip_thinking_content_blocks(
                    msg_dict["content"]
                )
        return message_dicts, params


def _thinking_llm_args(
    model_name: str,
    thinking_level: str | None,
    base_url: str | None = None,
) -> tuple[dict[str, Any], float | None, int | None]:
    """Translate a thinking level via the unified ``thinking_policy`` registry.

    Returns ``(model_kwargs, temperature, max_tokens_min)``. Passing reasoning
    options via ``ChatLiteLLM(model_kwargs=...)`` ensures LiteLLM forwards them
    instead of Pydantic silently dropping unknown top-level fields.
    """
    from backend.thinking_policy import build_litellm_thinking_params

    translation = build_litellm_thinking_params(
        model_name=model_name,
        thinking_level=thinking_level,
        base_url=base_url,
    )
    return (
        translation.model_kwargs,
        translation.temperature,
        translation.max_tokens_min,
    )


def _create_chat_llm(
    model_name: str,
    api_key: str | None,
    base_url: str | None = None,
    thinking_level: str | None = None,
):
    """Build the configured chat LLM client via unified LiteLLM routing."""
    config = get_config()

    cfg_api_key = getattr(config, "llm_api_key", None)
    if not isinstance(cfg_api_key, str):
        cfg_api_key = None

    cfg_base_url = getattr(config, "llm_base_url", None)
    if not isinstance(cfg_base_url, str):
        cfg_base_url = None

    effective_api_key = api_key if isinstance(api_key, str) else cfg_api_key
    effective_base_url = base_url if isinstance(base_url, str) else cfg_base_url

    normalized_model, final_base_url = normalize_litellm_model(
        model_name, effective_base_url
    )

    llm_args: dict[str, Any] = {}
    if effective_api_key:
        llm_args["api_key"] = effective_api_key
    if final_base_url:
        llm_args["api_base"] = final_base_url

    thinking_kwargs, temperature, max_tokens_min = _thinking_llm_args(
        normalized_model, thinking_level, base_url=final_base_url
    )
    if temperature is not None:
        llm_args["temperature"] = temperature
    if max_tokens_min is not None:
        llm_args["max_tokens"] = max_tokens_min
    if thinking_kwargs:
        llm_args["model_kwargs"] = thinking_kwargs

    return _ReasoningStrippedChatLiteLLM(
        model=normalized_model,
        **llm_args,
    )


