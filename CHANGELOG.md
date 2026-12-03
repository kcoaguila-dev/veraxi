# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **README Senior-Grade Pass**: Added CI/CodeQL/license badges, moved the Quickstart into the first screen, and added a "Limitations & When Not to Use Veraxi" section plus a Security section linking the disclosure policy.
- **BENCHMARKS.md**: Published-numbers page for the repo — code-graph accuracy fixture results (Phase 0 baseline vs Phase 1, SCIP comparison, the veraxi-ymmp dogfood miss that motivated the fixture), SCIP indexer spike measurements, and the honest current state of the retrieval eval (the recorded `results.json` run scored only 1 of 150 cases, so its averages are explicitly *not* published as results). Linked from the README's Evaluation section.
- **CITATION.cff**: Citation metadata so GitHub shows "Cite this repository" (the project is a research workbench; FastAPI carries one too).
- **.editorconfig**: Shared editor defaults matching the codebase (4-space Python, 2-space Dart/YAML, tabs for Makefile).
- **Landing Page Redesign**: Replaced the Flutter landing screen with a new design built around a working answer demo. Visitors pick a sample question and select a highlighted phrase to see the passages and path behind it. The page has its own light palette and type (Schibsted Grotesk, Literata, IBM Plex Mono) and no longer follows the app's light/dark toggle. Adds `features/landing/data/demo_samples.dart` and `view_models/landing_demo_view_model.dart`, plus widget and view-model tests.
- **Custom TTS Voices**: Configured a custom GPT-SoVITS TTS voice persona ("Luiz") with reference audio in `backend/tts/voices.json`.
- **Frontend TTS Auto-Recovery**: Added state recovery in the Flutter chat UI (`chat_view_model.dart` and `tts_settings_view_model.dart`) to silently intercept and correct corrupted `default_system` voice IDs when using custom GPT-SoVITS endpoints.
- **Architectural Linting**: Configured `import_lint` in `app/analysis_options.yaml` to strictly enforce clean architecture boundaries (views -> view_models -> data) in the Flutter frontend.
- **Backend Import Boundaries**: Updated `.importlinter` contracts to explicitly prevent the `ingestion` module from calling into the `retrieval` module.
- **Sentry Telemetry Audit**: Automated the injection of `sentry_sdk.capture_exception(e)` across all backend exception handlers to ensure zero swallowed errors.

### Fixed
- **TTS Backend Resilience**: Hardened the `/api/chat/audio` API endpoint to explicitly validate against unconfigured voices and return proper `400 Bad Request` errors.
- **Scratch Files Cleanup**: Purged untracked Python test scripts (`test_audio.py`, `test_redis.py`) and miscellaneous TTS scratch files from the repository root.

### Changed
- **Time-Grouped Sidebar History (Chat & Code)**: Replaced the `×N` duplicate-title collapse badge in the Chat sidebar with time-bucket headers (`Pinned`, `Today`, `Yesterday`, `Previous 7 days`, `Previous 30 days`, `Month Year`, `Older`) and hover tooltips showing the exact activity timestamp. Exposed `updated_at` in `/api/chat/threads` and `LocalChatRepository` so Code mode's compact relative ages (`2m`, `3h`, `2d`) render accurately via a shared `core/utils/thread_time.dart` helper.
- **GitHub Actions SHA Pinning**: All 29 `uses:` references across the 8 workflows are now pinned to full commit SHAs with the version kept as a comment (the uv/Astral pattern; Dependabot's existing `github-actions` entry keeps the pins updated). `aquasecurity/trivy-action` moved from the mutable `@master` branch to the pinned v0.36.0 release. No version upgrades otherwise — where workflows disagree on a version (checkout v4 vs v7, setup-java v3 vs v6, action-gh-release v1 vs v3), each was pinned at the version it already used; aligning those is a separate deliberate change.
- **README Accuracy Fixes**: Corrected the sparse-retrieval description to match `backend/config.py` (BM25 is the shipped default; SPLADE is optional via `SPARSE_EMBEDDING_MODEL_NAME`) and replaced "eliminating hallucinations" claims with the accurate grounding claim (the Skeptic loop makes ungrounded claims detectable and correctable).
- **Pre-commit Ruff Parity**: Bumped `ruff-pre-commit` from v0.3.5 to v0.17.6 so local hooks run the same Ruff version as CI (which moved to 0.17.6 in #224). Previously a contributor's pre-commit and CI were linting with Ruff versions ~2 years apart.
- **Provenance Docstring Accuracy**: `backend/retrieval/provenance.py` described the hybrid search as "sparse SPLADE"; corrected to BM25, the shipped default in `backend/config.py` (same stale-claim class as the README fix).
- **Landing Page Widgets**: Removed the old `HeroSection`, `FeaturesSection`, `CodeSnippetVisualization` and `DevelopmentBanner` widgets, which only the landing screen used. The shared `NavBar` is unchanged and still used by the docs screen.
- **Storage Client Factories**: Replaced 15+ redundant instances of `Neo4jStorageClient` and `QdrantStorageClient` initialization with a unified DRY `from_config()` factory pattern.
- **Connection Pools**: Refactored `chat_repository.dart` and `control_panel_repository.dart` to reuse the centralized `ApiClient` connection pool instead of repeatedly opening new HTTP clients.
- **Riverpod Unification**: Eliminated duplicate state providers in `control_panel_view_model.dart` to maintain a single source of truth.

### Fixed
- **UI Build Tooling**: Upgraded the `app/Dockerfile` Flutter base image to `3.24.0` to resolve SDK version constraints and ensure the self-hosted premium UI builds flawlessly.
- **Missing Imports**: Fixed missing `sentry_sdk` references in `get_stats.py`.

### Added (Previous)
- **Multi-Tenant Architecture**: Implemented Python `contextvars` middleware to strictly isolate Neo4j and Qdrant queries by `tenant_id` at the HTTP connection level.
- **Server-Sent Events (SSE) Transport**: Migrated the Model Context Protocol (MCP) server from local `stdio` to a production-grade SSE HTTP transport layer.
- **MCP Triad Completion**: Exposed `veraxi://stats` and `veraxi://schema` Resources, and the `ingest_knowledge` Prompt directly through the MCP protocol.
- **LLM-as-a-Judge Evaluation**: Integrated the `deepeval` framework with a custom Gemini judge (`custom_gemini_eval.py`) to enforce the RAG Triad (Faithfulness, Precision, Relevancy) in CI/CD.
- **Compliance Automation**: Added `THIRD_PARTY_LICENSES.md` generator logic to track all backend Python and frontend Flutter open-source dependencies.
- **API Documentation**: Auto-generated comprehensive MCP tool schemas and HTTP REST endpoints into `docs/API_REFERENCE.md`.

### Changed
- **Tool Refactoring**: Updated all 13 core GraphRAG tools to dynamically consume `tenant_id` from the asynchronous execution context rather than explicit arguments.
- **Dependencies**: Bumped development dependencies in `pyproject.toml` to support the new evaluation pipeline.

### Security
- **API Gateway Lock-Down**: Enforced Bearer token authentication on the `/sse` stream to physically restrict connected Host AIs to their respective knowledge graphs.

## [0.1.0] - 2026-07-01

### Added
- Initial release of the Veraxi Sovereign Intelligence Substrate.
- Core GraphRAG pipeline (Docling parsing, chunking, embedding).
- Neo4j Knowledge Graph integration.
- Qdrant Vector Database integration.
- Flutter mobile frontend scaffold.
