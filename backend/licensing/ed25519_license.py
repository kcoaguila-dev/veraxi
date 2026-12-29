"""Offline Ed25519 license key signing and verification.

Token format:
    ``vxlic.<base64url(canonical_json_payload)>.<base64url(ed25519_signature)>``

Private keys live strictly offline or in the payment-webhook issuer; clients
and CI runners verify tokens locally with the embedded public key at $0 COGS.
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

TOKEN_PREFIX = "vxlic"
DEFAULT_GRACE_DAYS = 14


@dataclass(frozen=True)
class LicenseStatus:
    """Result of verifying an offline Ed25519 license token."""

    valid: bool
    tier: str = "community"
    sub: str = ""
    features: tuple[str, ...] = ()
    max_repos: int = 1
    expires_at: int = 0
    in_grace_period: bool = False
    reason: str = "ok"


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def generate_keypair() -> tuple[bytes, bytes]:
    """Generate a fresh ``(private_pem, public_pem)`` Ed25519 keypair."""
    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key()
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_pem = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return priv_pem, pub_pem


def sign_license(payload: dict[str, Any], private_key_pem: bytes) -> str:
    """Sign a license payload dict into a compact ``vxlic.<payload>.<sig>`` token."""
    key = serialization.load_pem_private_key(private_key_pem, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise TypeError("Expected an Ed25519 private key.")
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = key.sign(canonical)
    return f"{TOKEN_PREFIX}.{_b64u_encode(canonical)}.{_b64u_encode(sig)}"


def verify_license(
    token: str | None,
    public_key_pem: bytes,
    *,
    now: int | None = None,
) -> LicenseStatus:
    """Verify an offline license token without network access."""
    if not token or not isinstance(token, str):
        return LicenseStatus(valid=False, reason="missing_token")

    parts = token.strip().split(".")
    if len(parts) != 3 or parts[0] != TOKEN_PREFIX:
        return LicenseStatus(valid=False, reason="malformed_token")

    try:
        raw_payload = _b64u_decode(parts[1])
        signature = _b64u_decode(parts[2])
    except (ValueError, TypeError, IndexError):
        return LicenseStatus(valid=False, reason="invalid_encoding")

    key = serialization.load_pem_public_key(public_key_pem)
    if not isinstance(key, Ed25519PublicKey):
        raise TypeError("Expected an Ed25519 public key.")

    try:
        key.verify(signature, raw_payload)
    except InvalidSignature:
        return LicenseStatus(valid=False, reason="invalid_signature")

    try:
        payload = json.loads(raw_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
        return LicenseStatus(valid=False, reason="invalid_payload")

    current_ts = int(time.time()) if now is None else int(now)
    exp = int(payload.get("exp", 0))
    grace_days = int(payload.get("grace_days", DEFAULT_GRACE_DAYS))
    grace_end = exp + (grace_days * 86400)

    if exp <= 0 or current_ts > grace_end:
        return LicenseStatus(
            valid=False,
            tier=str(payload.get("tier", "community")),
            sub=str(payload.get("sub", "")),
            expires_at=exp,
            reason="expired",
        )

    in_grace = current_ts > exp
    features = tuple(str(f) for f in payload.get("features", ()))
    return LicenseStatus(
        valid=True,
        tier=str(payload.get("tier", "pro")),
        sub=str(payload.get("sub", "")),
        features=features,
        max_repos=int(payload.get("max_repos", 1)),
        expires_at=exp,
        in_grace_period=in_grace,
        reason="grace_period" if in_grace else "ok",
    )


def has_feature(status: LicenseStatus, feature: str) -> bool:
    """Return True if ``status`` is valid and grants ``feature``."""
    return status.valid and (feature in status.features or "*" in status.features)
