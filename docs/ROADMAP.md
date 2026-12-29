# Roadmap

This project follows a **walking skeleton** approach — build the thinnest possible
end-to-end slice first, prove the riskiest connections work, then add breadth and polish.
Phases are ordered by risk, not by file-tree position or feature importance.

## Phase 0 — Scaffolding ✅ done
- [x] Repo init, `.gitignore`, `LICENSE`, `docker-compose.yml`
- [x] `.env.example` files, `config.py` reading env vars
- [x] Folder structure (backend + Flutter app)

## Phase 1 — Prove the riskiest link: ingestion + dual-write linking ✅ done
- [x] Chunk one hardcoded document, embed it, write to Qdrant
- [x] Extract entities/relations from the same document, write to Neo4j
- [x] Confirm Neo4j nodes and Qdrant points are correctly linked by ID, both directions
- [x] `test_ingestion_linking.py` — asserts every written node/point pair is actually linked
- [x] Test suite isolated via Testcontainers (ephemeral Neo4j/Qdrant, no live dev DB needed)

This was the highest-risk unknown in the whole project. It's proven — everything else
builds on this working reliably.

## Phase 2 — Retrieval and merge_rank ✅ done
- [x] `merge_rank.py` — combine and rank graph + vector results via Reciprocal Rank Fusion
- [x] `test_merge_rank.py` — fake inputs, known-correct expected output, zero DB dependency

## Phase 3 — LLM chat loop + MCP tools ✅ done
- [x] `mcp_server/tools/query_graph.py`, `search_vectors.py`
- [x] Test `merge_rank.py` against real data from Phase 1 using the new retrieval tools
- [x] `llm_loop.py` — LLM decides when to call tools, returns an answer
- [x] Replace Phase 1's regex-based `extract.py` with schema-constrained LLM extraction
      (defined entity/relation types, validated before writing to Neo4j)
- [x] `entity_resolution.py` — Splink-based deduplication, run between extraction and
      `graph_write.py`, once real extraction produces enough entity volume for
      duplicates to actually appear
- [x] Test via command line / script — no UI needed yet
- [x] `test_mcp_tools.py` — mocked DB clients, no real Neo4j/Qdrant required
- [x] `test_entity_resolution.py`

## Phase 4 — Flutter chat screen ✅ done
- [x] `features/chat` — chat_repository, chat_view_model, chat_screen
- [x] Wired to the now-working backend from Phase 3
- [x] `chat_view_model_test.dart`

## Phase 5 — Control panel ✅ done
- [x] `features/control_panel` — view graph/vector contents, trigger ingestion manually
- [x] `graph_analytics.py` — Neo4j Graph Data Science (community detection, link
      prediction) for surfacing non-obvious connections in the graph
- [x] Lower priority than chat — admin convenience, not core value
- [x] Good candidate for `good first issue` labels once open to contributors

## Phase 6 — Hardening ✅ done
- [x] CI running lint (`ruff`, `dart analyze`) + tests on every PR
- [x] `pip-audit` / `npm audit` dependency check
- [x] README polish — setup instructions, screenshot/gif of chat working
- [x] `CONTRIBUTING.md` filled in with real dev-environment setup steps

## Phase 7 — Multi-Tenant Architecture ✅ done
- [x] Implement multi-tenancy in Qdrant (payload filtering) and Neo4j (tenant_id property)
- [x] API Gateway middleware to extract tenant IDs
- [x] Update retrieval to only search within tenant bounds

## Phase 8 — Real Data Ingestion & Infrastructure Hardening ✅ done
- [x] Arbitrary document ingestion (API and Flutter UI updates)
- [x] Dockerize FastAPI backend for 1-click self-hosting
- [x] Clean up CI and documentation

## Phase 9 — Sovereign Pure MCP Architecture ✅ done
- [x] Standardize ingestion pipeline (Note: LLM extraction remains coupled to Gemini API)
- [x] Replace `RapidFuzz` with `paraphrase-multilingual-MiniLM-L12-v2` local semantic embeddings
- [x] Expose 6 refined MCP tools: `insert_graph_nodes`, `insert_vectors`, `query_graph`, `search_vectors`, `merge_rank`, and `get_graph_schema`

## Phase 10 — Cloud Run & SSE Authentication ✅ done
- [x] Refactor `server.py` from `stdio` to `SseServerTransport` (FastAPI)
- [x] Add JWT Bearer token validation middleware to FastAPI
- [x] Extract `tenant_id` securely from the JWT payload
- [x] Hardened API Gateway (Rate limiting, MIME magic bytes, Docling ingestion, Stripe Webhooks)
- [x] Ready for deployment to Google Cloud Run for zero-cost scaling

## Phase 11 — Premium Flutter UI Redesign ✅ done
- [x] Overhaul Flutter app based on `veraxi_control_ui.svg`
- [x] Implement glassmorphism, modern typography (Inter), and dynamic color palettes
- [x] Add micro-animations to chat interactions and node exploration

## Phase 12 — True Sovereign LLM Decoupling ✅ done
- [x] Migrate `google.genai` dependencies to `openai` Python package in `extract.py` and `llm_loop.py`
- [x] Support local Ollama/vLLM endpoints for 100% offline sovereign ingestion

## Phase 13 — Enterprise Groundedness Evaluation ✅ done
- [x] Integrate LLM-as-a-judge logic in `backend/evaluation/grounding.py`
- [x] Expose `mcp_evaluate_grounding` tool in MCP Server
- [x] Add optional `calculate_grounding` flag to `/api/chat` endpoint

## Phase 14 — Corrective Retrieval Augmented Generation (CRAG) ✅ done
- [x] Add Retrieval Evaluator to intercept context before generation
- [x] Implement conditional logic (Correct, Incorrect, Ambiguous)
- [x] Build Fallback mechanisms (e.g. Web Search integration)
- [x] Consider integrating LangGraph for agentic orchestration

## Phase 15 — Chat UI Backend Integration ✅ done
- [x] Wire the premium Flutter UI to the full LangGraph Chat loop
- [x] Stabilize the `/api/chat` SSE stream for real-time frontend consumption
- [x] End-to-end testing of the chat feature

## Phase 16 — Accuracy layers: compiler-grade code intelligence ✅ done
Scoped in ADR-0007 (`docs/adr/0007-compiler-grade-code-intelligence.md`) as
explicit post-Phase-15 accuracy work during v1.0 polish — not silent scope
growth. Baseline fixture: `backend/evaluation/code_accuracy.py`
(call-edge precision 0.7333 / recall 0.6111 before Phase 1).
- [x] Phase 0 — ADR-0007 + baseline eval fixture with measured precision/recall
- [x] Phase 1 — Alias fix: assignment aliases + transitive `__init__` re-export resolution in `ingestion/code_graph.py`, with collision tests
- [x] Phase 2 — Linters as claims (WP3): ruff/mypy promoted to runtime dependencies (approved 2026-11-25); `ingestion/lint_findings.py` feeds the SARIF path behind `LINT_FINDINGS_ENABLED` (default off); de-dupe pure function built, wiring waits on structured review comments (WP5)
- [x] Phase 3 — SCIP spike (Python only, timeboxed): **GO** against the preset criteria in ADR-0007 (builds 4/4 real projects; exactly 5 SCIP-only correct edges on constructed hard cases; ~52 s for the backend). Spike also found the shipped SCIP parser rejects real `scip print --json` output (camelCase keys) — Phase 4 must fix that first
- [x] Phase 4 — Productionize SCIP generation (local runner / CI only): real-output parser fix (camelCase), `veraxi xray index --generate-scip`, SCIP-wins replacement scoped to covered files in the SCIP partition, `resolution` provenance on code nodes, `impact_analysis` confidence surfacing. Security benchmark unchanged (5/6 in the VM, tree-sitter env failure pre-existing; 6/6 expected in a correct environment)
- [x] Phase 5 — Dart + live LSP — ADR-0008 (`docs/adr/0008-dart-code-intelligence.md`) & ADR-0009 (`docs/adr/0009-live-lsp-runner-sidecar.md`): 5A baseline (`0.0000` recall), 5B dual spike (`scip_dart` 0.9565 recall / 89.75 s on `app/`), 5D `scip_dart` CLI + `tree-sitter-dart` fallback (`0.8421` precision / `0.6957` recall) + CI regression gate (`backend/tests/test_dart_code_accuracy.py`) + `LspSidecarManager` in `runner/veraxi_runner/lsp_sidecar.py`

---

**Currently here:** Phases 0–16 are complete. We are in final v1.0.0 release polish and hardening.
