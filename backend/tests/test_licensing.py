"""Tests for offline Ed25519 license key signing and verification (PR 2.1)."""

from backend.licensing import (
    generate_keypair,
    has_feature,
    sign_license,
    verify_license,
)


def test_sign_and_verify_valid_license():
    priv, pub = generate_keypair()
    token = sign_license(
        {
            "sub": "team@example.com",
            "tier": "team",
            "max_repos": 5,
            "features": ["pr_bot", "vex_gates", "scip_multi_repo"],
            "exp": 2_000_000_000,
            "grace_days": 14,
        },
        priv,
    )
    status = verify_license(token, pub, now=1_900_000_000)
    assert status.valid is True
    assert status.tier == "team"
    assert status.max_repos == 5
    assert status.in_grace_period is False
    assert has_feature(status, "pr_bot") is True
    assert has_feature(status, "enterprise_sso") is False


def test_tampered_payload_or_wrong_key_is_rejected():
    priv, pub = generate_keypair()
    _, other_pub = generate_keypair()
    token = sign_license(
        {"sub": "dev@example.com", "tier": "pro", "features": ["reachability_reports"], "exp": 2_000_000_000},
        priv,
    )
    # Wrong public key
    assert verify_license(token, other_pub, now=1_900_000_000).reason == "invalid_signature"
    # Tampered payload segment
    prefix, payload_b64, sig_b64 = token.split(".")
    tampered = f"{prefix}.{payload_b64[:-1]}A.{sig_b64}"
    assert verify_license(tampered, pub, now=1_900_000_000).valid is False


def test_grace_period_and_hard_expiry():
    priv, pub = generate_keypair()
    exp = 1_800_000_000
    token = sign_license(
        {"sub": "dev@example.com", "tier": "pro", "features": ["reachability_reports"], "exp": exp, "grace_days": 14},
        priv,
    )
    # 5 days after expiry -> valid, in grace period
    grace_status = verify_license(token, pub, now=exp + 5 * 86400)
    assert grace_status.valid is True
    assert grace_status.in_grace_period is True
    assert grace_status.reason == "grace_period"

    # 15 days after expiry -> rejected
    expired_status = verify_license(token, pub, now=exp + 15 * 86400)
    assert expired_status.valid is False
    assert expired_status.reason == "expired"
