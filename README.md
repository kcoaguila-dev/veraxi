# Veraxi

[![Backend CI](https://github.com/kcoaguila-dev/veraxi/actions/workflows/backend-ci.yml/badge.svg)](https://github.com/kcoaguila-dev/veraxi/actions/workflows/backend-ci.yml)
[![Frontend CI](https://github.com/kcoaguila-dev/veraxi/actions/workflows/frontend-ci.yml/badge.svg)](https://github.com/kcoaguila-dev/veraxi/actions/workflows/frontend-ci.yml)
[![CodeQL](https://github.com/kcoaguila-dev/veraxi/actions/workflows/codeql.yml/badge.svg)](https://github.com/kcoaguila-dev/veraxi/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**Sovereign, deterministic code intelligence and vulnerability reachability** — built on compiler-grade **SCIP + AST/Tree-sitter code graphs** (Neo4j), **hybrid code-chunk retrieval** (Qdrant dense + identifier-split BM25), and **live LSP sidecar** (`veraxi-runner`), exposed over **MCP**, the **`vx` CLI**, and a **Flutter** workbench.

### Why Veraxi? (Measured, Not Marketing)

Agentic `grep` burns 15k–85k tokens per multi-file question and cannot prove transitive callers or CVE reachability. Meanwhile, our own 2,062-case prose GraphRAG benchmark showed almost no lift over vector search (`0.7475` vs `0.7457` Recall@K) — so we focused the graph where it actually pays off: **deterministic code and security graphs**:

| Benchmark | Result | Details |
| --- | --- | --- |
| **Token efficiency vs `grep`** (`code_e2e_benchmark.py`, 10 tasks) | **812** vs **17,146** avg tokens (**~21.1×** reduction) | `1.0000` Recall@5, `1.0000` symbol correctness |
| **Code-graph ablation** (`veraxi_code_dataset.json`, 24 cases) | `0.378` (`vector_only`) → **`0.747`** (`+graph`) → **`0.823`** (`+rerank`) | `multi_hop`: `0.292` → `0.771`; `global`: `0.219` → `0.698` |
| **Resolution provenance** (ADR-0007 / ADR-0008) | `resolution="scip"` (`high` confidence) vs `heuristic` (`low`) | Never silently treats a heuristic miss as "not reachable" |

Full tables, fixtures, and negative results live in **[BENCHMARKS.md](BENCHMARKS.md)**.

## 🌐 Live Demo & Endpoints
- **Frontend (Flutter Web):** [https://veraxi.me](https://veraxi.me)
- **Backend API (FastAPI):** Self-Hosted Docker + Caddy (`https://api.veraxi.me`)
- **Interactive Documentation:** `http://localhost:8000/docs`

![Veraxi UI](docs/images/demo.png)

## ⚡ 3-Minute MCP & CLI Onboarding

Connect Veraxi's deterministic code graph directly to **Claude Code, Cursor, or Antigravity** (or run standalone via `vx`):

```bash
# 1. Install the zero-dependency vx CLI
curl -fsSL https://raw.githubusercontent.com/kcoaguila-dev/veraxi/main/install.sh | bash

# 2. Index a repository (zero-Docker --offline mode, or --generate-scip for Neo4j)
vx xray index /path/to/repo --offline
vx xray impact merge_rank --offline

# Or with hosted / self-hosted Docker + compiler-grade SCIP:
vx xray index /path/to/repo --generate-scip
vx xray impact merge_rank
vx vuln report /path/to/repo --reachability

# 4. Inspect MCP endpoint & wire into your coding agent
vx doctor
```

**Editions & Pricing (Predictable, No Per-PR Seat Traps):**
- **Community / Self-Hosted (MIT, Free, BYOK):** Full Docker stack (`make up`), `vx` CLI, MCP server (`/mcp` / `/sse`), SCIP + AST code graphs, and local Ollama/vLLM or your own API keys.
- **Team / Pro (Hosted or Self-Hosted License):** Flat team/repo tier with managed GitHub App read-only sync ([ADR-0006](docs/adr/0006-github-app-selected-repos-integration.md)), shared multi-tenant workspaces, and team security reachability triage.
- **Enterprise / Sovereign (Custom):** Air-gapped deployment, SSO/RBAC, audit logs, and SBOM/provenance compliance.

## 🛠 Quickstart (Self-Hosted Docker)

You can run the entire storage stack locally for free via Docker and connect to free cloud LLM models (Gemini, Groq) or local models (Ollama).

### 1. One-Command Setup
```bash
git clone https://github.com/kcoaguila-dev/veraxi.git
cd veraxi

# Copies .env templates and installs venv + pre-commit
make setup

# Starts Neo4j, Qdrant, Redis, and SearXNG with healthy startup probes
make up

# Seeds local Neo4j & Qdrant with synthetic multi-hop test data (0 API keys needed)
make seed
```

### 2. Resource Usage & Low-RAM Tuning
By default, the local Neo4j Docker container is constrained to prevent the JVM from consuming all available host RAM:
- `NEO4J_HEAP` (default `512m`)
- `NEO4J_PAGECACHE` (default `256m`)

Users on budget hardware can adjust these values in `docker-compose.yml` or via environment variables before running `make up`. To find the optimal memory settings for your specific machine, you can run:
```bash
docker run --rm neo4j:5 neo4j-admin server memory-recommendation --memory=<RAM> --docker
```

**BYOD Cloud Instances:** For a near-zero local RAM footprint, you can point `NEO4J_URI` to a free Neo4j AuraDB instance and `QDRANT_URL` to a free Qdrant Cloud instance. Set these environment variables before starting the backend, and local databases won't be necessary.

### 3. Service Dashboards
Once `make up` completes:
- **FastAPI OpenAPI Swagger:** [http://localhost:8000/docs](http://localhost:8000/docs)
- **Neo4j Browser UI:** [http://localhost:7474](http://localhost:7474) *(user: `neo4j`, pass: `changeme_local_password`)*
- **Qdrant Dashboard:** [http://localhost:6333/dashboard](http://localhost:6333/dashboard)
- **SearXNG Search Engine:** [http://localhost:8080](http://localhost:8080)

### 4. Run the Backend & Frontend
```bash
# Start backend natively with hot-reload
make run-backend

# In a separate terminal, launch the Flutter desktop client (Linux/macOS/Windows)
cd app
flutter run -d linux
```

---


## Why Hybrid GraphRAG? (The Architectural Tradeoff)

Standard Vector RAG retrieves text chunks based solely on mathematical proximity (cosine similarity). This frequently collapses on multi-hop questions where synthesizing truth requires connecting facts across non-adjacent documents—the "Similarity Trap", where distracting chunks outscore the actual truth.

**Hybrid GraphRAG** addresses this by extracting and traversing hard relational edges alongside vector similarity:
```
[Elena Rostova] ──(FOUNDED)──▶ [Acme AI] ──(ACQUIRED_BY)──▶ [GlobalTech] ──(DEPLOYS)──▶ [Veraxi]
```

By querying deterministic graph edges and semantic vector embeddings simultaneously, the LLM retrieves the exact isolated facts required to resolve multi-hop queries — each with its provenance attached, so a claim can be checked instead of trusted.

### 🏛️ Architecture Layers: Core Engine vs. Creator Studio
Veraxi is intentionally decoupled into two distinct architectural layers:
1. **Core Hybrid GraphRAG Engine & MCP Server:** The high-performance database retrieval foundation (Neo4j + Qdrant dense/sparse + RRF, Just-In-Time graph weaving, and stateless MCP tools).
2. **Creator & Research Studio (Flutter Client + Optional Media Tools):** NotebookLM-style voice synthesis (Fish Audio, GPT-SoVITS, native OS TTS) and NLE timeline exports (`.otio` / `.fcpxml`). Researchers and content creators can turn multi-hop investigations and multi-agent debates directly into narrated audio and DaVinci Resolve or Final Cut Pro editing timelines. Core engine users can run without media dependencies.

---

## ⚡ Just-In-Time (Lazy) GraphRAG Architecture

Traditional GraphRAG pipelines (such as Microsoft GraphRAG) extract every noun and relation upfront using expensive LLM calls, creating cost traps ($50–$200 per book) and producing dense "hairballs" of noisy sentence-level co-occurrences (`MENTIONED_WITH`, `WORKS_FOR`).

Veraxi eliminates this with a **Two-Tier Just-In-Time Pipeline**:

1. **Tier 1 — Base Ingestion & Cross-Document Linking (CPU-Optimized, Free):**
   * Raw text (PDFs, Markdown, text files) is chunked and indexed into Qdrant using dual embeddings: **MiniLM (dense semantics)** and **BM25 (lexical keywords)** by default — the sparse model is configurable, and SPLADE can be selected via `SPARSE_EMBEDDING_MODEL_NAME`.
   * Lightweight entity anchors are resolved across documents using **acronym and suffix normalization** (e.g., matching "WHO" ↔ "World Health Organization", "Apple Inc." ↔ "Apple").
   * Multi-document provenance is maintained with **bidirectional UUID links** (`qdrant_point_ids` list ↔ `neo4j_node_ids`).
   * Ingestion runs at **under 2 minutes per 500-page book** on pure CPU with 0 GPU VRAM.

2. **Tier 2 — On-Demand Causal Graph Weaving (Just-In-Time):**
   * When an agent researches a topic or complex multi-hop question, seed chunks are retrieved via `mcp_build_lazy_dossier`.
   * The model extracts high-precision, verified **causal relationships** and commits them via `mcp_insert_graph_nodes`.
   * The knowledge graph grows organically into a curated knowledge base without upfront API bills.

---

## 🤖 Dual Execution Modes: Fast vs. Deep Research

Veraxi separates high-throughput conversational chat from deep investigative research:

1. **Fast Mode (Standard Chat):**
   * Powered by a single chat model loop with sub-second to 2s streaming via SSE.
   * Answers general, conversational, and direct questions with minimal latency and minimal token consumption.
   * Invokes internal tools (`mcp_search_vectors`, `mcp_query_graph`) only when context is required.

2. **Deep Research Mode (Multi-Agent Swarm):**
   * Powered by a specialized LangGraph state machine (`mcp_agentic_debate`).
   * Dispatches concurrent specialist subagents:
     * **Vector Specialist:** Dual dense + sparse retrieval from Qdrant.
     * **Graph Specialist:** Entity relationship and multi-hop graph traversal from Neo4j.
     * **Web Specialist:** Live web search and ephemeral web indexing.
   * **Synthesizer & Writer:** Fuses multi-modal context into structured reports with strict inline bracketed citations (`[Vector Source X]`, `[Graph Relation X]`, `[Web Source X]`).
   * **Skeptic Node:** An adversarial judge evaluating mathematical claim grounding (`mcp_evaluate_grounding`). Ungrounded claims trigger an iterative revision loop back to the Writer (up to 3 rounds).

---

## 🧰 Developer CLI (`vx`)

Veraxi includes a dedicated, zero-dependency developer CLI (`vx`) for terminal knowledge retrieval and agent alignment:

| Command | Purpose |
| :--- | :--- |
| `vx chat` | Interactive terminal knowledge assistant with slash shortcuts (`/web`, `/fetch`, `/trace`, `/stats`, `/models`). |
| `vx config` | Inspect, set, or unset configuration values (`api_url`, `api_key`, `model`) with safe secret masking and `--json` support. |
| `vx models` | Discover supported multi-provider models (OpenAI, Anthropic, Gemini, Groq, DeepSeek, Ollama), verify API key readiness, and switch default model. |
| `vx doctor` | Inspects system environment (Android Termux, Linux, macOS), MCP endpoint reachability, and client configs (Claude Code, Cursor, Cline). |
| `vx web search "<q>"` | Zero-dependency live web search via DuckDuckGo (CLI & `--json`). |
| `vx web fetch <url>` | Clean Markdown/text webpage extraction for AI agents and Termux. |
| `vx trace "<entity>"` | Traces multi-hop causal paths in the terminal across Neo4j nodes. |
| `vx stats` | Displays live counts of nodes, vectors, and relationships for the current tenant. |
| `vx xray index <repo>` | Indexes a repository into Neo4j (`Tree-sitter` for Go/Rust/Java/JS/TS/Dart + Python `ast`). |
| `vx xray symbol <name>` / `impact <sym>` | Looks up code symbols and runs transitive `CALLS`/`IMPORTS` blast-radius analysis. |
| `vx vuln sync` / `attack-sync` | Syncs NVD + CISA KEV + FIRST EPSS or MITRE ATT&CK (STIX 2.1) into Neo4j & Qdrant. |
| `vx vuln report [repo] [--sbom FILE] [--reachability]` | Checks dependencies or CycloneDX/SPDX SBOMs against CVEs (KEV + EPSS + code reachability). |
| `vx vuln sarif <file>` / `recon <file>` | Uploads SARIF 2.1.0 (`codeFlows` taint paths) or Nuclei JSON/JSONL recon findings. |
| `vx rules sync` | Synchronizes active architectural constraints to `CLAUDE.md`, `.cursorrules`, and `.clinerules`. |
| `vx review` | 1-Command Git diff auditor and CI architectural rule enforcer. |

### 🛠 Makefile Developer Shortcuts

| Target | Purpose |
| :--- | :--- |
| `make install-cli` | Installs the lightweight `vx` developer CLI globally. |
| `make seed` | Populates local Neo4j and Qdrant with interrelated multi-hop seed data in 3 seconds. |
| `make inspect-mcp` | Launches the interactive `@modelcontextprotocol/inspector` against the `/sse` endpoint. |
| `make lint` / `make format` | Runs unified linters (`ruff` and `flutter analyze`) across both codebases. |

### ⚡ 1-Line Universal Installer

Install `vx` on Linux, macOS, or Android (Termux) with zero hassle:

```bash
curl -fsSL https://raw.githubusercontent.com/kcoaguila-dev/veraxi/main/install.sh | bash
```

### 📱 Android (Termux) Support

The `vx` CLI is architected using **100% Pure Python standard library** (0 C-extensions, 0 compiled Rust wheels, 0 glibc dependencies). Unlike heavy AI packages that fail to build on Android's `bionic` C runtime, `vx` installs in under 3 seconds on Termux and runs natively on ARM64/aarch64:

```bash
# In Termux on Android:
pkg update && pkg install -y python git
curl -fsSL https://raw.githubusercontent.com/kcoaguila-dev/veraxi/main/install.sh | bash

# Run diagnostics and start chatting with your knowledge base from mobile:
vx doctor
vx chat
```

*(Optional) Run `pkg install termux-api` to enable mobile clipboard integration (`termux-clipboard-set`).*

---

## 🛠 Core Model Context Protocol (MCP) Tools

Veraxi exposes its engine over **Streamable HTTP (`POST /mcp`, recommended)** and legacy SSE (`/sse`):

### MCP tool profiles
The exact set of tools exposed via MCP depends on the `VERAXI_MCP_PROFILE` environment variable (defaults to `agent`):
- `code` *(recommended for Claude Code / Cursor)*: Exposes **7** focused code-intelligence & reachability tools (`mcp_code_overview`, `mcp_code_symbol`, `mcp_code_impact`, `mcp_code_list_files`, `mcp_code_read_file`, `mcp_vuln_report`, `mcp_merge_rank`) to minimize context bloat when stacked with other MCP servers.
- `agent`: The default profile. Exposes **16** tools combining research, grounding, and code/vuln tools.
- `admin` (or `all`): Exposes all available tools (including raw `mcp_web_search`, CRUD, and ingestion tools).

| Tool | Purpose |
| :--- | :--- |
| `mcp_merge_rank` | **[DEFAULT - Fast (<100ms)]** Primary hybrid GraphRAG search: Qdrant dense + sparse vectors combined with Neo4j multi-hop traversals via Reciprocal Rank Fusion (RRF). Entity name is optional. |
| `mcp_search_vectors` | **[FAST - Vector Only (<50ms)]** Semantic vector search over document chunks. Ideal for fast text similarity retrieval without graph traversals. |
| `mcp_query_graph` | **[FAST - Graph Only (<50ms)]** Multi-hop causal relationship and entity path traversal in Neo4j from a known entity. |
| `mcp_agentic_debate` | **[HEAVY - Long Running (15-30s)]** High-accuracy GraphRAG research debate. Dispatches Vector, Knowledge Graph, and Web specialists with strict citations and an adversarial Skeptic verification loop. |
| `mcp_ephemeral_web_rag` | **[DEEP WEB CRAWL & RAG - Moderate (3-8s)]** Full-page web crawler and temporary GraphRAG indexer. Reads full contents of URLs into an ephemeral sandboxed graph and vector space for structured RAG. |
| `mcp_build_lazy_dossier` | Retrieves ground-truth excerpts via Hybrid Search (Dense + Sparse) fused with Neo4j entity anchors, returning a structured analytical dossier. |
| `mcp_insert_graph_nodes` | Upserts/merges structured causal entities and rich relations into Neo4j, preserving Qdrant vector links without duplicates. |
| `mcp_purge_noisy_relationships` | Purges uncurated co-occurrence edges from Neo4j for a tenant while keeping all entity nodes and vector links intact. |
| `mcp_get_database_stats` | Live counts of nodes, vectors, and relationships for the current tenant. |
| `mcp_code_symbol` / `mcp_code_impact` / `mcp_code_overview` | Repo X-Ray symbol lookup, transitive `CALLS`/`IMPORTS` impact analysis, and graph counts. |
| `mcp_vuln_report` | Fail-closed dependency/SBOM CVE matching (NVD + OSV + KEV + EPSS) with optional `include_reachability` code-graph cross-referencing. |
| `mcp_export_data` | Exports structured timelines and research into CSV, OpenTimelineIO (`.otio`), or Final Cut Pro XML (`.fcpxml`). |

---

## 🛡️ Cybersecurity, AppSec & White-Hat Intelligence

Veraxi’s Hybrid GraphRAG engine extends into **AppSec, DevSecOps, and white-box pentesting** while remaining 100% local and NDA-safe:

* **Multi-Language Code Graph (`Tree-sitter` + Python `ast`):** Parses Python, Go, Rust, Java, JS/TS/TSX, and Dart into `CodeFile`, `CodeModule`, `Class`, and `Function` nodes (`IMPORTS`, `CALLS`, `DEFINES`, `INHERITS`).
* **Exploit-Focused Vulnerability Triage:** Combines **NVD 2.0**, **OSV.dev**, **CISA KEV**, and **FIRST EPSS** with fail-closed version matching, sorted by `matched` → `KEV` → `EPSS`, plus optional code-graph reachability (`include_reachability=True`).
* **Language-Agnostic SBOM & Lockfile Ingestion:** Parses **CycloneDX** and **SPDX** JSON SBOMs (`purl` across 13+ ecosystems) alongside `pyproject.toml`, `uv.lock`, `package.json`, `package-lock.json`, and `pubspec.yaml` (`POST /api/v1/vuln/report`).
* **SAST & Taint Dataflows (SARIF 2.1.0):** Ingests Semgrep, Opengrep, Trivy, and CodeQL SARIF—including `codeFlows` source-to-sink taint paths—into Neo4j (`:SecurityFinding`) and Qdrant (`POST /api/v1/vuln/sarif`).
* **DAST / Recon & Threat Modeling:** Ingests **Nuclei** JSON/JSONL (`POST /api/v1/vuln/recon`) and **MITRE ATT&CK STIX 2.1** (`POST /api/v1/vuln/attack/sync`), linking `:TargetHost` → `:ReconFinding` → `:CVE`/`:CWE` ← `:AttackTechnique` (`query_graph` + `search_vectors` + `merge_rank`).
* **Shared Public Reference Graph:** Sync NVD and ATT&CK once under `tenant_id="public"`; all tenants query them in Neo4j and Qdrant with zero duplication while private code, SARIF, recon, and documents remain strictly tenant-isolated.

---

## 📚 Batch Document Ingestion & Idempotency

To ingest folders of books, 10-K filings, or research PDFs in bulk using the CPU-optimized pipeline:
```bash
python -m backend.scripts.batch_ingest --dir /path/to/documents --tenant <tenant_id> --fast --chunk-size 600 --chunk-overlap 100
```

### 🛡️ 4-Tier Deduplication & Idempotency Waterfall
Veraxi includes built-in safeguards against document duplicates, repeating boilerplate, and revised editions (e.g. 2nd vs 4th editions):
1. **File-Level SHA-256 Pre-Flight Skip:** Computes a cryptographic hash of each file before extraction. If already indexed for the tenant, Docling extraction is skipped immediately (0 CPU/GPU wasted).
2. **Document Version Replacement (`--replace`):** Pass `--replace` to automatically purge prior chunks for that document from Qdrant and clean up Neo4j references before inserting the new edition.
3. **Deterministic Chunk Hashing (UUIDv5):** Point IDs in Qdrant are generated from `uuid5(tenant_id + source + chunk_text)`. Re-ingesting files overwrites points in-place without generating duplicate vectors.
4. **Retrieval-Time Near-Duplicate Suppression:** `mcp_merge_rank` automatically runs a token-overlap filter on retrieved candidates, dropping near-identical chunks from different editions so the LLM context window is never crowded with redundant copies.

```bash
# Update an existing book or replace a prior edition:
python -m backend.scripts.batch_ingest --dir /path/to/documents --tenant <tenant_id> --replace

# Force re-ingestion regardless of existing file SHA-256 hashes:
python -m backend.scripts.batch_ingest --dir /path/to/documents --tenant <tenant_id> --force
```

See [docs/architecture.md](docs/architecture.md) for a deep dive into the dependency flow and design rules.

---

## 📊 Evaluation & Benchmarks

Published numbers, methodology, and caveats: **[BENCHMARKS.md](BENCHMARKS.md)**. If a number is not there, it is not a claim we make.

Veraxi includes an automated [DeepEval](https://github.com/confident-ai/deepeval) benchmark suite that scores Vector RAG against Hybrid GraphRAG on a medical test corpus (`backend/evaluation/benchmark_rag.py`).

**Evaluation Infrastructure:**
- A 2,062-question pipeline (`run_full_suite.sh`) and a zero-cost deterministic 150-question pipeline (`run_deterministic_suite.sh`) are committed in `backend/evaluation`.
- Deterministic evaluations use stratified sampling and token-overlap (ROUGE-1) to bypass LLM-as-a-judge API costs.
- To execute the full benchmark against live models:
  ```bash
  PYTHONPATH=. python -m backend.evaluation.benchmark_rag
  ```

---

## Limitations & When Not to Use Veraxi

Honest limits, so you can decide quickly:

- **Grounding is detection, not proof.** The Skeptic loop flags claims that the retrieved evidence does not support and forces revision, but a cited answer can still be wrong. Citations are checkable evidence, not a guarantee — that is why they are shown.
- **Retrieval quality is bounded by ingestion quality.** Poorly extracted documents produce weak chunks and weak graph edges, and no ranking fixes that afterwards.
- **If you only need single-document semantic search, plain vector RAG is simpler and cheaper.** Veraxi earns its complexity on multi-hop questions, code intelligence, and security triage, where facts must be connected across sources.
- **The hosted demo is a single-operator deployment.** For production or multi-user use, self-host with your own Neo4j/Qdrant (or the free cloud tiers described in the Quickstart) and your own model keys (BYOK) or local models.

---

## Contributing
See [CONTRIBUTING.md](CONTRIBUTING.md).

## Security
Please do not report vulnerabilities in public issues. See the [security policy](.github/SECURITY.md) for the private disclosure route.

## License
MIT — see [LICENSE](LICENSE).
