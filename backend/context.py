from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

# Context variables for BYOD Database credentials injected per-request via headers
request_neo4j_uri: ContextVar[str | None] = ContextVar(
    "request_neo4j_uri", default=None
)
request_neo4j_user: ContextVar[str | None] = ContextVar(
    "request_neo4j_user", default=None
)
request_neo4j_pass: ContextVar[str | None] = ContextVar(
    "request_neo4j_pass", default=None
)
request_qdrant_url: ContextVar[str | None] = ContextVar(
    "request_qdrant_url", default=None
)
request_qdrant_key: ContextVar[str | None] = ContextVar(
    "request_qdrant_key", default=None
)
request_browserbase_key: ContextVar[str | None] = ContextVar(
    "request_browserbase_key", default=None
)


def snapshot_byod_context() -> dict[str, str | None] | None:
    """Return a serializable snapshot of active BYOD DB overrides, or None."""
    neo4j_uri = request_neo4j_uri.get()
    qdrant_url = request_qdrant_url.get()
    if not neo4j_uri and not qdrant_url:
        return None
    return {
        "neo4j_uri": neo4j_uri,
        "neo4j_user": request_neo4j_user.get(),
        "neo4j_pass": request_neo4j_pass.get(),
        "qdrant_url": qdrant_url,
        "qdrant_key": request_qdrant_key.get(),
    }


@contextmanager
def byod_override_scope(payload: dict[str, str | None]) -> Iterator[None]:
    """Temporarily bind BYOD ContextVars (e.g. inside an ARQ worker task)."""
    tokens = (
        (request_neo4j_uri, request_neo4j_uri.set(payload.get("neo4j_uri"))),
        (request_neo4j_user, request_neo4j_user.set(payload.get("neo4j_user"))),
        (request_neo4j_pass, request_neo4j_pass.set(payload.get("neo4j_pass"))),
        (request_qdrant_url, request_qdrant_url.set(payload.get("qdrant_url"))),
        (request_qdrant_key, request_qdrant_key.set(payload.get("qdrant_key"))),
    )
    try:
        yield
    finally:
        for ctx_var, tok in tokens:
            ctx_var.reset(tok)
