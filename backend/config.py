# backend/config.py
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

env_path = Path(__file__).parent / ".env"
load_dotenv(dotenv_path=env_path)

_INGESTION_PROFILES = {
    "lite": {
        "dense": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        "sparse": "Qdrant/bm25",
        "parser": "pypdf",
    },
    "balanced": {
        "dense": "sentence-transformers/paraphrase-multilingual-mpnet-base-v2",
        "sparse": "Qdrant/bm25",
        "parser": "docling",
    },
    "high_accuracy": {
        "dense": "Qwen/Qwen3-Embedding-0.6B-Q",
        "sparse": "Qdrant/bm25",
        "parser": "docling",
    },
}

_MODEL_DIMENSIONS = {
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2": 384,
    "paraphrase-multilingual-MiniLM-L12-v2": 384,
    "sentence-transformers/all-MiniLM-L6-v2": 384,
    "all-MiniLM-L6-v2": 384,
    "BAAI/bge-small-en-v1.5": 384,
    "BAAI/bge-base-en-v1.5": 768,
    "nomic-ai/nomic-embed-text-v1.5": 768,
    "nomic-ai/nomic-embed-text-v1.5-Q": 768,
    "sentence-transformers/paraphrase-multilingual-mpnet-base-v2": 768,
    "google/embeddinggemma-300m": 768,
    "BAAI/bge-large-en-v1.5": 1024,
    "intfloat/multilingual-e5-large": 1024,
    "jinaai/jina-embeddings-v2-base-code": 768,
    "jinaai/jina-embeddings-v3": 1024,
    "Qwen/Qwen3-Embedding-0.6B": 1024,
    "Qwen/Qwen3-Embedding-0.6B-Q": 1024,
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-004": 768,
}


def _resolve_embedding_model_name(raw_name: str) -> str:
    if raw_name == "paraphrase-multilingual-MiniLM-L12-v2":
        return "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    if raw_name == "all-MiniLM-L6-v2":
        return "sentence-transformers/all-MiniLM-L6-v2"
    return raw_name


@dataclass
class Config:
    neo4j_uri: str
    neo4j_user: str
    neo4j_password: str
    qdrant_url: str
    qdrant_api_key: str | None
    qdrant_collection_name: str
    llm_api_key: str
    llm_base_url: str
    llm_model_name: str
    embedding_api_key: str
    embedding_model_name: str
    sentry_dsn: str
    stripe_api_key: str
    stripe_webhook_secret: str
    supabase_url: str
    supabase_service_key: str
    postgres_url: str
    rate_limit_chat: str
    rate_limit_ingest: str
    rate_limit_sse: str
    default_search_limit: int
    default_max_hops: int
    searxng_url: str
    redis_url: str
    auth_enabled: bool
    cors_origins: str
    gpt_sovits_base_url: str
    fish_speech_base_url: str
    code_interpreter_url: str
    is_enterprise: bool
    help_faq_url: str
    terms_of_service_url: str
    privacy_policy_url: str
    max_tenant_nodes: int
    internal_api_url: str
    admin_tenant_ids: list[str]
    internal_service_key: str = ""
    code_interpreter_secret: str = ""
    rate_limit_artifact_complete: str = "20/minute"
    rate_limit_model_discover: str = "30/minute"
    trusted_proxy_hosts: str = "127.0.0.1"
    # External integrations (MCP / OAuth / OpenAPI connectors)
    integration_encryption_key: str = ""
    allow_private_mcp_urls: bool = False
    allow_server_search_keys: bool = True
    # Hybrid agentic coding sandboxes (Modal / E2B / remote MCP / runner)
    sandbox_enabled: bool = True
    sandbox_default_provider: str = "disabled"
    sandbox_idle_timeout_sec: int = 900
    sandbox_max_session_sec: int = 3600
    sandbox_default_cpu_cores: int = 2
    sandbox_default_memory_mb: int = 4096
    sandbox_default_disk_gb: int = 10
    sandbox_default_base_image: str = "polyglot"
    sandbox_default_autonomy_mode: str = "auto_read_test"
    sandbox_default_egress_mode: str = "allowlist"
    sandbox_exec_timeout_sec: int = 120
    github_client_id: str = ""
    github_client_secret: str = ""
    oauth_redirect_base_url: str = ""
    # GitHub App (Selected-Repos Read-Only Code Graph Integration)
    github_app_id: str = ""
    github_app_slug: str = ""
    github_app_client_id: str = ""
    github_app_client_secret: str = ""
    github_app_private_key: str = ""
    github_app_private_key_path: str = ""
    github_app_private_key_secondary: str = ""
    github_app_webhook_secret: str = ""
    github_app_max_repo_mb: int = 100
    vision_enabled: bool = False
    vision_base_url: str = ""
    vision_api_key: str = ""
    vision_model_name: str = "moondream3"
    vision_prompt: str = ""
    mcp_tool_profile: str = "agent"
    public_app_url: str = "http://localhost:3000"
    ingestion_profile: str = "lite"
    sparse_embedding_model_name: str = "Qdrant/bm25"
    embedding_base_url: str = ""
    embedding_dimension: int = 384
    embedding_threads: int = 2
    code_embedding_model_name: str = ""
    code_embedding_dimension: int = 768
    code_qdrant_collection_name: str = "veraxi_code_chunks"
    entity_resolution_threshold: float = 0.90
    document_parser: str = "pypdf"
    docling_ocr_enabled: bool = True
    docling_force_full_page_ocr: bool = False
    worker_mode: str = "inline"
    qdrant_quantization_enabled: bool = True
    qdrant_rescore_oversampling: float = 2.0
    qdrant_prefetch_multiplier: int = 2
    reranker_enabled: bool = True
    model_catalog_url: str = "https://models.dev/api.json"
    model_catalog_ttl_seconds: int = 86400
    model_catalog_offline: bool = False
    reranker_model_name: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    near_duplicate_threshold: float = 0.75
    # Linters as claims (ADR-0007 Phase 2): ruff/mypy findings on
    # changed files, ingested through the SARIF path. Off by default;
    # running untrusted-repo code through linters stays opt-in.
    lint_findings_enabled: bool = False
    lint_timeout_sec: int = 60
    ingest_section_summaries_enabled: bool = False
    # External ACP Agent Runtimes (e.g. Google Antigravity CLI `agy acp`)
    acp_enabled: bool = False
    antigravity_acp_bin: str = "agy"
    antigravity_data_dir: str = ""
    acp_idle_timeout_sec: int = 900
    acp_max_sessions_per_tenant: int = 3
    chat_live_sync_sse: bool = True

    @classmethod
    def from_env(cls) -> "Config":
        mcp_profile = os.environ.get("VERAXI_MCP_PROFILE", "agent").lower()
        if mcp_profile not in ("agent", "code", "admin", "all"):
            raise ValueError(
                f"Invalid VERAXI_MCP_PROFILE: {mcp_profile}. Must be agent, code, admin, or all."
            )

        profile = os.environ.get("INGESTION_PROFILE", "lite").lower()
        profile_defaults = _INGESTION_PROFILES.get(profile, _INGESTION_PROFILES["lite"])

        raw_dense_model = (
            os.environ.get("EMBEDDING_MODEL_NAME") or profile_defaults["dense"]
        )
        embedding_model_name = _resolve_embedding_model_name(raw_dense_model)
        sparse_embedding_model_name = (
            os.environ.get("SPARSE_EMBEDDING_MODEL_NAME") or profile_defaults["sparse"]
        )
        document_parser = (
            os.environ.get("DOCUMENT_PARSER") or profile_defaults["parser"]
        )

        # Warn if explicit EMBEDDING_MODEL_NAME differs from profile's dense model
        if (
            os.environ.get("EMBEDDING_MODEL_NAME")
            and profile in _INGESTION_PROFILES
            and embedding_model_name != profile_defaults["dense"]
        ):
            logger.warning(
                "Configuration note: INGESTION_PROFILE='%s' defaults dense model to '%s', "
                "but EMBEDDING_MODEL_NAME is explicitly set to '%s'. Using '%s'.",
                profile,
                profile_defaults["dense"],
                embedding_model_name,
                embedding_model_name,
            )

        known_dimension = _MODEL_DIMENSIONS.get(embedding_model_name)
        env_dim_str = os.environ.get("EMBEDDING_DIMENSION")

        _MATRYOSHKA_MODELS = {
            "text-embedding-3-small",
            "text-embedding-3-large",
            "nomic-ai/nomic-embed-text-v1.5",
            "nomic-ai/nomic-embed-text-v1.5-Q",
            "jinaai/jina-embeddings-v3",
        }
        is_remote_embed = bool(
            os.environ.get("EMBEDDING_API_KEY") or os.environ.get("EMBEDDING_BASE_URL")
        )

        if env_dim_str is not None:
            embedding_dimension = int(env_dim_str)
            if embedding_dimension <= 0:
                raise ValueError(
                    f"Invalid EMBEDDING_DIMENSION: {embedding_dimension}. Dimension must be a positive integer."
                )
            if known_dimension is not None and embedding_dimension != known_dimension:
                if (
                    is_remote_embed
                    and embedding_model_name in _MATRYOSHKA_MODELS
                    and embedding_dimension <= known_dimension
                ):
                    logger.info(
                        "Matryoshka dimension override: Model '%s' (native %d) configured for truncated dimension %d via remote API.",
                        embedding_model_name,
                        known_dimension,
                        embedding_dimension,
                    )
                else:
                    err_msg = (
                        f"Configuration mismatch: Model '{embedding_model_name}' natively has dimension {known_dimension}, "
                        f"but EMBEDDING_DIMENSION is configured as {embedding_dimension}. "
                        "Vector dimension mismatch guarantees Qdrant insertion and search failures. "
                        f"Set EMBEDDING_DIMENSION={known_dimension} or unset it to let Veraxi auto-configure."
                    )
                    logger.error(err_msg)
                    raise ValueError(err_msg)
        else:
            embedding_dimension = int(
                str(known_dimension if known_dimension is not None else 384)
            )
        embedding_base_url = os.environ.get("EMBEDDING_BASE_URL", "")
        embedding_threads = int(os.environ.get("EMBEDDING_THREADS", "2"))
        code_embedding_model_name = _resolve_embedding_model_name(
            os.environ.get("CODE_EMBEDDING_MODEL", "").strip()
        )
        known_code_dim = _MODEL_DIMENSIONS.get(code_embedding_model_name)
        env_code_dim = os.environ.get("CODE_EMBEDDING_DIMENSION", "").strip()
        if env_code_dim:
            code_embedding_dimension = int(env_code_dim)
            if code_embedding_dimension <= 0:
                raise ValueError(
                    f"Invalid CODE_EMBEDDING_DIMENSION: {code_embedding_dimension}. "
                    "Dimension must be a positive integer."
                )
            if known_code_dim is not None and code_embedding_dimension != known_code_dim:
                if (
                    is_remote_embed
                    and code_embedding_model_name in _MATRYOSHKA_MODELS
                    and code_embedding_dimension <= known_code_dim
                ):
                    logger.info(
                        "Matryoshka code embedding dimension override: '%s' (%d -> %d).",
                        code_embedding_model_name,
                        known_code_dim,
                        code_embedding_dimension,
                    )
                else:
                    raise ValueError(
                        f"Configuration mismatch: Code embedding model '{code_embedding_model_name}' "
                        f"natively has dimension {known_code_dim}, but CODE_EMBEDDING_DIMENSION is "
                        f"configured as {code_embedding_dimension}."
                    )
        else:
            code_embedding_dimension = (
                known_code_dim if known_code_dim is not None else 768
            )
        code_qdrant_collection_name = (
            os.environ.get("CODE_QDRANT_COLLECTION", "veraxi_code_chunks").strip()
            or "veraxi_code_chunks"
        )
        entity_resolution_threshold = float(
            os.environ.get("ENTITY_RESOLUTION_THRESHOLD", "0.90")
        )
        worker_mode = os.environ.get("WORKER_MODE", "arq").lower()

        return cls(
            neo4j_uri=_require("NEO4J_URI"),
            neo4j_user=_require("NEO4J_USER"),
            neo4j_password=_require("NEO4J_PASSWORD"),
            qdrant_url=_require("QDRANT_URL"),
            qdrant_api_key=os.environ.get("QDRANT_API_KEY"),
            qdrant_collection_name=os.environ.get(
                "QDRANT_COLLECTION_NAME", "veraxi_docs"
            ),
            llm_api_key=os.environ.get("LLM_API_KEY", ""),
            llm_base_url=os.environ.get("LLM_BASE_URL", ""),
            llm_model_name=os.environ.get("LLM_MODEL_NAME", ""),
            embedding_api_key=os.environ.get("EMBEDDING_API_KEY", ""),
            embedding_model_name=embedding_model_name,
            sentry_dsn=os.environ.get("SENTRY_DSN", ""),
            stripe_api_key=os.environ.get(
                "STRIPE_SECRET_KEY", os.environ.get("STRIPE_API_KEY", "")
            ),
            stripe_webhook_secret=os.environ.get("STRIPE_WEBHOOK_SECRET", ""),
            supabase_url=os.environ.get("SUPABASE_URL", ""),
            supabase_service_key=os.environ.get("SUPABASE_SERVICE_KEY", ""),
            postgres_url=os.environ.get(
                "POSTGRES_URL", "postgresql://postgres:postgres@localhost:5432/postgres"
            ),
            rate_limit_chat=os.environ.get("RATE_LIMIT_CHAT", "100/day"),
            rate_limit_ingest=os.environ.get("RATE_LIMIT_INGEST", "50/day"),
            rate_limit_sse=os.environ.get("RATE_LIMIT_SSE", "10/minute"),
            rate_limit_artifact_complete=os.environ.get(
                "RATE_LIMIT_ARTIFACT_COMPLETE", "20/minute"
            ),
            rate_limit_model_discover=os.environ.get(
                "RATE_LIMIT_MODEL_DISCOVER", "30/minute"
            ),
            trusted_proxy_hosts=os.environ.get("TRUSTED_PROXY_HOSTS", "127.0.0.1"),
            integration_encryption_key=os.environ.get(
                "INTEGRATION_ENCRYPTION_KEY", ""
            ),
            allow_private_mcp_urls=os.environ.get(
                "ALLOW_PRIVATE_MCP_URLS", "false"
            ).lower()
            == "true",
            allow_server_search_keys=os.environ.get(
                "ALLOW_SERVER_SEARCH_KEYS", "true"
            ).lower()
            == "true",
            sandbox_enabled=os.environ.get("SANDBOX_ENABLED", "true").lower()
            == "true",
            sandbox_default_provider=os.environ.get(
                "SANDBOX_DEFAULT_PROVIDER", "disabled"
            ),
            sandbox_idle_timeout_sec=int(
                os.environ.get("SANDBOX_IDLE_TIMEOUT_SEC", "900")
            ),
            sandbox_max_session_sec=int(
                os.environ.get("SANDBOX_MAX_SESSION_SEC", "3600")
            ),
            sandbox_default_cpu_cores=int(
                os.environ.get("SANDBOX_DEFAULT_CPU_CORES", "2")
            ),
            sandbox_default_memory_mb=int(
                os.environ.get("SANDBOX_DEFAULT_MEMORY_MB", "4096")
            ),
            sandbox_default_disk_gb=int(
                os.environ.get("SANDBOX_DEFAULT_DISK_GB", "10")
            ),
            sandbox_default_base_image=os.environ.get(
                "SANDBOX_DEFAULT_BASE_IMAGE", "polyglot"
            ),
            sandbox_default_autonomy_mode=os.environ.get(
                "SANDBOX_DEFAULT_AUTONOMY_MODE", "auto_read_test"
            ),
            sandbox_default_egress_mode=os.environ.get(
                "SANDBOX_DEFAULT_EGRESS_MODE", "allowlist"
            ),
            sandbox_exec_timeout_sec=int(
                os.environ.get("SANDBOX_EXEC_TIMEOUT_SEC", "120")
            ),
            github_client_id=os.environ.get("GITHUB_CLIENT_ID", ""),
            github_client_secret=os.environ.get("GITHUB_CLIENT_SECRET", ""),
            oauth_redirect_base_url=os.environ.get(
                "OAUTH_REDIRECT_BASE_URL", ""
            ).rstrip("/"),
            github_app_id=os.environ.get("GITHUB_APP_ID", "").strip(),
            github_app_slug=os.environ.get("GITHUB_APP_SLUG", "").strip(),
            github_app_client_id=os.environ.get("GITHUB_APP_CLIENT_ID", "").strip(),
            github_app_client_secret=os.environ.get(
                "GITHUB_APP_CLIENT_SECRET", ""
            ).strip(),
            github_app_private_key=os.environ.get("GITHUB_APP_PRIVATE_KEY", ""),
            github_app_private_key_path=os.environ.get(
                "GITHUB_APP_PRIVATE_KEY_PATH", ""
            ).strip(),
            github_app_private_key_secondary=os.environ.get(
                "GITHUB_APP_PRIVATE_KEY_SECONDARY", ""
            ),
            github_app_webhook_secret=os.environ.get(
                "GITHUB_APP_WEBHOOK_SECRET", ""
            ).strip(),
            github_app_max_repo_mb=int(
                os.environ.get("GITHUB_APP_MAX_REPO_MB", "100")
            ),
            default_search_limit=int(os.environ.get("DEFAULT_SEARCH_LIMIT", "10")),
            default_max_hops=int(os.environ.get("DEFAULT_MAX_HOPS", "2")),
            searxng_url=os.environ.get("SEARXNG_BASE_URL", "http://searxng:8080/"),
            redis_url=os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
            chat_live_sync_sse=os.environ.get("CHAT_LIVE_SYNC_SSE", "true").lower()
            == "true",
            auth_enabled=os.environ.get("AUTH_ENABLED", "true").lower() == "true",
            max_tenant_nodes=int(os.environ.get("MAX_TENANT_NODES", "1000")),
            cors_origins=os.environ.get("CORS_ORIGINS", "http://localhost:3000"),
            gpt_sovits_base_url=os.environ.get(
                "GPT_SOVITS_BASE_URL", "http://localhost:9880"
            ),
            fish_speech_base_url=os.environ.get(
                "FISH_SPEECH_BASE_URL", "http://localhost:8080"
            ),
            code_interpreter_url=os.environ.get(
                "CODE_INTERPRETER_URL", "http://code_interpreter:8000/execute"
            ),
            is_enterprise=os.environ.get("IS_ENTERPRISE", "false").lower() == "true",
            help_faq_url=os.environ.get("HELP_FAQ_URL", "https://veraxi.ai/help"),
            terms_of_service_url=os.environ.get(
                "TERMS_OF_SERVICE_URL", "https://veraxi.ai/terms"
            ),
            privacy_policy_url=os.environ.get(
                "PRIVACY_POLICY_URL", "https://veraxi.ai/privacy"
            ),
            internal_api_url=os.environ.get(
                "INTERNAL_API_URL", "http://localhost:8000/api"
            ),
            internal_service_key=os.environ.get("INTERNAL_SERVICE_KEY", ""),
            code_interpreter_secret=os.environ.get("CODE_INTERPRETER_SECRET", ""),
            admin_tenant_ids=[
                t.strip()
                for t in os.environ.get("ADMIN_TENANT_IDS", "").split(",")
                if t.strip()
            ],
            vision_enabled=os.environ.get("VISION_ENABLED", "false").lower() == "true",
            vision_base_url=os.environ.get("VISION_BASE_URL", ""),
            vision_api_key=os.environ.get("VISION_API_KEY", ""),
            vision_model_name=os.environ.get("VISION_MODEL_NAME", "moondream3"),
            vision_prompt=os.environ.get("VISION_PROMPT", ""),
            mcp_tool_profile=mcp_profile,
            public_app_url=os.environ.get(
                "PUBLIC_APP_URL", "http://localhost:3000"
            ).rstrip("/"),
            ingestion_profile=profile,
            sparse_embedding_model_name=sparse_embedding_model_name,
            embedding_base_url=embedding_base_url,
            embedding_dimension=embedding_dimension,
            embedding_threads=embedding_threads,
            code_embedding_model_name=code_embedding_model_name,
            code_embedding_dimension=code_embedding_dimension,
            code_qdrant_collection_name=code_qdrant_collection_name,
            entity_resolution_threshold=entity_resolution_threshold,
            document_parser=document_parser,
            docling_ocr_enabled=os.environ.get(
                "DOCLING_OCR_ENABLED", "true"
            ).lower()
            == "true",
            docling_force_full_page_ocr=os.environ.get(
                "DOCLING_FORCE_FULL_PAGE_OCR", "false"
            ).lower()
            == "true",
            worker_mode=worker_mode,
            qdrant_quantization_enabled=os.environ.get(
                "QDRANT_QUANTIZATION", "true"
            ).lower()
            == "true",
            qdrant_rescore_oversampling=float(
                os.environ.get("QDRANT_RESCORE_OVERSAMPLING", "2.0")
            ),
            qdrant_prefetch_multiplier=int(
                os.environ.get("QDRANT_PREFETCH_MULTIPLIER", "2")
            ),
            reranker_enabled=os.environ.get("RERANKER_ENABLED", "true").lower()
            == "true",
            model_catalog_url=os.environ.get(
                "MODEL_CATALOG_URL", "https://models.dev/api.json"
            ),
            model_catalog_ttl_seconds=int(
                os.environ.get("MODEL_CATALOG_TTL_SECONDS", "86400")
            ),
            model_catalog_offline=os.environ.get(
                "MODEL_CATALOG_OFFLINE", "false"
            ).lower()
            == "true",
            reranker_model_name=os.environ.get(
                "RERANKER_MODEL_NAME", "Xenova/ms-marco-MiniLM-L-6-v2"
            ),
            near_duplicate_threshold=float(
                os.environ.get("NEAR_DUPLICATE_THRESHOLD", "0.75")
            ),
            lint_findings_enabled=os.environ.get(
                "LINT_FINDINGS_ENABLED", "false"
            ).lower()
            == "true",
            lint_timeout_sec=int(os.environ.get("LINT_TIMEOUT_SEC", "60")),
            ingest_section_summaries_enabled=os.environ.get(
                "INGEST_SECTION_SUMMARIES_ENABLED", "false"
            ).lower()
            == "true",
            acp_enabled=os.environ.get("ACP_ENABLED", "false").lower() == "true",
            antigravity_acp_bin=os.environ.get("ANTIGRAVITY_ACP_BIN", "agy"),
            antigravity_data_dir=os.environ.get("ANTIGRAVITY_DATA_DIR", ""),
            acp_idle_timeout_sec=int(os.environ.get("ACP_IDLE_TIMEOUT_SEC", "900")),
            acp_max_sessions_per_tenant=int(
                os.environ.get("ACP_MAX_SESSIONS_PER_TENANT", "3")
            ),
        )

    def get_llm_client_args(self, model_name: str | None = None) -> dict:
        """Returns kwargs for initializing OpenAI-compatible clients."""
        args: dict[str, str] = {}
        if self.llm_api_key:
            args["api_key"] = self.llm_api_key
        if self.llm_base_url:
            args["base_url"] = self.llm_base_url
            return args
        base_url = _default_base_url_for_model(model_name or self.llm_model_name)
        if base_url:
            args["base_url"] = base_url
        return args


_MODEL_BASE_URL_PREFIXES: tuple[tuple[str, str], ...] = (
    ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/"),
    ("deepseek", "https://api.deepseek.com"),
    ("moonshot", "https://api.moonshot.cn/v1"),
    ("mistral", "https://api.mistral.ai/v1"),
)


def _default_base_url_for_model(effective_model: str) -> str | None:
    if effective_model.startswith(("gpt", "o1", "o3", "claude")):
        return None
    for prefix, url in _MODEL_BASE_URL_PREFIXES:
        if effective_model.startswith(prefix):
            return url
    # Fallback to groq for llama, mixtral, qwen, etc.
    return "https://api.groq.com/openai/v1"


def _require(key: str) -> str:
    value = os.environ.get(key)
    if not value:
        raise RuntimeError(
            f"Missing required environment variable: {key}. "
            f"Check your .env file against .env.example."
        )
    return value


@lru_cache
def get_config() -> Config:
    """Load and cache Config from environment. Call this where config is
    actually needed (e.g. storage client init) — never at import time."""
    return Config.from_env()
