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

TOKEN_PREFIX = "vxlic"


def _license_file() -> Path:
    base = Path(os.environ.get("VERAXI_CONFIG_DIR") or (Path.home() / ".veraxi"))
    return base / "license.key"


def _decode_payload_unverified(token: str) -> dict[str, Any] | None:
    parts = token.strip().split(".")
    if len(parts) != 3 or parts[0] != TOKEN_PREFIX:
        return None
    try:
        padding = "=" * (-len(parts[1]) % 4)
        raw = base64.urlsafe_b64decode(parts[1] + padding)
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return None


def get_active_license_token() -> str | None:
    env_tok = os.environ.get("VERAXI_LICENSE_KEY", "").strip()
    if env_tok:
        return env_tok
    lic_path = _license_file()
    if lic_path.is_file():
        return lic_path.read_text(encoding="utf-8").strip() or None
    return None


def activate_license(token: str) -> dict[str, Any]:
    """Persist a ``vxlic.*`` license key locally with 0600 permissions."""
    cleaned = token.strip()
    payload = _decode_payload_unverified(cleaned)
    if payload is None:
        raise ValueError("Invalid license format. Expected 'vxlic.<payload>.<signature>'.")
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


def license_status(now: int | None = None) -> dict[str, Any]:
    """Inspect active license tier and expiry (env var or local file)."""
    token = get_active_license_token()
    if not token:
        return {"active": False, "tier": "community", "reason": "no_license_configured"}
    payload = _decode_payload_unverified(token)
    if payload is None:
        return {"active": False, "tier": "community", "reason": "malformed_token"}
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
