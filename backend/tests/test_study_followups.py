"""Tests for Study / Quiz Me mode prompts and follow-up question extraction."""

from backend.mcp_server.formatter import extract_follow_up_questions
from backend.mcp_server.think_parser import FollowUpTagStreamFilter
from backend.services.repo_context import (
    build_selected_sources_prompt,
    build_study_mode_prompt,
)


def test_extract_follow_up_questions_json_and_strips_tag():
    raw = (
        "Here is the summary [Book, p. 12](file://book#page=12).\n\n"
        '<follow_ups>["What happened in Chapter 3?", "How does cash flow differ?"]</follow_ups>'
    )
    cleaned, questions = extract_follow_up_questions(raw)
    assert "<follow_ups>" not in cleaned
    assert cleaned == "Here is the summary [Book, p. 12](file://book#page=12)."
    assert questions == [
        "What happened in Chapter 3?",
        "How does cash flow differ?",
    ]


def test_extract_follow_up_questions_bullet_fallback_and_cap():
    raw = (
        "Summary body.\n"
        "<follow_ups>\n"
        "- Question 1?\n"
        "- Question 2?\n"
        "- Question 3?\n"
        "- Question 4?\n"
        "- Question 5?\n"
        "</follow_ups>"
    )
    cleaned, questions = extract_follow_up_questions(raw)
    assert cleaned == "Summary body."
    assert questions == ["Question 1?", "Question 2?", "Question 3?", "Question 4?"]


def test_follow_up_stream_filter_suppresses_across_chunk_boundaries():
    flt = FollowUpTagStreamFilter()
    chunks = [
        "Hello ",
        "world.<foll",
        'ow_ups>["Q1?", "Q2?"]',
        "</follow_ups>",
    ]
    visible = "".join(flt.feed(c) for c in chunks) + flt.flush()
    assert visible == "Hello world."


def test_study_mode_and_selected_sources_prompts():
    assert build_study_mode_prompt({"study_mode": False}) is None
    study_prompt = build_study_mode_prompt({"study_mode": True})
    assert study_prompt is not None
    assert "ACTIVE RECALL" in study_prompt

    src_prompt = build_selected_sources_prompt(
        {"source_scope": {"doc_ids": ["Financial Shenanigans"]}}
    )
    assert src_prompt is not None
    assert "<follow_ups>" in src_prompt
