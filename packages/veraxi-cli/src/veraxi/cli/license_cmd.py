"""Offline license management commands for the ``vx`` CLI (activate/status/deactivate).

Stores the signed ``vxlic.<payload>.<sig>`` key in ``~/.veraxi/license.key``
(0600 permissions) or reads ``VERAXI_LICENSE_KEY`` in CI environments.
"""

from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path
from typing import Any

from .ed25519_verify import parse_ed25519_public_key_pem, verify_ed25519

TOKEN_PREFIX = "vxlic"

# Production Ed25519 public key (overrideable via VERAXI_LICENSE_PUBLIC_KEY_PEM).
DEFAULT_PUBLIC_KEY_PEM: bytes | None = (
    b"-----BEGIN PUBLIC KEY-----\n"
    b"MCowBQYDK2VwAyEAksX5VifYScKLzitiaAisypbV/Q0UwPh4/CgwbI03Lz0=\n"
    b"-----END PUBLIC KEY-----\n"
)

# Explicitly block RFC 8032 Test Vector #1 (publicly known private key).
_RFC8032_TEST_PUBKEY_BYTES = bytes.fromhex(
    "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
)


def _license_file() -> Path:
    base = Path(os.environ.get("VERAXI_CONFIG_DIR") or (Path.home() / ".veraxi"))
    return base / "license.key"


def _resolve_public_key_pem(public_key_pem: bytes | None = None) -> bytes | None:
    if public_key_pem is not None:
        return public_key_pem
    env_pem = os.environ.get("VERAXI_LICENSE_PUBLIC_KEY_PEM", "").strip()
    if env_pem:
        return env_pem.replace("\\n", "\n").encode("utf-8")
    return DEFAULT_PUBLIC_KEY_PEM


def _b64u_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def verify_token(
    token: str, public_key_pem: bytes | None = None
) -> tuple[dict[str, Any] | None, str]:
    """Cryptographically verify a ``vxlic.<payload>.<sig>`` token.

    Returns ``(payload_dict, "ok")`` when the Ed25519 signature and JSON payload
    are valid, or ``(None, reason)`` otherwise.
    """
    parts = token.strip().split(".")
    if len(parts) != 3 or parts[0] != TOKEN_PREFIX:
        return None, "malformed_token"
    try:
        raw_payload = _b64u_decode(parts[1])
        signature = _b64u_decode(parts[2])
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError):
        return None, "invalid_encoding"
    pem = _resolve_public_key_pem(public_key_pem)
    if not pem:
        return None, "public_key_not_configured"
    try:
        pub_key_32 = parse_ed25519_public_key_pem(pem)
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError):
        return None, "invalid_public_key"
    if pub_key_32 == _RFC8032_TEST_PUBKEY_BYTES:
        return None, "disallowed_test_public_key"
    if not verify_ed25519(pub_key_32, raw_payload, signature):
        return None, "invalid_signature"
    try:
        payload = json.loads(raw_payload.decode("utf-8"))
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError):
        return None, "invalid_payload"
    if not isinstance(payload, dict):
        return None, "invalid_payload"
    return payload, "ok"


def get_active_license_token() -> str | None:
    env_tok = os.environ.get("VERAXI_LICENSE_KEY", "").strip()
    if env_tok:
        return env_tok
    lic_path = _license_file()
    if lic_path.is_file():
        return lic_path.read_text(encoding="utf-8").strip() or None
    return None


def activate_license(
    token: str, *, public_key_pem: bytes | None = None
) -> dict[str, Any]:
    """Verify and persist a ``vxlic.*`` license key locally with 0600 permissions."""
    cleaned = token.strip()
    payload, reason = verify_token(cleaned, public_key_pem=public_key_pem)
    if payload is None:
        raise ValueError(
            f"Invalid license token ({reason}). Expected a validly signed 'vxlic.<payload>.<signature>'."
        )
    lic_path = _license_file()
    lic_path.parent.mkdir(parents=True, exist_ok=True)
    lic_path.write_text(cleaned + "\n", encoding="utf-8")
    try:
        os.chmod(lic_path, 0o600)
    except OSError:
        pass
    return {
        "activated": True,
        "tier": payload.get("tier", "pro"),
        "sub": payload.get("sub", ""),
        "max_repos": payload.get("max_repos", 1),
        "path": str(lic_path),
    }


def deactivate_license() -> dict[str, Any]:
    """Remove the locally stored license key (reverse state)."""
    lic_path = _license_file()
    removed = False
    if lic_path.is_file():
        lic_path.unlink()
        removed = True
    return {"deactivated": True, "removed_file": removed, "path": str(lic_path)}


def license_status(
    now: int | None = None, *, public_key_pem: bytes | None = None
) -> dict[str, Any]:
    """Inspect active license tier and expiry (env var or local file)."""
    token = get_active_license_token()
    if not token:
        return {"active": False, "tier": "community", "reason": "no_license_configured"}
    payload, reason = verify_token(token, public_key_pem=public_key_pem)
    if payload is None:
        return {"active": False, "tier": "community", "reason": reason}
    current_ts = int(time.time()) if now is None else int(now)
    exp = int(payload.get("exp", 0))
    grace_days = int(payload.get("grace_days", 14))
    expired = exp <= 0 or current_ts > exp + grace_days * 86400
    return {
        "active": not expired,
        "tier": str(payload.get("tier", "pro")),
        "sub": str(payload.get("sub", "")),
        "max_repos": int(payload.get("max_repos", 1)),
        "features": list(payload.get("features", [])),
        "expires_at": exp,
        "in_grace_period": (not expired) and current_ts > exp,
        "reason": "expired" if expired else "ok",
    }
