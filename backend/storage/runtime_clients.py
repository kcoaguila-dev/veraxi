"""Shared lazy accessors for process-wide Supabase and Redis runtime clients.

Lives in ``backend/storage/`` so ``services/`` and ``mcp_server/`` can obtain
the configured Supabase or Redis client without importing ``backend.api_gateway``
(which would create a circular dependency into ``backend.routes``).
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_supabase_client: Any = None
_runtime_redis: Any = None


def get_supabase_client() -> Any:
    """Return a cached Supabase service-role client, or None if not configured."""
    global _supabase_client
    if _supabase_client is not None:
        return _supabase_client
    from backend.config import get_config

    cfg = get_config()
    if not cfg.supabase_url or not cfg.supabase_service_key:
        return None
    from supabase import create_client

    _supabase_client = create_client(cfg.supabase_url, cfg.supabase_service_key)
    return _supabase_client


def set_runtime_redis(redis_client: Any) -> None:
    """Register the active asyncio Redis pool from the FastAPI lifespan."""
    global _runtime_redis
    _runtime_redis = redis_client


def get_runtime_redis() -> Any:
    """Return the active runtime Redis client if registered, else None."""
    return _runtime_redis
