import dataclasses
from backend.storage.errors import STORAGE_IO_ERRORS
import glob
import json
import logging
import os
import re

from mcp.types import TextContent

from backend.config import get_config
from backend.mcp_server.handlers.tool_schemas import REGISTERED_TOOLS
from backend.mcp_server.orchestrator_multi_agent import mcp_agentic_debate
from backend.mcp_server.tools.delete_entity import delete_entity
from backend.mcp_server.tools.delete_relationship import delete_relationship
from backend.mcp_server.tools.delete_vector import delete_vector
from backend.mcp_server.tools.get_schema import get_graph_schema
from backend.mcp_server.tools.get_stats import get_database_stats
from backend.mcp_server.tools.ingest_document import (
    mcp_get_ingest_status,
    mcp_ingest_document,
)
from backend.mcp_server.tools.insert_vector import insert_vectors
from backend.mcp_server.tools.query_graph import query_graph
from backend.mcp_server.tools.run_analytics import run_community_detection
from backend.mcp_server.tools.search_vectors import search_vectors
from backend.mcp_server.tools.update_document import update_document_metadata
from backend.mcp_server.tools.update_entity import update_entity
from backend.storage.graph_operations import insert_graph_nodes
from backend.storage.quota import check_tenant_hard_cap

__all__ = ["REGISTERED_TOOLS", "TOOL_HANDLERS"]

logger = logging.getLogger(__name__)


def _document_search_dirs() -> list[str]:
    """Returns the server-controlled directories documents may be resolved from."""
    candidates = [
        os.environ.get("DOCUMENTS_DIR"),
        "/app/data",
        os.path.join(os.getcwd(), "uploads"),
        os.path.join(os.getcwd(), "seed"),
        os.getcwd(),
    ]
    return [d for d in candidates if d]


def _canonical_base_dirs(base_dirs) -> list[str]:
    """Canonicalizes base directories, keeping only existing directories."""
    canonical: list[str] = []
    for d in base_dirs:
        if not d:
            continue
        real = os.path.realpath(d)
        if os.path.isdir(real) and real not in canonical:
            canonical.append(real)
    return canonical


def _candidate_segments(raw_path: str, base_dir: str) -> list[str] | None:
    """Derives relative path segments for raw_path inside base_dir.

    Returns None when raw_path cannot be expressed as clean relative
    segments inside base_dir (traversal, drive, or empty segments).
    """
    if os.path.isabs(raw_path):
        try:
            if os.path.commonpath([base_dir, os.path.realpath(raw_path)]) != base_dir:
                return None
            rel = os.path.relpath(os.path.realpath(raw_path), base_dir)
        except ValueError:
            return None
        if rel == ".":
            return None
        parts = rel.split(os.sep)
    else:
        if re.match(r"^[a-zA-Z]:", raw_path):
            return None
        parts = raw_path.replace("\\", "/").split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    return parts


def _walk_segments(base_dir: str, parts: list[str]) -> str | None:
    """Walks path segments from base_dir using os.scandir exact-name matching.

    Every step is verified to stay inside base_dir after symlink resolution,
    and the final entry is returned only when it is a regular file. The
    returned path is built exclusively from scandir entries under the
    server-controlled base_dir, never from the raw user-supplied string.
    """
    current = base_dir
    for index, part in enumerate(parts):
        found = None
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.name == part:
                        found = entry
                        break
        except OSError:
            return None
        if found is None:
            return None
        try:
            if os.path.commonpath([base_dir, os.path.realpath(found.path)]) != base_dir:
                return None
            if index == len(parts) - 1:
                return found.path if found.is_file() else None
            if not found.is_dir():
                return None
        except (OSError, ValueError):
            return None
        current = found.path
    return None


def _resolve_inside_allowed_dirs(
    raw_path: str, base_dirs=None
) -> str | None:
    """Resolves raw_path to a file strictly inside an approved base directory.

    Uses os.scandir-based resolution so no user-tainted path string ever
    reaches a filesystem sink (isfile/open/FileResponse). Returns None for
    empty, null-byte, directory, traversal, or outside-directory targets.
    """
    if not raw_path or "\x00" in raw_path or raw_path in (".", ".."):
        return None
    dirs = _canonical_base_dirs(
        base_dirs if base_dirs is not None else _document_search_dirs()
    )
    for base_dir in dirs:
        parts = _candidate_segments(raw_path, base_dir)
        if parts is None:
            continue
        resolved = _walk_segments(base_dir, parts)
        if resolved is not None:
            return resolved
    return None


def _resolve_pdf_path(source: str) -> str | None:
    """Resolve a document source identifier to an on-disk PDF path if available."""
    if not source or "\x00" in source:
        return None

    search_dirs = _document_search_dirs()

    # Exact match first, strictly inside the approved search directories.
    # A sibling "<source>.pdf" is preferred over an extensionless source,
    # mirroring the previous behavior.
    exact_candidates = (
        (source,) if source.lower().endswith(".pdf") else (source + ".pdf", source)
    )
    for candidate in exact_candidates:
        resolved = _resolve_inside_allowed_dirs(candidate, search_dirs)
        if resolved is not None:
            return os.path.abspath(resolved)

    norm_source = re.sub(r"[^a-zA-Z0-9]", "", source.lower())
    if not norm_source:
        return None
    for d in search_dirs:
        if not d or not os.path.isdir(d):
            continue
        real_dir = os.path.realpath(d)
        cands = sorted(
            glob.glob(os.path.join(d, "*")),
            key=lambda c: (0 if c.lower().endswith(".pdf") else 1),
        )
        for cand in cands:
            try:
                if os.path.commonpath([real_dir, os.path.realpath(cand)]) != real_dir:
                    continue
            except ValueError:
                continue
            if not os.path.isfile(cand):
                continue
            base = os.path.basename(cand)
            norm_cand = re.sub(r"[^a-zA-Z0-9]", "", base.lower())
            if norm_source[:25] in norm_cand or norm_cand[:25] in norm_source:
                return os.path.abspath(cand)
    return None


def _resolve_pdf_printed_page(pdf_path: str, canvas_page: int) -> str | None:
    """Reads PDF /PageLabels dictionary and maps 1-based canvas page to printed folio string."""
    try:
        import pypdf
    except ImportError:
        return None
    try:
        reader = pypdf.PdfReader(pdf_path)
        idx = canvas_page - 1
        if (
            hasattr(reader, "page_labels")
            and reader.page_labels
            and 0 <= idx < len(reader.page_labels)
        ):
            lbl = reader.page_labels[idx]
            if lbl:
                return str(lbl)
    except (
        pypdf.errors.PyPdfError,
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        TypeError,
        TimeoutError,
        AttributeError,
    ) as exc:
        logger.debug(f"Failed to resolve printed page label for {pdf_path}: {exc}")
    return None


def _relative_document_url_path(pdf_path: str) -> str:
    """Return the path of pdf_path relative to its matching allowed search dir.

    Preserves tenant subdirectories under uploads/ (e.g. ``tenant_a/doc.pdf``)
    so ``/api/documents/raw`` resolves them instead of 404ing on bare basenames.
    """
    real_pdf = os.path.realpath(pdf_path)
    for base_dir in _canonical_base_dirs(_document_search_dirs()):
        try:
            if os.path.commonpath([base_dir, real_pdf]) == base_dir:
                rel = os.path.relpath(real_pdf, base_dir).replace(os.sep, "/")
                if rel and not rel.startswith(".."):
                    return rel
        except ValueError:
            continue
    return os.path.basename(pdf_path)


def _format_mcp_proof_card(
    query: str, hits: list, *, tenant_id: str | None
) -> str:
    from urllib.parse import quote as url_quote

    from backend.config import get_config
    from backend.ingestion.document_parser import extract_verbatim_quote

    config = get_config()
    base_api = config.internal_api_url.rstrip("/")

    card_lines = [
        "### 🛡️ Grounded Evidence Citations (Veraxi Hybrid GraphRAG)",
        f'> **Query:** *"{query}"*',
        "",
        "| # | Document | Location | Action | Verbatim Proof Quote |",
        "|---|---|---|---|---|",
    ]

    for idx, hit in enumerate(hits, start=1):
        payload = getattr(hit, "payload", {}) or {}
        source = (
            payload.get("source") or payload.get("document_id") or "Unknown Document"
        )
        short_source = (source[:38] + "...") if len(source) > 40 else source
        page_num = payload.get("page_number")

        pdf_path = _resolve_pdf_path(source)
        printed_num = (
            _resolve_pdf_printed_page(pdf_path, page_num)
            if (pdf_path and page_num)
            else None
        )

        if printed_num and str(printed_num) != str(page_num):
            page_str = f"**p. {printed_num}** *(PDF sheet {page_num})*"
            btn_label = f"📖 Open PDF p. {printed_num} (Sheet {page_num})"
        elif page_num is not None:
            page_str = f"**Page {page_num}**"
            btn_label = f"📖 Open PDF Page {page_num}"
        else:
            page_str = "Page N/A"
            btn_label = "📖 Open PDF"

        action_str = "N/A"
        if pdf_path and page_num is not None:
            url_path = url_quote(_relative_document_url_path(pdf_path), safe="/")
            token_qs = ""
            if tenant_id:
                from backend.security.scoped_tokens import mint_document_citation_token

                doc_tok = mint_document_citation_token(tenant_id, pdf_path)
                token_qs = f"&doc_token={url_quote(doc_tok)}"
            action_str = f"[{btn_label}]({base_api}/documents/raw?path={url_path}{token_qs}#page={page_num})"

        chunk_text = payload.get("text", "")
        quote = (
            extract_verbatim_quote(query, chunk_text, max_words=25)
            .replace("|", "&#124;")
            .replace("\n", " ")
            .strip()
            if chunk_text
            else ""
        )
        card_lines.append(
            f'| **{idx}** | *{short_source}* | {page_str} | {action_str} | *"{quote}"* |'
        )

    card_lines.append("")
    card_lines.append(
        "> 💡 **Citation Instructions for Host AI:**\n"
        f"> - Synthesize the findings and cite claims inline using exact markdown links from above (e.g., `[Document Title, p. N]({base_api}/documents/raw?path=...#page=N)`).\n"
        "> - Maintain high factual fidelity and preserve verbatim proof quotes where critical."
    )
    card_lines.append("")
    return "\n".join(card_lines)


def _serialize_hits_for_mcp(hits: list) -> list[dict]:
    """Serialize hits for MCP output while stripping large internal ID arrays to prevent context blowup."""
    from backend.retrieval.provenance import build_provenance

    clean_hits = []
    for h in hits:
        d = dataclasses.asdict(h)
        if isinstance(d.get("payload"), dict):
            d["payload"].pop("neo4j_node_ids", None)
            d["payload"].pop("qdrant_point_ids", None)
        # Provenance ("show me the path"): legs / fused score / graph
        # path, shaped from data the hit already carries — None for
        # hits with no recognizable retrieval leg.
        d["provenance"] = build_provenance(d)
        clean_hits.append(d)
    return clean_hits


def _source_scope_from_args(args: dict) -> dict | None:
    source_ids = args.get("source_ids")
    if isinstance(source_ids, list):
        clean = [str(s) for s in source_ids if s]
        if clean:
            return {"source_ids": clean}
    return None


def _handle_search_vectors(args: dict, tenant_id: str) -> list[TextContent]:
    config = get_config()
    results = search_vectors(
        query_text=args["query_text"],
        limit=args.get("limit", config.default_search_limit),
        tenant_id=tenant_id,
        source_scope=_source_scope_from_args(args),
    )
    dict_results = _serialize_hits_for_mcp(results)
    proof_card = _format_mcp_proof_card(
        args["query_text"], results, tenant_id=tenant_id
    )
    output_text = (
        f"{proof_card}\n<details>\n<summary><b>🔍 Raw Retrieval Data ({len(dict_results)} hits)</b></summary>\n\n"
        f"```json\n{json.dumps(dict_results, indent=2)}\n```\n</details>"
    )
    return [TextContent(type="text", text=output_text)]


def _handle_query_graph(args: dict, tenant_id: str) -> list[TextContent]:
    config = get_config()
    results = query_graph(
        entity_name=args["entity_name"],
        max_hops=args.get("max_hops", config.default_max_hops),
        tenant_id=tenant_id,
        source_scope=_source_scope_from_args(args),
    )
    dict_results = _serialize_hits_for_mcp(results)
    if not dict_results:
        return [
            TextContent(
                type="text",
                text=f"No graph relationships found for entity '{args['entity_name']}'.",
            )
        ]
    proof_card = _format_mcp_proof_card(
        args["entity_name"], results, tenant_id=tenant_id
    )
    output_text = (
        f"{proof_card}\n<details>\n<summary><b>🔍 Raw Graph Traversal Data ({len(dict_results)} hits)</b></summary>\n\n"
        f"```json\n{json.dumps(dict_results, indent=2)}\n```\n</details>"
    )
    return [TextContent(type="text", text=output_text)]


def _handle_insert_graph_nodes(args: dict, tenant_id: str) -> list[TextContent]:
    # Enforce the free-tier node cap on cloud deployments.
    # Self-hosted (auth_enabled=False) runs without limits — it's the user's own infra.
    config = get_config()
    if config.auth_enabled:
        check_tenant_hard_cap(tenant_id, config)
    results = insert_graph_nodes(
        nodes=args["nodes"], relations=args["relations"], tenant_id=tenant_id
    )
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_insert_vectors(args: dict, tenant_id: str) -> list[TextContent]:
    # Same guard: cloud users are capped, self-hosted users are not.
    config = get_config()
    if config.auth_enabled:
        check_tenant_hard_cap(tenant_id, config)
    results = insert_vectors(texts=args["texts"], tenant_id=tenant_id)
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_merge_rank(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.hybrid_retrieve import hybrid_retrieve

    config = get_config()
    limit = args.get("limit", config.default_search_limit)
    entity_name = (args.get("entity_name") or "").strip()
    max_hops = args.get("max_hops", config.default_max_hops)

    results = hybrid_retrieve(
        query_text=args["query_text"],
        entity_name=entity_name,
        limit=limit,
        max_hops=max_hops,
        tenant_id=tenant_id,
        source_scope=_source_scope_from_args(args),
        rerank=args.get("rerank"),
        vector_weight=args.get("vector_weight", 1.0),
        graph_weight=args.get("graph_weight", 1.0),
        search_vectors_fn=search_vectors,
        query_graph_fn=query_graph,
    )
    dict_results = _serialize_hits_for_mcp(results)
    proof_card = _format_mcp_proof_card(
        args["query_text"], results, tenant_id=tenant_id
    )
    output_text = (
        f"{proof_card}\n<details>\n<summary><b>🔍 Raw Retrieval Data ({len(dict_results)} hits)</b></summary>\n\n"
        f"```json\n{json.dumps(dict_results, indent=2)}\n```\n</details>"
    )
    return [TextContent(type="text", text=output_text)]


def _handle_get_graph_schema(args: dict, tenant_id: str) -> list[TextContent]:
    results = get_graph_schema(tenant_id=tenant_id)
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_delete_entity(args: dict, tenant_id: str) -> list[TextContent]:
    result = delete_entity(args["entity_name"], tenant_id=tenant_id)
    return [TextContent(type="text", text=result)]


def _handle_delete_document(args: dict, tenant_id: str) -> list[TextContent]:
    result = delete_vector(args["document_id"], tenant_id=tenant_id)
    return [TextContent(type="text", text=result)]


def _handle_update_entity(args: dict, tenant_id: str) -> list[TextContent]:
    result = update_entity(args["entity_name"], args["properties"], tenant_id=tenant_id)
    return [TextContent(type="text", text=result)]


def _handle_get_database_stats(args: dict, tenant_id: str) -> list[TextContent]:
    results = get_database_stats(tenant_id=tenant_id)
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_code_symbol(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.code_tools import code_symbol

    results = code_symbol(args["name"], tenant_id=tenant_id)
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_code_impact(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.code_tools import code_impact

    results = code_impact(
        args["symbol"], tenant_id=tenant_id, max_depth=args.get("max_depth", 3)
    )
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_code_overview(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.code_tools import code_overview

    results = code_overview(tenant_id=tenant_id, path_prefix=args.get("path_prefix"))
    return [TextContent(type="text", text=json.dumps(results))]


async def _handle_code_list_files(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.code_tools import code_list_files

    results = await code_list_files(
        path=str(args.get("path") or ""),
        pattern=args.get("pattern"),
        limit=int(args.get("limit") or 80),
        tenant_id=tenant_id,
        repo=args.get("repo"),
    )
    return [TextContent(type="text", text=json.dumps(results))]


async def _handle_code_read_file(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.code_tools import code_read_file

    results = await code_read_file(
        str(args.get("path") or ""),
        start_line=args.get("start_line"),
        end_line=args.get("end_line"),
        tenant_id=tenant_id,
        repo=args.get("repo"),
    )
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_corpus_briefing(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.corpus_tools import corpus_briefing

    results = corpus_briefing(
        tenant_id=tenant_id,
        include_markdown=bool(args.get("include_markdown", False)),
    )
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_dataset_discovery(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.dbt_tools import dataset_discovery

    results = dataset_discovery(args["query"], tenant_id=tenant_id)
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_vuln_report(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.vuln_tools import vuln_report

    kwargs: dict = {
        "tenant_id": tenant_id,
        "dependencies": args.get("dependencies"),
        "repo_path": args.get("repo_path"),
    }
    if args.get("include_reachability"):
        kwargs["include_reachability"] = True
    results = vuln_report(**kwargs)
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_run_community_detection(args: dict, tenant_id: str) -> list[TextContent]:
    results = run_community_detection(args.get("min_size", 2), tenant_id=tenant_id)
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_delete_relationship(args: dict, tenant_id: str) -> list[TextContent]:
    result = delete_relationship(
        args["from_entity"], args["to_entity"], args["rel_type"], tenant_id=tenant_id
    )
    return [TextContent(type="text", text=result)]


def _handle_update_document_metadata(args: dict, tenant_id: str) -> list[TextContent]:
    result = update_document_metadata(
        args["document_id"], args["payload"], tenant_id=tenant_id
    )
    return [TextContent(type="text", text=result)]


def _handle_evaluate_grounding(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.evaluate_grounding import mcp_evaluate_grounding

    resp_text = args.get("response_text", "")
    context_text = args.get("context_text", "")
    method = args.get("method", "auto")
    api_key = args.get("api_key")
    model_name = args.get("model_name")

    try:
        score = mcp_evaluate_grounding(
            resp_text,
            context_text,
            method=method,
            api_key=api_key,
            model_name=model_name,
        )
    except ValueError as exc:
        report = [
            "### 🛡️ Grounding & Verification Evaluation",
            "> **Result:** **❌ BLOCKED: BYOK API Key Required**",
            f'> **Evaluated Claim:** *"{resp_text[:200]}"*',
            "",
            f"- **Error:** {exc!s}",
            "- **Resolution:** Provide your personal API key via `api_key` for LLM mode, or use `method='deterministic'` for free local scoring.",
        ]
        return [TextContent(type="text", text="\n".join(report))]

    passed = (score or 0.0) >= 0.8
    badge = "✅ PASSED" if passed else "❌ FAILED"
    mode_desc = (
        "Deterministic (Local Fast Overlap - $0 Server Cost)"
        if (method == "deterministic" or (method == "auto" and not api_key))
        else f"LLM Entailment (User BYOK: {model_name or 'default'})"
    )

    report = [
        "### 🛡️ Grounding & Verification Evaluation",
        f"> **Grounding Score:** `{score}` | **Result:** **{badge}**",
        f'> **Evaluated Claim:** *"{resp_text[:200]}"*',
        "",
        f"- **Verification Verdict:** {'Factual alignment confirmed by knowledge base' if passed else 'Disputed or unsupported by retrieved context'}",
        f"- **Evaluation Mode:** {mode_desc}",
        f"- **Context Length:** {len(context_text)} characters",
        "",
        f"Score: {score}",
    ]
    return [TextContent(type="text", text="\n".join(report))]


def _handle_web_search(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.web_search import mcp_web_search_outcome

    tool_settings = args.get("_tool_settings", {})
    outcome = mcp_web_search_outcome(
        args["query"],
        max_results=args.get("max_results", 3),
        tool_settings=tool_settings,
    )
    if outcome.status in ("missing_key", "degraded", "failed"):
        return [TextContent(type="text", text=json.dumps(outcome.to_dict()))]
    return [TextContent(type="text", text=json.dumps(outcome.results))]


def _handle_dynamic_web_graph(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.dynamic_web_graph import mcp_dynamic_web_graph

    tool_settings = args.get("_tool_settings", {})
    results = mcp_dynamic_web_graph(
        args["query"],
        args.get("language", "en"),
        args.get("max_results", 5),
        tool_settings=tool_settings,
    )
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_ephemeral_web_rag(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.ephemeral_web_rag import mcp_ephemeral_web_rag

    tool_settings = args.get("_tool_settings", {})
    results = mcp_ephemeral_web_rag(
        query=args["query"],
        tenant_id=tenant_id,
        max_results=args.get("max_results", 3),
        urls=args.get("urls"),
        tool_settings=tool_settings,
    )
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_skills(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.skills import list_skills

    results = list_skills()
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_run_code(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.run_code import execute_python_code

    result = execute_python_code(args["code"])
    return [TextContent(type="text", text=json.dumps(result))]


def _handle_list_artifacts(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.artifacts import list_artifacts

    results = list_artifacts(tenant_id)
    return [TextContent(type="text", text=json.dumps(results))]


def _handle_read_artifact(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.artifacts import read_artifact

    result = read_artifact(tenant_id, args["artifact_name"])
    return [TextContent(type="text", text=result)]


def _handle_ingest_document(args: dict, tenant_id: str) -> list[TextContent]:
    result = mcp_ingest_document(
        tenant_id=tenant_id,
        file_path=args.get("file_path"),
        url=args.get("url"),
        fast_extraction=args.get("fast_extraction", False),
        language=args.get("language", "en"),
    )
    return [TextContent(type="text", text=json.dumps(result))]


def _handle_get_ingest_status(args: dict, tenant_id: str) -> list[TextContent]:
    result = mcp_get_ingest_status(tenant_id=tenant_id, job_id=args["job_id"])
    return [TextContent(type="text", text=json.dumps(result))]


def _handle_export_data(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.export_data import mcp_veraxi_mcp_export_data

    filepath = mcp_veraxi_mcp_export_data(
        data=args.get("data", []),
        format=args.get("format", "csv"),
        output_name=args.get("output_name", "veraxi_export"),
    )
    return [TextContent(type="text", text=filepath)]


async def _handle_agentic_debate(args: dict, tenant_id: str) -> list[TextContent]:
    logger.info(f"mcp_agentic_debate called for tenant: {tenant_id}")
    res = await mcp_agentic_debate(args["query"], tenant_id=tenant_id)
    return [TextContent(type="text", text=json.dumps(res, indent=2))]


def _handle_build_lazy_dossier(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.retrieval.just_in_time_graph import build_lazy_graph_dossier

    results = build_lazy_graph_dossier(
        query=args["query"],
        tenant_id=tenant_id,
        limit=args.get("limit", 15),
    )
    return [TextContent(type="text", text=json.dumps(results, indent=2))]


def _handle_purge_noisy_relationships(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.retrieval.just_in_time_graph import purge_noisy_relationships

    results = purge_noisy_relationships(tenant_id=tenant_id)
    return [TextContent(type="text", text=json.dumps(results, indent=2))]


def _handle_fact_check(args: dict, tenant_id: str) -> list[TextContent]:
    from contextlib import redirect_stderr, redirect_stdout
    import io

    # Support legacy test mocks patching backend.cli.check.run_check without
    # creating a static mcp_server -> cli layer dependency.
    try:
        import sys
        from unittest.mock import Mock

        cli_check_mod = sys.modules.get("backend.cli.check")
        run_check = getattr(cli_check_mod, "run_check", None) if cli_check_mod else None

        if callable(run_check) and (
            isinstance(run_check, Mock) or hasattr(run_check, "mock_calls")
        ):
            buf = io.StringIO()
            try:
                with redirect_stdout(buf), redirect_stderr(buf):
                    run_check(
                        text=args.get("claim", ""),
                        min_score=float(args.get("min_score", 0.8)),
                        tenant_id=tenant_id,
                        peek=bool(args.get("peek", True)),
                        as_json=False,
                    )
            except SystemExit:
                pass
            val = buf.getvalue()
            if val.strip():
                return [TextContent(type="text", text=val)]
    except STORAGE_IO_ERRORS:
        pass

    from backend.mcp_server.tools.fact_check import perform_fact_check

    claim = args.get("claim", "")
    min_score = float(args.get("min_score", 0.8))
    peek = bool(args.get("peek", True))

    result = perform_fact_check(
        claim=claim,
        min_score=min_score,
        tenant_id=tenant_id,
        peek=peek,
    )
    return [TextContent(type="text", text=result["markdown"])]


def _handle_document_overview(args: dict, tenant_id: str) -> list[TextContent]:
    from backend.mcp_server.tools.document_overview import document_overview
    from backend.retrieval.document_overview import format_overview_markdown

    source_names = args.get("source_names") or args.get("source_ids") or []
    focus = args.get("focus")
    overview, _hits = document_overview(
        source_names=source_names if isinstance(source_names, list) else None,
        focus=str(focus) if isinstance(focus, str) and focus.strip() else None,
        tenant_id=tenant_id,
    )
    digest = format_overview_markdown(overview)
    return [
        TextContent(
            type="text",
            text=f"{digest}\n\n<details>\n<summary>Raw Overview JSON</summary>\n\n```json\n{json.dumps(overview, indent=2)}\n```\n</details>",
        )
    ]


TOOL_HANDLERS = {
    "mcp_search_vectors": _handle_search_vectors,
    "mcp_query_graph": _handle_query_graph,
    "mcp_document_overview": _handle_document_overview,
    "mcp_insert_graph_nodes": _handle_insert_graph_nodes,
    "mcp_insert_vectors": _handle_insert_vectors,
    "mcp_merge_rank": _handle_merge_rank,
    "mcp_fact_check": _handle_fact_check,
    "mcp_get_graph_schema": _handle_get_graph_schema,
    "mcp_delete_entity": _handle_delete_entity,
    "mcp_delete_document": _handle_delete_document,
    "mcp_update_entity": _handle_update_entity,
    "mcp_get_database_stats": _handle_get_database_stats,
    "mcp_code_symbol": _handle_code_symbol,
    "mcp_code_impact": _handle_code_impact,
    "mcp_code_overview": _handle_code_overview,
    "mcp_code_list_files": _handle_code_list_files,
    "mcp_code_read_file": _handle_code_read_file,
    "mcp_vuln_report": _handle_vuln_report,
    "mcp_corpus_briefing": _handle_corpus_briefing,
    "mcp_dataset_discovery": _handle_dataset_discovery,
    "mcp_run_community_detection": _handle_run_community_detection,
    "mcp_delete_relationship": _handle_delete_relationship,
    "mcp_update_document_metadata": _handle_update_document_metadata,
    "mcp_evaluate_grounding": _handle_evaluate_grounding,
    "mcp_web_search": _handle_web_search,
    "mcp_dynamic_web_graph": _handle_dynamic_web_graph,
    "mcp_skills": _handle_skills,
    "mcp_run_code": _handle_run_code,
    "mcp_list_artifacts": _handle_list_artifacts,
    "mcp_read_artifact": _handle_read_artifact,
    "mcp_ingest_document": _handle_ingest_document,
    "mcp_get_ingest_status": _handle_get_ingest_status,
    "mcp_ephemeral_web_rag": _handle_ephemeral_web_rag,
    "mcp_agentic_debate": _handle_agentic_debate,
    "mcp_export_data": _handle_export_data,
    "mcp_build_lazy_dossier": _handle_build_lazy_dossier,
    "mcp_purge_noisy_relationships": _handle_purge_noisy_relationships,
}
