from mcp.types import Tool

REGISTERED_TOOLS = [
    Tool(
        name="mcp_search_vectors",
        description="[FAST - Vector Only (<50ms)] Semantic vector search over document chunks. Use when searching purely by text similarity without graph relationship traversal.",
        input_schema={
            "type": "object",
            "properties": {
                "query_text": {"type": "string"},
                "limit": {"type": "integer", "default": 10},
                "source_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional document source titles/IDs to restrict search to.",
                },
            },
            "required": ["query_text"],
        },
    ),
    Tool(
        name="mcp_query_graph",
        description="[FAST - Graph Only (<50ms)] Multi-hop relationship traversal from a known entity in Neo4j. Use when exploring entity connections, dependencies, or causal chains.",
        input_schema={
            "type": "object",
            "properties": {
                "entity_name": {"type": "string"},
                "max_hops": {"type": "integer", "default": 2},
                "source_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional document source titles/IDs to scope traversal.",
                },
            },
            "required": ["entity_name"],
        },
    ),
    Tool(
        name="mcp_document_overview",
        description=(
            "Retrieve the full structure, front-matter/title/authors, section outline, "
            "stratified full-span excerpts, and key entities for one or more indexed "
            "Knowledge Hub documents. Use first for whole-book or whole-document summaries."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "source_names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Document source titles or IDs to summarize/outline.",
                },
                "focus": {
                    "type": "string",
                    "description": "Optional part, chapter, or topic to drill into chronologically.",
                },
            },
            "required": ["source_names"],
        },
    ),
    Tool(
        name="mcp_insert_graph_nodes",
        description="Insert structured nodes and relations into the Neo4j Knowledge Graph. The Host AI should extract these from unstructured text first.",
        input_schema={
            "type": "object",
            "properties": {
                "nodes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "type": {"type": "string"},
                            "name": {"type": "string"},
                            "aliases": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Alternative names or acronyms for this entity.",
                            },
                            "properties": {"type": "object"},
                            "qdrant_point_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Corresponding Qdrant vector chunk IDs that reference this entity.",
                            },
                        },
                        "required": ["type", "name"],
                    },
                },
                "relations": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "from_entity": {"type": "string"},
                            "to_entity": {"type": "string"},
                            "type": {"type": "string"},
                        },
                        "required": ["from_entity", "to_entity", "type"],
                    },
                },
            },
            "required": ["nodes", "relations"],
        },
    ),
    Tool(
        name="mcp_insert_vectors",
        description="Generate embeddings and insert text chunks into the Qdrant Vector Database.",
        input_schema={
            "type": "object",
            "properties": {"texts": {"type": "array", "items": {"type": "string"}}},
            "required": ["texts"],
        },
    ),
    Tool(
        name="mcp_merge_rank",
        description="[DEFAULT - Fast (<100ms)] Primary hybrid GraphRAG search tool. Use for 95% of queries, codebase navigation, fact lookup, and general Q&A. Searches vector embeddings and traverses entity relationships in Neo4j.",
        input_schema={
            "type": "object",
            "properties": {
                "query_text": {
                    "type": "string",
                    "description": "Natural language query text for semantic vector search.",
                },
                "entity_name": {
                    "type": "string",
                    "description": "Optional entity name to seed graph traversal. If omitted, seeds from top vector results or runs pure vector retrieval.",
                    "default": "",
                },
                "limit": {"type": "integer", "default": 10},
                "max_hops": {"type": "integer", "default": 2},
                "rerank": {
                    "type": "boolean",
                    "description": "Optional runtime override to enable or disable CPU ONNX cross-encoder reranking on top candidates. If omitted, uses server setting.",
                },
                "vector_weight": {
                    "type": "number",
                    "default": 1.0,
                    "description": "Optional non-negative RRF weight for vector hits.",
                },
                "graph_weight": {
                    "type": "number",
                    "default": 1.0,
                    "description": "Optional non-negative RRF weight for graph hits. Set to 0.0 to disable graph fusion.",
                },
                "source_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional document source titles/IDs to restrict retrieval to.",
                },
            },
            "required": ["query_text"],
        },
    ),
    Tool(
        name="mcp_get_graph_schema",
        description="Retrieves all unique Node Labels and Relationship Types currently in the Neo4j database. Call this before inserting data to understand the current schema.",
        input_schema={
            "type": "object",
            "properties": {},
        },
    ),
    Tool(
        name="mcp_delete_entity",
        description="Deletes a specific entity and all its relationships from Neo4j.",
        input_schema={
            "type": "object",
            "properties": {"entity_name": {"type": "string"}},
            "required": ["entity_name"],
        },
    ),
    Tool(
        name="mcp_delete_document",
        description="Deletes a specific document chunk from Qdrant using its document ID.",
        input_schema={
            "type": "object",
            "properties": {"document_id": {"type": "string"}},
            "required": ["document_id"],
        },
    ),
    Tool(
        name="mcp_update_entity",
        description="Updates the properties of an existing Neo4j entity. Only provide the properties you want to add or overwrite.",
        input_schema={
            "type": "object",
            "properties": {
                "entity_name": {"type": "string"},
                "properties": {"type": "object"},
            },
            "required": ["entity_name", "properties"],
        },
    ),
    Tool(
        name="mcp_get_database_stats",
        description="Retrieves high-level statistics about the size of the database (nodes, relationships, vectors).",
        input_schema={
            "type": "object",
            "properties": {},
        },
    ),
    Tool(
        name="mcp_code_symbol",
        description="Look up a code symbol (class, function, module or file) in the Repo X-Ray code graph by exact qualified name, falling back to exact simple name.",
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    ),
    Tool(
        name="mcp_code_impact",
        description="Impact analysis: find everything that CALLS or IMPORTS a code symbol, transitively, in the Repo X-Ray code graph.",
        input_schema={
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "max_depth": {"type": "integer", "default": 3},
            },
            "required": ["symbol"],
        },
    ),
    Tool(
        name="mcp_code_overview",
        description="Repo X-Ray overview: code node/edge counts and the most connected symbols for the tenant, optionally under a path prefix.",
        input_schema={
            "type": "object",
            "properties": {"path_prefix": {"type": "string"}},
        },
    ),
    Tool(
        name="mcp_code_list_files",
        description="List files and directories in an indexed repository (includes README.md, docs, configs, and source files).",
        input_schema={
            "type": "object",
            "properties": {
                "repo": {"type": "string"},
                "path": {"type": "string", "default": ""},
                "pattern": {"type": "string"},
                "limit": {"type": "integer", "default": 80},
            },
            "required": ["repo"],
        },
    ),
    Tool(
        name="mcp_code_read_file",
        description="Read a UTF-8 text file from an indexed repository with 1-based line numbers.",
        input_schema={
            "type": "object",
            "properties": {
                "repo": {"type": "string"},
                "path": {"type": "string"},
                "start_line": {"type": "integer"},
                "end_line": {"type": "integer"},
            },
            "required": ["repo", "path"],
        },
    ),
    Tool(
        name="mcp_vuln_report",
        description="Vulnerability report: which dependencies have known CVEs (NVD/CISA KEV), from an explicit dependency list or a repo path whose manifests are parsed.",
        input_schema={
            "type": "object",
            "properties": {
                "dependencies": {"type": "array", "items": {"type": "object"}},
                "repo_path": {"type": "string"},
                "include_reachability": {"type": "boolean", "default": False},
            },
        },
    ),
    Tool(
        name="mcp_corpus_briefing",
        description="Deterministic corpus briefing: corpus counts, top communities with top entities, newest entities, and heuristic contradiction flags. No LLM is used.",
        input_schema={
            "type": "object",
            "properties": {
                "include_markdown": {"type": "boolean", "default": False}
            },
        },
    ),
    Tool(
        name="mcp_dataset_discovery",
        description="Discover dbt datasets/models by dataset-name fragment or exact column name, with one-hop upstream/downstream lineage.",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    ),
    Tool(
        name="mcp_run_community_detection",
        description="Runs a Graph Data Science community detection algorithm to find clusters of connected entities.",
        input_schema={
            "type": "object",
            "properties": {"min_size": {"type": "integer", "default": 2}},
        },
    ),
    Tool(
        name="mcp_delete_relationship",
        description="Deletes a specific relationship edge between two entities without deleting the entities themselves.",
        input_schema={
            "type": "object",
            "properties": {
                "from_entity": {"type": "string"},
                "to_entity": {"type": "string"},
                "rel_type": {"type": "string"},
            },
            "required": ["from_entity", "to_entity", "rel_type"],
        },
    ),
    Tool(
        name="mcp_update_document_metadata",
        description="Updates or adds metadata properties to an existing vector document chunk in Qdrant.",
        input_schema={
            "type": "object",
            "properties": {
                "document_id": {"type": "string"},
                "payload": {"type": "object"},
            },
            "required": ["document_id", "payload"],
        },
    ),
    Tool(
        name="mcp_evaluate_grounding",
        description="Evaluates what percentage of a generated response is mathematically supported by the retrieved context. Supports 'deterministic' ($0 cost, fast, local) and 'llm' (deep semantic entailment via user BYOK key) modes. Returns a float between 0.0 and 1.0.",
        input_schema={
            "type": "object",
            "properties": {
                "response_text": {
                    "type": "string",
                    "description": "The response or claim to evaluate.",
                },
                "context_text": {
                    "type": "string",
                    "description": "The reference or retrieved context.",
                },
                "method": {
                    "type": "string",
                    "enum": ["auto", "deterministic", "llm"],
                    "description": "Evaluation method. Default is 'auto' (deterministic unless api_key is supplied).",
                    "default": "auto",
                },
                "api_key": {
                    "type": "string",
                    "description": "Optional user API key for LLM mode (BYOK). Required if method='llm'.",
                },
                "model_name": {
                    "type": "string",
                    "description": "Optional model override for LLM mode (e.g., 'gpt-4o-mini', 'gemini-2.0-flash').",
                },
            },
            "required": ["response_text", "context_text"],
        },
    ),
    Tool(
        name="mcp_fact_check",
        description="[FACT-CHECK PROOF ENGINE] Verify any claim against the knowledge base. Extracts verbatim sub-sentence quote, exact page number, and clickable PDF link (OSC 8 / Markdown), returning a formatted proof card.",
        input_schema={
            "type": "object",
            "properties": {
                "claim": {
                    "type": "string",
                    "description": "The claim or statement to fact-check against the indexed books.",
                },
                "min_score": {
                    "type": "number",
                    "description": "Minimum grounding threshold (default: 0.8).",
                    "default": 0.8,
                },
                "peek": {
                    "type": "boolean",
                    "description": "Whether to include physical PDF page excerpt preview.",
                    "default": True,
                },
            },
            "required": ["claim"],
        },
    ),
    Tool(
        name="mcp_web_search",
        description="Fallback mechanism to search the live web when internal retrieval yields insufficient context. Returns a list of JSON snippets.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "default": 3},
            },
        },
    ),
    Tool(
        name="mcp_skills",
        description="Lists available agentic skills for tool augmentation.",
        input_schema={
            "type": "object",
            "properties": {},
        },
    ),
    Tool(
        name="mcp_run_code",
        description="Executes Python code in a secure sandbox and returns the stdout/stderr.",
        input_schema={
            "type": "object",
            "properties": {
                "code": {"type": "string"},
            },
            "required": ["code"],
        },
    ),
    Tool(
        name="mcp_list_artifacts",
        description="Lists all artifacts stored in the workspace for the current tenant.",
        input_schema={
            "type": "object",
            "properties": {},
        },
    ),
    Tool(
        name="mcp_read_artifact",
        description="Reads the content of a specific artifact by its name.",
        input_schema={
            "type": "object",
            "properties": {
                "artifact_name": {"type": "string"},
            },
            "required": ["artifact_name"],
        },
    ),
    Tool(
        name="mcp_ingest_document",
        description="Submits a document or URL to Veraxi's native ingestion pipeline (OCR -> Graph extraction -> Insertion).",
        input_schema={
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Absolute path to a local document file.",
                },
                "url": {
                    "type": "string",
                    "description": "URL to scrape and ingest instead of a local file.",
                },
                "fast_extraction": {"type": "boolean", "default": False},
                "language": {"type": "string", "default": "en"},
                "chunk_size": {"type": "integer", "default": 200},
                "chunk_overlap": {"type": "integer", "default": 50},
                "wait_for_completion": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, the tool will block and poll internally until ingestion is complete.",
                },
            },
        },
    ),
    Tool(
        name="mcp_get_ingest_status",
        description="Polls the status of an active ingestion job.",
        input_schema={
            "type": "object",
            "properties": {
                "job_id": {
                    "type": "string",
                    "description": "The job ID returned from mcp_ingest_document.",
                }
            },
            "required": ["job_id"],
        },
    ),
    Tool(
        name="mcp_dynamic_web_graph",
        description="Dynamic Web Search GraphRAG - searches the web and returns a structured Knowledge Graph of entities and relations instead of raw text snippets, allowing for high-accuracy multi-hop reasoning over live data.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "language": {"type": "string", "default": "en"},
                "max_results": {"type": "integer", "default": 5},
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="mcp_ephemeral_web_rag",
        description="[DEEP WEB CRAWL & RAG - Moderate (3-8s)] Full-page web crawler and temporary GraphRAG indexer. DO NOT use for simple fact lookups or finding links (use native host web search for that). Use this when you need to read FULL contents of external documentation, articles, or URLs (pass in 'urls' array), extract their entities into a temporary sandboxed graph, and perform structured RAG over the crawled text.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "default": 3},
                "urls": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of pre-searched URLs to ingest and research over. If provided, skips the internal web search phase.",
                },
            },
        },
    ),
    Tool(
        name="mcp_agentic_debate",
        description="[HEAVY - Long Running (15-30s)] Multi-agent debate swarm with adversarial Skeptic fact-checking. Dispatches Vector, Knowledge Graph, and Web specialists, synthesizes evidence with strict citations, and enforces an adversarial verification loop. ONLY call when the user explicitly asks for 'deep research', 'exhaustive audit', or 'multi-agent debate'. Do not use for routine lookups.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "The research question or topic to investigate.",
                },
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="mcp_export_data",
        description="Serializes and exports dynamically structured datasets into agnostic, interoperable file formats (CSV, OTIO, FCPXML). Facilitates seamless data handoff to external analytical pipelines, data science environments, and professional non-linear editing (NLE) systems without imposing domain-specific schemas.",
        input_schema={
            "type": "object",
            "properties": {
                "data": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "description": "Any structured data dictionary. If exporting to otio/fcpxml, include start_time, duration, character, dialogue, audio_path.",
                        "additionalProperties": True,
                    },
                },
                "format": {
                    "type": "string",
                    "enum": ["csv", "otio", "fcpxml"],
                    "default": "csv",
                },
                "output_name": {"type": "string", "default": "veraxi_export"},
            },
            "required": ["data"],
        },
    ),
    Tool(
        name="mcp_build_lazy_dossier",
        description="Extracts a comprehensive research dossier from ingested documents using Hybrid Vector Search (Dense + SPLADE) fused with existing Neo4j entity anchors. Generates structured evidence chunks and instructions for Host AI to extract high-precision causal triples.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "The research query or topic (e.g. 'David Einhorn investigation of Allied Capital loan valuations')",
                },
                "limit": {
                    "type": "integer",
                    "default": 15,
                    "description": "Number of evidence chunks to retrieve",
                },
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="mcp_purge_noisy_relationships",
        description="Purges all raw sentence-level co-occurrence ('MENTIONED_WITH') relationships from Neo4j for the current tenant. Leaves all entity nodes, book titles, and Qdrant vector links intact to eliminate graph noise.",
        input_schema={
            "type": "object",
            "properties": {},
        },
    ),
]
