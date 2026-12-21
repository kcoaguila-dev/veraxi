"""Offline Ed25519 license key signing and verification (zero-COGS monetization)."""

from backend.licensing.ed25519_license import (
    LicenseStatus,
    generate_keypair,
    has_feature,
    sign_license,
    verify_license,
)

__all__ = [
    "LicenseStatus",
    "generate_keypair",
    "has_feature",
    "sign_license",
    "verify_license",
]
