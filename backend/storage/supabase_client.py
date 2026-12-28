"""Shared cached Supabase service-role client factory."""

from __future__ import annotations

from typing import TYPE_CHECKING

from backend.config import get_config

if TYPE_CHECKING:
    from supabase import Client

_supabase_client: Client | None = None


def get_supabase_client() -> Client | None:
    """Return a cached Supabase service-role client, or None if not configured."""
    global _supabase_client
    if _supabase_client is None:
        cfg = get_config()
        if not cfg.supabase_url or not cfg.supabase_service_key:
            return None
        from supabase import create_client

        _supabase_client = create_client(cfg.supabase_url, cfg.supabase_service_key)
    return _supabase_client
