import asyncio
import json
import logging
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Sequence
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Annotated, Any, TypedDict

import sentry_sdk
from langchain_core.messages import (
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field

from backend.config import get_config
from backend.mcp_server.formatter import (
    _finalize_metrics,
    _prepend_system_messages,
    count_context_segments,
    extract_follow_up_questions,
    extract_usage_from_response,
    shape_usage,
)
from backend.mcp_server.tool_dispatch import get_tools
from backend.retrieval.provenance import build_provenance

logger = logging.getLogger(__name__)

_request_model: ContextVar[str | None] = ContextVar("_request_model", default=None)


_PROVIDER_REASONING_KEYS = (
    "reasoning_content",
    "thinking_blocks",
    "reasoning",
    "provider_specific_fields",
)
_THINKING_CONTENT_TYPES = frozenset({"thinking", "redacted_thinking", "reasoning"})


from backend.mcp_server.orchestrator_llm import (  # noqa: F401
    _ReasoningStrippedChatLiteLLM,
    _ainvoke_with_rate_limit_retry,
    _ainvoke_with_tool_recovery,
    _create_chat_llm,
    _exception_chain_text,
    _extract_rate_limit_delay,
    _extract_think_block,
    _has_tool_calls,
    _invoke_without_tools_with_recovery,
    _is_retryable_tool_error,
    _is_tool_generation_error,
    _prepare_messages_for_no_tools,
    _request_api_key,
    _request_base_url,
    _sanitize_messages_for_provider,
    _strip_thinking_content_blocks,
    _thinking_llm_args,
    normalize_litellm_model,
)


class AgentState(TypedDict):
    messages: Annotated[Sequence[BaseMessage], add_messages]
    tenant_id: str
    context_relevance: str
    retrieved_context: str
    query_embedding: list[float] | None
    calculate_grounding: bool
    tool_settings: dict | None


def _get_workflow():
    workflow = StateGraph(AgentState)
    workflow.add_node("agent", call_model)
    workflow.add_node("tools", execute_tools)
    workflow.add_node("evaluate", evaluate_context)
    workflow.add_node("web_search", web_search_fallback)

    workflow.add_edge(START, "agent")
    workflow.add_conditional_edges("agent", should_continue, ["tools", END])
    workflow.add_edge("tools", "evaluate")
    workflow.add_conditional_edges(
        "evaluate", route_evaluation, ["agent", "web_search"]
    )
    workflow.add_edge("web_search", "agent")

    return workflow


_CORE_BUILTIN_TOOLS = frozenset({
    "web_browser",
    "search_vectors",
    "query_graph",
    "create_office_artifact",
    "run_python_code",
})


def _integration_capability_note(tools_list: list) -> str | None:
    """Return a generic runtime note for any non-core integration tools."""
    names = [
        fn["name"]
        for t in tools_list
        if isinstance(t, dict)
        and isinstance(fn := t.get("function"), dict)
        and isinstance(fn.get("name"), str)
        and fn["name"] not in _CORE_BUILTIN_TOOLS
    ]
    if not names:
        return None
    joined = ", ".join(names)
    return (
        f"Connected external integration tools active in this chat: {joined}. "
        "When the user asks whether you have access to a connected service or "
        "requests data from it, call the relevant tool directly rather than "
        "claiming you lack access."
    )


def _append_system_note(messages: list, note: str) -> list:
    if messages and isinstance(messages[0], SystemMessage):
        updated = SystemMessage(content=f"{messages[0].content}\n\n{note}")
        return [updated, *messages[1:]]
    return [SystemMessage(content=note), *messages]


_OFFICE_ARTIFACT_FORMATS = ("pdf", "docx", "xlsx", "pptx")

_SLIDE_INTENT_EXPLICIT_RE = re.compile(r"\b(slide deck|pptx|powerpoint)\b")
_SLIDE_INTENT_CREATE_RE = re.compile(
    r"\b(create|make|build|generate|prepare|draft|design|give me|show me)\b"
    r"[^.?!]{0,80}\b(slides?|presentation)\b"
)

_SLIDE_DIRECTIVE = (
    "HIGH PRIORITY: The user is asking for a slide deck / presentation. "
    "You MUST call the create_office_artifact tool with format=\"pptx\" "
    "and a structured slides spec (one entry per slide, each with a "
    "title, optional subtitle/bullets, a theme of \"dark\" or \"light\", "
    "and an accent_color). Do not write the slides as prose, Markdown "
    "headings, HTML, or Reveal.js instead."
)


def _is_human_message(message: BaseMessage) -> bool:
    return getattr(message, "type", "") in ("human", "user") or (
        message.__class__.__name__ == "HumanMessage"
    )


def _latest_human_text(messages: Sequence[BaseMessage]) -> str:
    for message in reversed(messages):
        if _is_human_message(message) and isinstance(message.content, str):
            return message.content
    return ""


def _current_turn_messages(
    messages: Sequence[BaseMessage],
) -> Sequence[BaseMessage]:
    """Return only messages from the latest human turn onward."""
    for idx in range(len(messages) - 1, -1, -1):
        if _is_human_message(messages[idx]):
            return messages[idx + 1 :]
    return messages


from backend.mcp_server.orchestrator_artifacts import (  # noqa: F401
    MAX_CODE_TOOL_ROUNDS,
    MAX_DOC_TOOL_ROUNDS,
    _apply_deterministic_artifact_delivery,
    _blocks_from_artifact_payload,
    _blocks_from_content,
    _build_markdown_slide_block,
    _deck_ready_summary,
    _detect_office_artifact_intent,
    _ensure_office_artifact_blocks,
    _envelope_slide_titles,
    _extract_office_artifact_blocks,
    _is_office_envelope,
    _office_envelope_from_block,
    _parse_markdown_slides,
    _strip_office_envelope_blocks,
    _tool_names,
)


def _is_code_workspace(tool_settings: dict | None) -> bool:
    if not isinstance(tool_settings, dict):
        return False
    if str(tool_settings.get("workspace_mode") or "").lower() == "code":
        return True
    from backend.services.repo_context import resolve_active_repo_key

    return resolve_active_repo_key(tool_settings) is not None


def _count_tool_rounds_this_turn(messages: Sequence[BaseMessage]) -> int:
    """Count AI tool-calling rounds since the latest human message."""
    return sum(
        1
        for msg in _current_turn_messages(messages)
        if getattr(msg, "tool_calls", None)
    )


def _last_tool_paused_for_control(last_msg: BaseMessage) -> bool:
    """True if the last tool result asked for confirmation or hit plan mode."""
    artifact = getattr(last_msg, "artifact", None)
    if isinstance(artifact, list):
        for entry in artifact:
            if not isinstance(entry, dict):
                continue
            payload = entry.get("payload")
            if isinstance(payload, dict) and (
                "tool_confirmation_required" in payload
                or "approval_required" in payload
                or "plan_mode_blocked" in payload
            ):
                return True
    return False


def _can_bind_tools_this_step(
    messages: Sequence[BaseMessage],
    tool_settings: dict | None,
    *,
    is_fallback: bool,
    is_after_tool: bool,
) -> bool:
    """Decide whether the agent may invoke tools on this model step."""
    if is_fallback:
        return False
    if not is_after_tool:
        return True
    if _last_tool_paused_for_control(messages[-1]):
        return False
    if _is_code_workspace(tool_settings):
        return _count_tool_rounds_this_turn(messages) < MAX_CODE_TOOL_ROUNDS
    from backend.storage.scope import has_selected_doc_sources

    if has_selected_doc_sources(tool_settings):
        return _count_tool_rounds_this_turn(messages) < MAX_DOC_TOOL_ROUNDS
    return False


def _build_citation_rules_message(
    tool_settings: dict, *, can_bind_tools: bool
) -> SystemMessage | None:
    from backend.storage.scope import has_selected_doc_sources

    file_search_enabled = tool_settings.get("file_search_enabled", False)
    has_scoped_docs = has_selected_doc_sources(tool_settings)
    web_search = tool_settings.get("web_search", {})
    web_enabled = (
        web_search.get("enabled", False) if isinstance(web_search, dict) else False
    )
    if not (file_search_enabled or web_enabled or has_scoped_docs):
        return None
    if not can_bind_tools:
        rule_2 = (
            "2. ANTI-ATTRIBUTION-DRIFT: NEVER reuse citations from previous turns to justify new claims. "
            "Tool execution for this turn is already complete and NO tools are available right now — "
            "synthesize your final answer directly in plain text/Markdown using only the retrieved context above, "
            "and do NOT attempt to call or invoke any tools.\n"
        )
    else:
        rule_2 = (
            "2. ANTI-ATTRIBUTION-DRIFT: In multi-turn conversations and follow-up questions, NEVER reuse citations "
            "from previous turns to justify new claims. If a follow-up question introduces new entities or questions "
            "not answered by prior tool outputs, you MUST call the retrieval tools again for fresh context.\n"
        )
    return SystemMessage(
        content=(
            "CITATION & GROUNDING RULES:\n"
            "1. When information is retrieved from tools (such as web search, vector search, knowledge graph, or code search), "
            "ground your statements with inline citations as standard markdown links immediately after the corresponding "
            "claim, using the source or symbol name as the link text and the exact URL provided in the tool output as "
            "the target (e.g. [Reuters](https://...) or [merge_rank](file://backend/retrieval/merge_rank.py#L136-L278)). "
            "DO NOT use bare numeric citations like [1], and DO NOT wrap citations in parentheses.\n"
            f"{rule_2}"
            "3. DO NOT make up URLs or cite materials not retrieved by tools for the current claim."
        )
    )


async def _bind_call_model_tools(
    llm: Any,
    messages: Any,
    modified_messages: list,
    tool_settings: dict,
    tenant_id: str | None,
) -> tuple[Any, list, list]:
    tools_list = await get_tools(
        tool_settings,
        tenant_id=tenant_id,
        execution_mode=tool_settings.get("execution_mode"),
    )
    if not tools_list:
        return llm, [], modified_messages
    note = _integration_capability_note(tools_list)
    if note:
        modified_messages = _append_system_note(modified_messages, note)
    # Smaller models reliably miss create_office_artifact for
    # slide requests without a direct, high-priority nudge.
    if _detect_office_artifact_intent(messages) and (
        "create_office_artifact" in _tool_names(tools_list)
    ):
        modified_messages = _append_system_note(modified_messages, _SLIDE_DIRECTIVE)
    return llm.bind_tools(tools_list, parallel_tool_calls=True), tools_list, modified_messages


async def call_model(state: AgentState):
    """The AI Agent node that decides what to do."""
    messages = state["messages"]
    started_at = time.perf_counter()

    config = get_config()

    effective_model = _request_model.get() or config.llm_model_name

    # Inherit base args (including the gemini url injection if applicable)
    config.get_llm_client_args(model_name=effective_model)

    # Prefer a per-request key (set by the caller via _request_api_key contextvar)
    # over the server-wide LLM_API_KEY so users can supply their own key via the UI.
    effective_api_key = _request_api_key.get() or config.llm_api_key
    effective_base_url = _request_base_url.get() or None

    # Check if artifacts are enabled to inject system prompt
    tool_settings = state.get("tool_settings") or {}
    if effective_base_url:
        from backend.thinking_policy import (
            get_cached_local_probe,
            probe_local_runtime,
        )

        if get_cached_local_probe(effective_base_url) is None:
            await probe_local_runtime(effective_base_url, [effective_model])

    llm = _create_chat_llm(
        effective_model,
        effective_api_key,
        effective_base_url,
        thinking_level=tool_settings.get("thinking_level"),
    )
    artifacts_enabled = tool_settings.get("artifacts_enabled", False)
    is_code_ws = _is_code_workspace(tool_settings)

    extra_system_messages: list[SystemMessage] = []
    if artifacts_enabled or not is_code_ws:
        extra_system_messages.append(
            SystemMessage(
                content=(
                    "Artifacts are enabled. For documents, slide decks / "
                    "presentations, spreadsheets, and PDFs you MUST call "
                    "the create_office_artifact tool (format=\"pptx\" with "
                    "a slides spec for decks) — never emit those as raw "
                    "fenced blocks or prose outlines. Reserve raw fenced "
                    "blocks for UI, code, and diagrams only, e.g. "
                    "```html\n<h1>Hello</h1>\n``` or ```mermaid\ngraph TD; A-->B;\n```. "
                    "Make sure your artifacts are entirely self-contained."
                )
            )
        )

    # Determine if we should bind tools. Chat Mode stops after one tool
    # round (`is_after_tool`); Code Mode allows a bounded multi-step loop
    # (`MAX_CODE_TOOL_ROUNDS`) so the agent can list -> read -> answer.
    last_msg = messages[-1]
    is_fallback = getattr(
        last_msg, "type", ""
    ) == "human" and "Web Search Fallback Context" in str(last_msg.content)
    is_after_tool = (
        getattr(last_msg, "type", "") == "tool"
        or last_msg.__class__.__name__ == "ToolMessage"
    )
    can_bind_tools = _can_bind_tools_this_step(
        messages, tool_settings, is_fallback=is_fallback, is_after_tool=is_after_tool
    )

    from backend.services.repo_context import (
        build_selected_sources_prompt,
        build_study_mode_prompt,
        build_workspace_context_prompt,
    )

    workspace_note = await build_workspace_context_prompt(
        state.get("tenant_id"),
        tool_settings,
        model_name=effective_model,
        base_url=effective_base_url,
    )
    if workspace_note:
        extra_system_messages.append(SystemMessage(content=workspace_note))
    else:
        selected_note = build_selected_sources_prompt(tool_settings)
        if selected_note:
            extra_system_messages.append(SystemMessage(content=selected_note))

    study_note = build_study_mode_prompt(tool_settings)
    if study_note:
        extra_system_messages.append(SystemMessage(content=study_note))

    citation_msg = _build_citation_rules_message(
        tool_settings, can_bind_tools=can_bind_tools
    )
    if citation_msg is not None:
        extra_system_messages.append(citation_msg)

    extra_system_messages.append(_current_date_system_message())

    from backend.prompts import CHAT_SYSTEM_PROMPT, CODE_SYSTEM_PROMPT

    custom_system_prompt = tool_settings.get("custom_system_prompt")
    modified_messages = _prepend_system_messages(
        messages,
        extra_system_messages,
        custom_system_prompt=custom_system_prompt,
        base_system_prompt=CODE_SYSTEM_PROMPT if is_code_ws else CHAT_SYSTEM_PROMPT,
    )
    modified_messages = _sanitize_messages_for_provider(modified_messages)

    bound_tools: list = []
    if not can_bind_tools:
        llm_with_tools = llm
    else:
        llm_with_tools, bound_tools, modified_messages = await _bind_call_model_tools(
            llm,
            messages,
            modified_messages,
            tool_settings,
            state.get("tenant_id"),
        )

    response = await _ainvoke_with_tool_recovery(
        llm, llm_with_tools, modified_messages, effective_model
    )

    if not response:
        raise RuntimeError("Failed to get response from LLM")

    # Persist any inline <think> reasoning on the message itself so it
    # survives history reads / web reloads, not just live streaming.
    _extract_think_block(response)

    # Artifact delivery must not depend on the LLM copy-pasting the
    # create_office_artifact block back verbatim: re-attach the exact
    # tool block (or build one from prose slides) deterministically.
    _apply_deterministic_artifact_delivery(response, messages)

    # Inject the model name into the response so it gets saved to history and sent to frontend
    response.additional_kwargs["model_name"] = effective_model

    follow_up_questions: list[str] = []
    if isinstance(response.content, str) and response.content:
        cleaned_content, follow_up_questions = extract_follow_up_questions(
            response.content
        )
        response.content = cleaned_content

    metrics: dict[str, Any] = {
        # Token usage exactly as the provider reported it on this
        # response (None when the provider reported none — never
        # estimated). _finalize_metrics flattens it into the metrics.
        "usage": shape_usage(
            extract_usage_from_response(response),
            model_name=effective_model,
            base_url=effective_base_url,
        ),
        # What filled this request's context, counted locally at
        # build time (system / tool schemas / tool results incl.
        # retrieved context / dialogue). None when counting fails —
        # the breakdown is explanatory, never load-bearing.
        "context_breakdown": count_context_segments(
            modified_messages, bound_tools, effective_model
        ),
        "generation_seconds": round(time.perf_counter() - started_at, 3),
        # Pass embeddings into metrics so _finalize_metrics can compute cosine retrieval_relevance.
        # These are popped inside _finalize_metrics and never sent to the frontend.
        "query_embedding": state.get("query_embedding"),
        "context_embedding": state.get("context_embedding"),
    }
    if state.get("calculate_grounding"):
        from backend.evaluation.grounding import evaluate_groundedness

        grounding_score = evaluate_groundedness(
            response.content,
            state.get("retrieved_context", ""),
            api_key=effective_api_key,
            model_name=effective_model,
        )
        metrics["grounding_score"] = (
            round(grounding_score, 3) if grounding_score is not None else None
        )

    finalized_metrics = _finalize_metrics(metrics)
    if follow_up_questions:
        finalized_metrics["follow_up_questions"] = follow_up_questions
    response.additional_kwargs["metrics"] = finalized_metrics
    return {"messages": [response]}


async def execute_tools(state: AgentState):
    """The Tool execution node that runs DB queries and merges them."""
    from backend.mcp_server.tool_dispatch import execute_tools_internal

    messages = state["messages"]
    tenant_id = state["tenant_id"]

    last_message = messages[-1]
    tool_calls = getattr(last_message, "tool_calls", [])
    tool_messages = []

    context_str, merged = await execute_tools_internal(
        tool_calls, tenant_id, state.get("tool_settings") or {}
    )

    query_emb = None
    context_emb = None
    if state.get("calculate_grounding"):
        from backend.ingestion.chunk_embed import embed_text as _embed_text

        user_query = next(
            (
                m.content
                for m in reversed(messages)
                if getattr(m, "type", "") in ("human", "user")
                or m.__class__.__name__ == "HumanMessage"
            ),
            "",
        )
        try:
            loop = asyncio.get_running_loop()
            query_emb = (
                await loop.run_in_executor(None, _embed_text, user_query)
                if user_query
                else None
            )
            context_emb = (
                await loop.run_in_executor(None, _embed_text, context_str)
                if context_str and context_str != "No results found."
                else None
            )
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
            logger.warning("Failed to generate embedding for context: %s", repr(e))
            import sentry_sdk

            sentry_sdk.capture_exception(e)

    for tool_call in tool_calls:
        tool_messages.append(
            ToolMessage(
                content=f"Here is the context retrieved from the database:\\n{context_str}\\n\\n",
                tool_call_id=tool_call["id"],
                artifact=[
                    {
                        "id": getattr(h, "id", ""),
                        "payload": getattr(h, "payload", {}),
                        "sources": getattr(h, "sources", []),
                        "fused_score": getattr(h, "fused_score", None),
                        # Provenance ("show me the path"): legs, fused
                        # score, and graph path when a graph traversal
                        # actually contributed one — None otherwise.
                        "provenance": build_provenance(h),
                    }
                    for h in merged
                ],
            )
        )

    return {
        "messages": tool_messages,
        "retrieved_context": context_str,
        "query_embedding": query_emb,
        "context_embedding": context_emb,
    }


def should_continue(state: AgentState) -> str:
    """Router that determines if we need to call tools or if we are done."""
    messages = state["messages"]
    last_message = messages[-1]

    # If the LLM made a tool call, route to tools
    if getattr(last_message, "tool_calls", []):
        return "tools"

    # Otherwise, we are done
    return END


def _apply_observability_settings(tool_settings: dict | None):
    """Per-request observability hook.

    Process-global ``os.environ`` MUST NOT be mutated per request because
    ``LANGCHAIN_API_KEY`` / ``LANGCHAIN_TRACING_V2`` are shared across all
    concurrent tenants in the worker process. Server-wide tracing is configured
    solely via deployment environment variables.
    """
    if not tool_settings:
        return
    obs = tool_settings.get("observability")
    if isinstance(obs, dict) and obs.get("langsmith_enabled") and obs.get("langsmith_api_key"):
        logger.debug(
            "Ignoring per-request langsmith_api_key to prevent cross-tenant env mutation."
        )


def route_evaluation(state: AgentState) -> str:
    """Routes based on the evaluation grade."""
    score = state.get("context_relevance", "yes")
    if score == "yes":
        return "agent"
    return "web_search"


def _current_date_system_message() -> SystemMessage:
    """Inject today's UTC date so the model does not treat old hits as recent."""
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    return SystemMessage(
        content=(
            f"Current date: {today} (UTC). When the user asks for recent or "
            "latest news/events, prioritize sources from this timeframe and do "
            "not present older (e.g. 2024) knowledge-graph or training-cutoff "
            "facts as recent news."
        )
    )


def _format_crag_web_results(results: list[dict[str, Any]]) -> str:
    """Format top CRAG web search hits with title and URL for inline citation."""
    web_context: list[str] = []
    for i, res in enumerate(results[:10], 1):
        title = str(res.get("title") or "").strip()
        url = str(res.get("url") or "").strip()
        content = str(res.get("content") or "").strip()
        label = f"{title} ({url})" if title and url else (title or url)
        header = f"[Web Result {i} — {label}]" if label else f"[Web Result {i}]"
        web_context.append(f"{header}: {content}")
    return "\n".join(web_context)


def _build_crag_grounding_prompt(context_str: str) -> str:
    """Build the CRAG fallback grounding prompt with inline citation instructions."""
    return (
        f"Web Search Fallback Context:\n{context_str}\n\n"
        "Please provide your final answer based strictly on the above context, "
        "and cite supporting claims inline as standard markdown links using the "
        "source title and exact URL (e.g. [Reuters](https://...))."
    )


async def web_search_fallback(state: AgentState):
    """Fallback node that triggers SearXNG if the database context is insufficient."""
    logger.info("CRAG: Triggering Web Search Fallback via SearXNG...")
    messages = state["messages"]
    user_query = next(
        (
            m.content
            for m in reversed(messages)
            if getattr(m, "type", "") == "human"
            or getattr(m, "type", "") == "user"
            or m.__class__.__name__ == "HumanMessage"
        ),
        messages[0].content,
    )

    config = get_config()
    search_url = config.searxng_url

    # Apply override from tool_settings if available
    tool_settings = state.get("tool_settings") or {}
    web_settings = tool_settings.get("web_search") or {}
    if web_settings.get("provider") == "SearXNG" and web_settings.get("searxng_url"):
        search_url = web_settings.get("searxng_url")

    try:
        # Perform asynchronous web search in thread
        loop = asyncio.get_running_loop()

        from backend.mcp_server.tools.query_optimizer import (
            inject_temporal_context,
            optimize_search_query,
        )

        search_q = inject_temporal_context(
            optimize_search_query(user_query) or user_query
        )

        def _do_search():
            req = urllib.request.Request(
                f"{search_url}?q={urllib.parse.quote(search_q)}&format=json&language=all",
                headers={"User-Agent": "VeraxiAgent/1.0"},
            )
            with urllib.request.urlopen(req) as response:
                return json.loads(response.read().decode())

        data = await loop.run_in_executor(None, _do_search)

        results = data.get("results", [])
        context_str = _format_crag_web_results(results)
        if not context_str:
            context_str = "No web search results found."

        grounding_message = HumanMessage(
            content=_build_crag_grounding_prompt(context_str)
        )
        return {"messages": [grounding_message], "retrieved_context": context_str}
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
        sentry_sdk.capture_exception(e)
        logger.error(f"CRAG Web Search failed: {e}")
        return {
            "messages": [
                HumanMessage(
                    content="Web search fallback failed. Please provide your final answer based on your internal knowledge or admit lack of context."
                )
            ]
        }


class GradeDocuments(BaseModel):
    """Binary score for relevance check on retrieved documents."""

    binary_score: str = Field(
        description="Documents are relevant to the question, 'yes' or 'no'"
    )


async def evaluate_context(state: AgentState):
    """Grades the context retrieved by tools against the user's query."""
    messages = state["messages"]

    # Find the most recent human query
    user_query = next(
        (
            m.content
            for m in reversed(messages)
            if getattr(m, "type", "") == "human"
            or getattr(m, "type", "") == "user"
            or m.__class__.__name__ == "HumanMessage"
        ),
        messages[0].content,
    )

    context_str = state.get("retrieved_context", "")

    # Short-circuit if only non-retrieval / workspace tools were called
    # (e.g. code_read_file, code_list_files, code_symbol, code runner, external MCP)
    last_aimsg = next(
        (m for m in reversed(messages) if hasattr(m, "tool_calls") and m.tool_calls),
        None,
    )
    called_tool_names = (
        {tc.get("name") for tc in last_aimsg.tool_calls} if last_aimsg else set()
    )
    retrieval_tool_names = {
        "search_vectors",
        "query_graph",
        "document_overview",
        "mcp_search_vectors",
        "mcp_query_graph",
        "mcp_merge_rank",
        "mcp_document_overview",
    }
    if called_tool_names and not (called_tool_names & retrieval_tool_names):
        logger.info(
            "CRAG: Non-retrieval tools invoked. Skipping document relevance grading."
        )
        return {"context_relevance": "yes"}

    # If the DB returned nothing or is empty
    if not context_str or "No results found." in context_str:
        logger.info("CRAG: No DB results found. Grading as irrelevant.")
        return {"context_relevance": "no"}

    from backend.storage.scope import has_selected_doc_sources

    tool_settings = state.get("tool_settings") or {}
    web_search_cfg = tool_settings.get("web_search") or {}
    web_enabled = (
        web_search_cfg.get("enabled", False)
        if isinstance(web_search_cfg, dict)
        else False
    )
    if has_selected_doc_sources(tool_settings) and not web_enabled:
        logger.info(
            "CRAG: Pinned Knowledge Hub source(s) returned context and web search is disabled; staying grounded in selected sources."
        )
        return {"context_relevance": "yes"}

    logger.info("CRAG: Evaluating retrieved context...")

    config = get_config()

    effective_model = _request_model.get() or config.llm_model_name
    effective_api_key = _request_api_key.get() or config.llm_api_key
    effective_base_url = _request_base_url.get() or None

    llm = _create_chat_llm(effective_model, effective_api_key, effective_base_url)
    structured_llm_grader = llm.with_structured_output(
        GradeDocuments, method="function_calling"
    ).with_config(tags=["crag_evaluator"])

    system = """You are a grader assessing relevance of a retrieved document to a user question. \n 
    It does not need to be a stringent test. The goal is to filter out erroneous retrievals. \n
    If the document contains keyword(s) or semantic meaning related to the user question, grade it as relevant. \n
    Give a binary score 'yes' or 'no' score to indicate whether the document is relevant to the question."""

    grade_prompt = f"{system}\n\nRetrieved document: \n\n {context_str} \n\n User question: {user_query}"

    try:
        res = await structured_llm_grader.ainvoke(grade_prompt)
        score = getattr(res, "binary_score", "no")
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, TimeoutError, AttributeError, ImportError) as e:
        sentry_sdk.capture_exception(e)
        logger.error(f"CRAG Evaluation failed: {e}. Defaulting to 'no'.")
        score = "no"

    logger.info(f"CRAG: Graded context relevance as '{score}'")
    return {"context_relevance": score}
