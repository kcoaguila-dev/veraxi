"""Short-lived, single-tenant HMAC-signed bearer tokens scoped strictly to MCP.

Used by external ACP agent runtimes (ADR-0005) to authenticate against Veraxi's
``/mcp`` Streamable HTTP (and ``/messages``) endpoints without exposing the
master ``INTERNAL_SERVICE_KEY`` or granting access to non-MCP REST routes.

Token format:
    ``vxs_<urlsafe_b64_payload>.<urlsafe_b64_hmac_sha256>``
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time

logger = logging.getLogger(__name__)

SCOPED_TOKEN_PREFIX = "vxs_"
_KEY_DOMAIN = b"veraxi:mcp-scoped-token:v1:"
_PRODUCTION_ENVS = frozenset({"production", "prod"})

_lock = threading.Lock()
_ephemeral_key: bytes | None = None
_revoked_jtis: dict[str, float] = {}


class ScopedTokenError(ValueError):
    """Raised when a scoped MCP token cannot be minted or verified."""


def _is_production() -> bool:
    env = (os.environ.get("VERAXI_ENV") or os.environ.get("ENVIRONMENT") or "").strip().lower()
    return env in _PRODUCTION_ENVS


def _derive_signing_key() -> bytes:
    """Derive a domain-separated 32-byte HMAC signing key."""
    global _ephemeral_key
    from backend.config import get_config

    cfg = get_config()
    secret = (cfg.internal_service_key or cfg.integration_encryption_key or "").strip()
    if secret:
        return hashlib.sha256(_KEY_DOMAIN + secret.encode("utf-8")).digest()

    if _is_production() or (cfg.is_enterprise and cfg.auth_enabled):
        raise ScopedTokenError(
            "Cannot mint or verify scoped MCP tokens without INTERNAL_SERVICE_KEY "
            "or INTEGRATION_ENCRYPTION_KEY configured."
        )

    with _lock:
        if _ephemeral_key is None:
            logger.warning(
                "No INTERNAL_SERVICE_KEY or INTEGRATION_ENCRYPTION_KEY set; "
                "using an ephemeral in-process key for scoped MCP tokens."
            )
            _ephemeral_key = secrets.token_bytes(32)
        return _ephemeral_key


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode((encoded + padding).encode("ascii"))


def _prune_revoked_locked(now: float) -> None:
    expired = [jti for jti, exp in _revoked_jtis.items() if exp <= now]
    for jti in expired:
        _revoked_jtis.pop(jti, None)


def mint_mcp_scoped_token(
    tenant_id: str,
    *,
    ttl_sec: int = 1200,
) -> tuple[str, str, float]:
    """Mint a short-lived, single-tenant bearer token scoped to ``mcp``.

    Returns ``(token, jti, exp_timestamp)``.
    """
    if not tenant_id or not isinstance(tenant_id, str):
        raise ScopedTokenError("tenant_id is required to mint a scoped token.")

    now = time.time()
    exp = now + ttl_sec
    jti = secrets.token_hex(12)
    payload = {
        "sub": tenant_id,
        "scope": "mcp",
        "iat": int(now),
        "exp": exp,
        "jti": jti,
    }
    payload_b64 = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    key = _derive_signing_key()
    sig = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).digest()
    token = f"{SCOPED_TOKEN_PREFIX}{payload_b64}.{_b64url_encode(sig)}"
    return token, jti, exp


def revoke_mcp_scoped_token(jti: str, exp: float | None = None) -> None:
    """Revoke a previously minted scoped token by its ``jti``."""
    if not jti:
        return
    now = time.time()
    with _lock:
        _prune_revoked_locked(now)
        _revoked_jtis[jti] = exp if exp is not None else (now + 3600.0)


def verify_mcp_scoped_token(token: str) -> str:
    """Verify a ``vxs_`` MCP scoped token and return its bound ``tenant_id``."""
    if not token or not token.startswith(SCOPED_TOKEN_PREFIX):
        raise ScopedTokenError("Invalid scoped token prefix.")

    body = token[len(SCOPED_TOKEN_PREFIX) :]
    parts = body.split(".", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ScopedTokenError("Malformed scoped token.")

    payload_b64, sig_b64 = parts
    key = _derive_signing_key()
    expected_sig = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).digest()
    try:
        actual_sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise ScopedTokenError("Invalid scoped token signature encoding.") from exc

    if not hmac.compare_digest(actual_sig, expected_sig):
        raise ScopedTokenError("Invalid scoped token signature.")

    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise ScopedTokenError("Invalid scoped token payload.") from exc

    if not isinstance(payload, dict):
        raise ScopedTokenError("Scoped token payload must be an object.")
    if payload.get("scope") != "mcp":
        raise ScopedTokenError("Invalid token scope.")

    now = time.time()
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or exp <= now:
        raise ScopedTokenError("Scoped token has expired.")

    jti = payload.get("jti")
    if isinstance(jti, str):
        with _lock:
            _prune_revoked_locked(now)
            if jti in _revoked_jtis:
                raise ScopedTokenError("Scoped token has been revoked.")

    tenant_id = payload.get("sub")
    if not tenant_id or not isinstance(tenant_id, str):
        raise ScopedTokenError("Scoped token missing subject.")
    return tenant_id
