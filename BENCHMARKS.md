# Benchmarks

Every number Veraxi publishes lives here, with its fixture, its method,
and its caveats. If a number is not on this page, it is not a claim we
make. If a result is weak or incomplete, it is recorded as such —
a benchmark you cannot reproduce is marketing, and this project exists
because its author did not want to take an AI's word for anything.

## 1. Code-graph accuracy fixture (CALLS edges)

**What it measures:** whether the code graph's `CALLS` edges are right —
the property `impact_analysis` and the Security workbench's
reachability verdicts stand on. A wrong "not reachable" is the
dangerous direction, so precision *and* recall are both reported.

**Fixture:** `backend/evaluation/code_accuracy.py` — 16 tricky Python
cases, 18 expected `CALLS` edges, measured through the real
`parse_repo` extraction (not a mock). Record:
`backend/evaluation/code_accuracy_baseline.md`; design record:
`docs/adr/0007-compiler-grade-code-intelligence.md`.

| Resolver | Precision | Recall | Notes |
| --- | --- | --- | --- |
| AST, Phase 0 baseline (2026-11-25) | 0.7333 (TP 11, FP 4) | 0.6111 (FN 7) | Misses: assignment aliases ×3; `__init__` re-exports produced FP+FN pairs |
| AST, after Phase 1 alias fix (2026-11-25) | 1.0000 (TP 18, FP 0) | 1.0000 (FN 0) | All 16 cases pass |
| SCIP (scip-python 0.6.8), same fixture | — | 14 / 18 edges | Misses all three assignment-alias cases and the assignment re-export |

On six constructed harder patterns (inherited-method dispatch,
`import pkg.sub` chains, instance-method calls, cross-file classmethod,
dict-dispatch): **AST 0/6, SCIP 5/6**. The two resolvers are
complementary, which is why both are kept and why edges carry
provenance (`graph_source`) instead of a bare true/false.

**Why this fixture exists:** in dogfooding against veraxi-ymmp,
CodeRabbit was 96.6% precise on a change where Veraxi's graph recalled
**0 of 28** callers of `build_video_item` / `_build_video_item`
(module-level assignment alias + `__init__` re-export). That miss is
the fixture's origin; it is recorded in ADR-0007, not hidden.

**Reproduce:**
```bash
cd backend && .venv/bin/pytest tests/test_code_accuracy_eval.py
```

## 2. SCIP indexer measurements (spike, 2026-11-25)

Measured while evaluating scip-python as an ingestion source
(ADR-0007). Indexer always invoked with `--project-version`.

| Target | Build | Time | Peak RSS | Index size |
| --- | --- | --- | --- | --- |
| Veraxi backend (311 files) | OK | 51.9 s | ~1.09 GB | 9.0 MB |
| itsdangerous (external) | OK | 4.9 s | ~290 MB | 394 KB |
| markupsafe (external, C extension) | OK | 8.5 s | ~290 MB | 144 KB |
| Constructed hard-cases project | OK | 3.7 s | — | — |
| Fixture cases (16 micro-projects) | 16/16 OK | 2–5 s each | — | — |

Caveat: single-machine spike numbers from the ADR, kept for the
decision record — not a performance claim about current ingestion.

## 3. Retrieval / RAG evaluation — Colab T4 baseline (2,062 cases, 2026-11-28)

**Infrastructure (in `backend/evaluation/`):**

- A 150-question deterministic pipeline (`run_deterministic_suite.sh`)
  scored by token-overlap F1 (ROUGE-1 style), so it needs no
  LLM-as-a-judge API calls.
- A 2,062-question full pipeline (`run_full_suite.sh`) and a DeepEval
  benchmark (`benchmark_rag.py`) comparing vector-only RAG against
  Hybrid GraphRAG on a medical test corpus.
- Retrieval ablation tooling (`ablation.py`, `code_ablation.py`)
  reporting per-query-type recall@k and hit-rate.

**Published run (2026-11-28T19:52:10Z, `feat/colab-moe-rag-eval`):**
- **Corpus & fixture:** `graphrag_bench` medical corpus (`2,062` cases, `top_k=5`)
- **Hardware & models:** Google Colab **Tesla T4 16GB** (`T4-16GB-Fallback` profile — L4/A100 had no capacity at run time)
- **Extractor / Generator / Judge:** `Qwen/Qwen2.5-7B-Instruct-AWQ` (`FAST_EXTRACTION=False`, `--judge-mode both`)
- **Caveat:** Both graph entity extraction and answer generation/judging ran on the 7B 4-bit fallback model rather than the 30B MoE profile (`Qwen3-30B-A3B` + `gpt-oss-20b`), so graph edge quality and reasoning reflect the 7B ceiling. (`backend/evaluation/results.json` remains an older partial 1/150 local run and is not a published result.)

### Overall (`2,062` cases)

| Strategy | Cases | Recall@K | MRR | Hit Rate | F1 | Grounding | Correctness | Faithfulness | Relevancy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `vector_only` | 2062 | 0.7457 | 0.7450 | 0.9282 | 0.4779 | 0.6944 | 0.4138 | 0.8298 | 0.9007 |
| `hybrid_with_graph` | 2062 | 0.7475 | 0.7438 | 0.9268 | 0.4789 | 0.6967 | 0.4152 | 0.8292 | 0.8980 |

### Per Question Type

**`Complex Reasoning` (`509` cases)**
| Strategy | Recall@K | MRR | Hit Rate | F1 | Grounding | Correctness | Faithfulness | Relevancy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `vector_only` | 0.7438 | 0.7458 | 0.9332 | 0.3938 | 0.6280 | 0.4163 | 0.8240 | 0.9089 |
| `hybrid_with_graph` | 0.7436 | 0.7517 | 0.9332 | 0.3918 | 0.6261 | 0.4365 | 0.8329 | 0.9171 |

**`Contextual Summarize` (`289` cases)**
| Strategy | Recall@K | MRR | Hit Rate | F1 | Grounding | Correctness | Faithfulness | Relevancy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `vector_only` | 0.6044 | 0.7702 | 0.9239 | 0.3746 | 0.6407 | 0.3391 | 0.8557 | 0.8624 |
| `hybrid_with_graph` | 0.6023 | 0.7593 | 0.9170 | 0.3724 | 0.6427 | 0.3256 | 0.8472 | 0.8284 |

**`Creative Generation` (`166` cases)**
| Strategy | Recall@K | MRR | Hit Rate | F1 | Grounding | Correctness | Faithfulness | Relevancy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `vector_only` | 0.2224 | 0.7294 | 0.9578 | 0.3509 | 0.4085 | 0.6620 | 0.9018 | 0.9398 |
| `hybrid_with_graph` | 0.2221 | 0.7239 | 0.9578 | 0.3515 | 0.4195 | 0.6440 | 0.9274 | 0.9419 |

**`Fact Retrieval` (`1,098` cases)**
| Strategy | Recall@K | MRR | Hit Rate | F1 | Grounding | Correctness | Faithfulness | Relevancy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `vector_only` | 0.8629 | 0.7403 | 0.9226 | 0.5633 | 0.7825 | 0.3948 | 0.8151 | 0.9024 |
| `hybrid_with_graph` | 0.8671 | 0.7389 | 0.9217 | 0.5666 | 0.7855 | 0.3943 | 0.8083 | 0.9025 |

**Reproduce:**
```bash
bash backend/evaluation/run_deterministic_suite.sh
PYTHONPATH=. python -m backend.evaluation.benchmark_rag   # full DeepEval suite
```

## 4. End-to-End Code Retrieval & Token Efficiency (`code_e2e_benchmark.py`)

Measured offline across **10 multi-file architectural/debugging tasks** on this repository (`260` indexed non-test Python files) using `backend/.venv/bin/python -m backend.evaluation.code_e2e_benchmark`:

| Strategy | Recall@5 | Symbol Correctness | Avg Latency (ms) | Avg Context Tokens |
| --- | ---: | ---: | ---: | ---: |
| `grep_only` (regex scan + full-file read) | 0.8000 | 1.0000 | 9.25 | 17,146 |
| `vector_ast_chunks` (AST-chunked + identifier-split BM25) | 1.0000 | 1.0000 | 19.95 | 1,213 |
| `veraxi_full_stack` (`parse_repo` graph + AST chunks via RRF) | 1.0000 | 1.0000 | 24.87 | 812 |

- **Token efficiency:** AST-boundary chunking + graph-guided RRF lookup reduces average context tokens from **17,146** (`grep_only`) to **812** (`veraxi_full_stack`, ~21.1× reduction).
- **Offline code-graph ablation (`veraxi_code_dataset.json`, 24 cases, `k=5`, TF-IDF dense backend via `run_typed_ablation.py`):**
  - `vector_only`: Recall@5 `0.378`, Hit rate `0.625`
  - `hybrid_no_graph`: Recall@5 `0.639`, Hit rate `0.958`
  - `hybrid_with_graph`: Recall@5 `0.747`, Hit rate `0.958` (`lookup` `1.000`, `multi_hop` `0.677`, `global` `0.562`)
  - `hybrid_with_graph_rerank`: Recall@5 `0.823`, Hit rate `0.958` (`lookup` `1.000`, `multi_hop` `0.771`, `global` `0.698`)
- **TypeScript / JavaScript fixture (`ts_code_accuracy.py`):** 13 cases (relative imports, `index.ts` barrel re-exports, `export { a as b }`, `tsconfig.json` path aliases, arrow functions, `this.` / `new Class()` calls, inheritance, same-name collisions, dynamic negative control) — `1.0000` precision, `1.0000` recall.
- **Dart fixture (`dart_code_accuracy.py`, 17 cases):** `tree-sitter-dart` fallback (`#255`) — `0.8421` precision (`TP 16, FP 3`), `0.6957` recall (`FN 7`), up from `0.0000` baseline (`#253`); `scip_dart` (`ADR-0008` spike) — `0.9565` recall (`22/23`, `0` wrong-target calls).
- **Go cross-file fixture (`test_ts_go_code_graph.py`):** 4/4 cross-package, same-package cross-file, receiver-method, and struct-instantiation call assertions pass (`3/3` in `test_ts_go_code_graph.py`).
- **Live Neo4j SCIP smoke test (2026-11-29):**
  - Initial unindexed run (`scip-python`, `448` files, `31 MB` JSON): `8,236` nodes and `23,860` edges written to live `veraxi-neo4j-1` with `resolution="scip"` in `1,592.31 s` — which uncovered an unlabeled `MATCH (a {code_key: ...})` scan in `upsert_structural_edges_batch` and trailing `()`/`:` in `scip-python` `displayName`s.
  - After adding per-label `code_key` indexes + labeled edge batching (`graph_write.py` / `code_graph.py`) and normalizing `symbol_display_name` (`scip_ingest.py`): `scip-python` on `backend/retrieval` (`409` nodes, `882` edges) wrote to live `veraxi-neo4j-1` in **`0.80 s`**, and live `symbol_lookup` + `impact_analysis` returned `resolution="scip"`, `confidence="high"`, and `REFERENCES` callers (`0` nodes remaining after cleanup).

**Reproduce:**
```bash
backend/.venv/bin/python -m backend.evaluation.code_e2e_benchmark
backend/.venv/bin/python -m backend.evaluation.run_typed_ablation --dataset backend/evaluation/veraxi_code_dataset.json --repo-root . --dense-backend tfidf --k 5
backend/.venv/bin/python -m backend.evaluation.ts_code_accuracy
backend/.venv/bin/pytest backend/tests/test_ts_go_code_graph.py backend/tests/test_code_e2e_benchmark.py
```

## What we do not claim

- No retrieval-quality percentage until a complete, un-rate-limited
  run is recorded as described above.
- No latency claims beyond the measured tables on this page.
- Fixture results (§1) are exactly that — a 16-case fixture. They
  prove the resolver handles those patterns; they do not prove
  accuracy on arbitrary codebases, and the hard-pattern row shows
  where the AST resolver still scores 0.
