"""BYOD infrastructure verification (DNS-resolved SSRF + connectivity probe).

Prevents unsubscribed free-tier tenants from bypassing HTTP 402 paywalls with
fake/unresolvable ``X-BYOD-Neo4j-URI`` / ``X-BYOD-Qdrant-URL`` headers, while
caching verified endpoint hashes in Redis for 5 minutes so legitimate BYOD
tenants do not pay a probe round-trip on every request.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any

import httpx
from backend.security.ssrf import (
    SsrfBlockedError,
    validate_byod_neo4j_uri,
    validate_byod_qdrant_url,
)
from neo4j import GraphDatabase

logger = logging.getLogger(__name__)

_VERIFY_CACHE_TTL_SEC = 300
_PROBE_TIMEOUT_SEC = 3.0


class ByodVerificationError(ValueError):
    """Raised when tenant-supplied BYOD Neo4j/Qdrant endpoints fail verification."""


def _cache_key(
    tenant_id: str,
    neo4j_uri: str,
    neo4j_user: str | None,
    neo4j_pass: str | None,
    qdrant_url: str,
    qdrant_key: str | None,
) -> str:
    raw = "|".join(
        (
            neo4j_uri,
            neo4j_user or "",
            hashlib.sha256((neo4j_pass or "").encode("utf-8")).hexdigest(),
            qdrant_url,
            hashlib.sha256((qdrant_key or "").encode("utf-8")).hexdigest(),
        )
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"byod:verified:{tenant_id}:{digest}"


def _probe_neo4j_sync(uri: str, user: str | None, password: str | None) -> None:
    driver = GraphDatabase.driver(
        uri,
        auth=(user or "", password or ""),
        connection_timeout=_PROBE_TIMEOUT_SEC,
    )
    try:
        driver.verify_connectivity()
    finally:
        driver.close()


async def _probe_qdrant(url: str, api_key: str | None) -> None:
    headers = {"api-key": api_key} if api_key else {}
    target = f"{url.rstrip('/')}/collections"
    async with httpx.AsyncClient(
        follow_redirects=False, timeout=_PROBE_TIMEOUT_SEC
    ) as client:
        resp = await client.get(target, headers=headers)
        if resp.status_code != 200:
            raise ByodVerificationError(
                f"BYOD Qdrant endpoint returned HTTP {resp.status_code}."
            )


async def verify_byod_endpoints(
    redis: Any,
    tenant_id: str,
    neo4j_uri: str,
    neo4j_user: str | None,
    neo4j_pass: str | None,
    qdrant_url: str,
    qdrant_key: str | None,
    *,
    allow_private: bool = False,
) -> None:
    """Validate DNS/SSRF and live connectivity for tenant BYOD Neo4j + Qdrant."""
    try:
        clean_neo4j = await asyncio.to_thread(
            validate_byod_neo4j_uri,
            neo4j_uri,
            allow_private=allow_private,
            resolve_dns=True,
        )
        clean_qdrant = await asyncio.to_thread(
            validate_byod_qdrant_url,
            qdrant_url,
            allow_private=allow_private,
            resolve_dns=True,
        )
    except SsrfBlockedError as exc:
        raise ByodVerificationError(str(exc)) from exc

    key = _cache_key(
        tenant_id, clean_neo4j, neo4j_user, neo4j_pass, clean_qdrant, qdrant_key
    )
    if redis is not None:
        try:
            cached = await redis.get(key)
            if cached:
                return
        except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
            logger.debug("BYOD verification cache read failed: %s", exc)

    try:
        await asyncio.gather(
            asyncio.to_thread(_probe_neo4j_sync, clean_neo4j, neo4j_user, neo4j_pass),
            _probe_qdrant(clean_qdrant, qdrant_key),
        )
    except ByodVerificationError:
        raise
    except Exception as exc:
        logger.warning(
            "BYOD connectivity verification failed for tenant %s: %s",
            tenant_id,
            type(exc).__name__,
        )
        raise ByodVerificationError(
            "BYOD infrastructure verification failed: unable to connect to provided Neo4j/Qdrant endpoints."
        ) from exc

    if redis is not None:
        try:
            await redis.setex(key, _VERIFY_CACHE_TTL_SEC, "1")
        except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
            logger.debug("BYOD verification cache write failed: %s", exc)
