"""Citation-style regression tests for the web tool prompts.

The web_search and dynamic_web_graph tool docstrings instruct the LLM how
to cite sources. They must follow the canonical style from
``backend/prompts.py``: inline markdown links using the exact URL from the
tool output, with bare numeric citations (``[1]``) forbidden — never the
old "[Title] only, no hyperlinks" style.
"""

from types import SimpleNamespace

from backend.mcp_server import orchestrator, tool_dispatch
from backend.mcp_server.tools import dynamic_web_graph, web_search


def test_web_search_docstrings_use_canonical_citation_style():
    module_doc = web_search.__doc__ or ""
    fn_doc = web_search.mcp_web_search.__doc__ or ""

    for doc in (module_doc, fn_doc):
        assert "](http" in doc  # an inline markdown-link example is given
        assert "[1]" in doc  # bare numeric citations are called out as banned

    combined = module_doc + fn_doc
    assert "Do not use numbers" not in combined
    assert "NEVER use markdown hyperlinks" not in combined
    assert "Just use `[Title]`" not in combined
    assert "ONLY the source" not in combined


def test_dynamic_web_graph_docstring_uses_canonical_citation_style():
    fn_doc = dynamic_web_graph.mcp_dynamic_web_graph.__doc__ or ""

    assert "](http" in fn_doc  # an inline markdown-link example is given
    assert "[1]" in fn_doc  # bare numeric citations are called out as banned
    assert "containing ONLY" not in fn_doc


def test_build_context_string_surfaces_title_and_url():
    hit = SimpleNamespace(
        sources=["vector"],
        payload={
            "title": "Reuters - Nvidia GTC",
            "url": "https://www.reuters.com/technology/nvidia-gtc",
            "text": "Jensen Huang appeared at GTC.",
        },
    )

    rendered = tool_dispatch._build_context_string([hit])

    assert "title: Reuters - Nvidia GTC" in rendered
    assert "url: https://www.reuters.com/technology/nvidia-gtc" in rendered
    assert "Jensen Huang appeared at GTC." in rendered


def test_crag_web_context_surfaces_title_url_and_citation_instruction():
    results = [
        {
            "title": "Bloomberg - Nvidia Update",
            "url": "https://www.bloomberg.com/news/nvidia",
            "content": "Nvidia unveiled Nemotron 3.5 Lightning.",
        }
    ]

    context_str = orchestrator._format_crag_web_results(results)
    prompt = orchestrator._build_crag_grounding_prompt(context_str)

    assert "Bloomberg - Nvidia Update" in context_str
    assert "https://www.bloomberg.com/news/nvidia" in context_str
    assert "](https://" in prompt


def test_current_date_system_message_injects_utc_date():
    msg = orchestrator._current_date_system_message()
    assert "Current date:" in msg.content
    assert "UTC" in msg.content
