"""Tests for vx license CLI commands and zero-Docker PR blast-radius gate."""

import subprocess
import sys
from pathlib import Path

CLI_SRC = Path(__file__).resolve().parents[2] / "packages" / "veraxi-cli" / "src"
if str(CLI_SRC) not in sys.path:
    sys.path.insert(0, str(CLI_SRC))

from backend.licensing import generate_keypair, sign_license
from veraxi.cli.license_cmd import (
    activate_license,
    deactivate_license,
    license_status,
)
from veraxi.cli.pr_gate import COMMENT_MARKER, run_pr_gate


def test_license_activate_status_and_deactivate(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("VERAXI_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("VERAXI_LICENSE_KEY", raising=False)

    assert license_status()["active"] is False

    priv, pub = generate_keypair()
    monkeypatch.setenv("VERAXI_LICENSE_PUBLIC_KEY_PEM", pub.decode("utf-8"))
    token = sign_license(
        {
            "sub": "indie@example.com",
            "tier": "pro",
            "max_repos": 5,
            "features": ["scip_multi_repo", "reachability_reports"],
            "exp": 2_500_000_000,
        },
        priv,
    )
    res = activate_license(token)
    assert res["activated"] is True
    assert res["tier"] == "pro"

    st = license_status(now=1_900_000_000)
    assert st["active"] is True
    assert st["tier"] == "pro"
    assert st["max_repos"] == 5

    deact = deactivate_license()
    assert deact["deactivated"] is True
    assert deact["removed_file"] is True
    assert license_status()["active"] is False


def test_pr_gate_renders_blast_radius_on_git_diff(tmp_path: Path):
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.email", "ci@example.com"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.name", "CI"],
        check=True,
        capture_output=True,
    )

    pkg = tmp_path / "app_pkg"
    pkg.mkdir()
    (pkg / "core.py").write_text("def compute(x):\n    return x + 1\n", encoding="utf-8")
    (pkg / "web.py").write_text(
        "from app_pkg.core import compute\n\ndef endpoint(x):\n    return compute(x)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "commit", "-m", "init"],
        check=True,
        capture_output=True,
    )

    # Modify core.py without committing -> diff vs HEAD
    (pkg / "core.py").write_text("def compute(x):\n    return x + 2\n", encoding="utf-8")

    out_md = tmp_path / "report.md"
    result = run_pr_gate(str(tmp_path), base_ref="HEAD", output_md=str(out_md), repo_name="acme/demo")
    assert COMMENT_MARKER in result["markdown"]
    assert "app_pkg.core.compute" in result["markdown"]
    assert out_md.is_file()


def test_forged_and_tampered_license_tokens_are_rejected(tmp_path: Path, monkeypatch):
    import base64
    import json

    import pytest

    monkeypatch.setenv("VERAXI_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("VERAXI_LICENSE_KEY", raising=False)

    priv, pub = generate_keypair()
    monkeypatch.setenv("VERAXI_LICENSE_PUBLIC_KEY_PEM", pub.decode("utf-8"))

    # 1. Forged token with fake signature
    admin_b64 = base64.urlsafe_b64encode(
        json.dumps({"sub": "attacker", "tier": "team", "exp": 2_900_000_000}).encode()
    ).rstrip(b"=").decode("ascii")
    forged = f"vxlic.{admin_b64}.ZmFrZQ"
    with pytest.raises(ValueError, match="invalid_signature"):
        activate_license(forged)

    monkeypatch.setenv("VERAXI_LICENSE_KEY", forged)
    st = license_status(now=1_900_000_000)
    assert st["active"] is False
    assert st["reason"] == "invalid_signature"

    # 2. 1-bit flip in valid signature or payload fails verification
    valid = sign_license(
        {"sub": "indie@example.com", "tier": "pro", "exp": 2_500_000_000},
        priv,
    )
    prefix, p_b64, s_b64 = valid.split(".")
    flipped_char = "A" if s_b64[0] != "A" else "B"
    tampered_sig = f"{prefix}.{p_b64}.{flipped_char}{s_b64[1:]}"
    monkeypatch.setenv("VERAXI_LICENSE_KEY", tampered_sig)
    assert license_status(now=1_900_000_000)["reason"] == "invalid_signature"

    flipped_p = "A" if p_b64[0] != "A" else "B"
    tampered_payload = f"{prefix}.{flipped_p}{p_b64[1:]}.{s_b64}"
    monkeypatch.setenv("VERAXI_LICENSE_KEY", tampered_payload)
    assert license_status(now=1_900_000_000)["active"] is False


def test_post_github_pr_comment_is_idempotent_patch_vs_post(monkeypatch):
    import io
    import json
    from unittest.mock import MagicMock

    from veraxi.cli.pr_gate import post_github_pr_comment

    calls: list[tuple[str, str]] = []

    def _make_resp(body_obj, status=200):
        raw = json.dumps(body_obj).encode("utf-8")
        cm = MagicMock()
        cm.__enter__.return_value = MagicMock(
            status=status, read=lambda: raw, readline=io.BytesIO(raw).readline
        )
        return cm

    # Case 1: existing comment with marker -> PATCH
    def _urlopen_existing(req, timeout=15):
        calls.append((req.get_method(), req.full_url))
        if req.get_method() == "GET":
            return _make_resp([{"id": 999, "body": f"{COMMENT_MARKER}\nold"}])
        return _make_resp({"id": 999}, status=200)

    monkeypatch.setattr("urllib.request.urlopen", _urlopen_existing)
    status = post_github_pr_comment(
        repo_full_name="acme/demo", pr_number=42, body=f"{COMMENT_MARKER}\nnew", github_token="tok"
    )
    assert status == 200
    assert calls == [
        ("GET", "https://api.github.com/repos/acme/demo/issues/42/comments?per_page=100"),
        ("PATCH", "https://api.github.com/repos/acme/demo/issues/comments/999"),
    ]

    # Case 2: no existing comment -> POST
    calls.clear()

    def _urlopen_none(req, timeout=15):
        calls.append((req.get_method(), req.full_url))
        if req.get_method() == "GET":
            return _make_resp([{"id": 111, "body": "unrelated comment"}])
        return _make_resp({"id": 222}, status=201)

    monkeypatch.setattr("urllib.request.urlopen", _urlopen_none)
    status2 = post_github_pr_comment(
        repo_full_name="acme/demo", pr_number=42, body=f"{COMMENT_MARKER}\nnew", github_token="tok"
    )
    assert status2 == 201
    assert calls == [
        ("GET", "https://api.github.com/repos/acme/demo/issues/42/comments?per_page=100"),
        ("POST", "https://api.github.com/repos/acme/demo/issues/42/comments"),
    ]


def test_action_yml_uses_action_path_pr_number_and_shallow_fetch():
    repo_root = Path(__file__).resolve().parents[2]
    action_yml = (repo_root / ".github" / "actions" / "veraxi-pr-gate" / "action.yml").read_text(
        encoding="utf-8"
    )
    assert "github.action_path }}/../../../packages/veraxi-cli/src" in action_yml
    assert "github.event.pull_request.number" in action_yml
    assert "git fetch --no-tags --depth=50" in action_yml
    assert 'PYTHONPATH="./packages/veraxi-cli' not in action_yml


def test_license_fails_closed_without_public_key_and_blocks_rfc8032_test_key(
    tmp_path: Path, monkeypatch
):
    import pytest
    import veraxi.cli.license_cmd as license_cmd_mod

    monkeypatch.setenv("VERAXI_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("VERAXI_LICENSE_PUBLIC_KEY_PEM", raising=False)
    monkeypatch.delenv("VERAXI_LICENSE_KEY", raising=False)

    # Embedded production public key must be configured and not the RFC 8032 test key
    assert license_cmd_mod.DEFAULT_PUBLIC_KEY_PEM is not None

    priv, _ = generate_keypair()
    token = sign_license(
        {"sub": "indie@example.com", "tier": "pro", "exp": 2_500_000_000},
        priv,
    )

    # Random key must fail against the embedded production public key
    with pytest.raises(ValueError, match="invalid_signature"):
        activate_license(token)

    # When DEFAULT_PUBLIC_KEY_PEM is unset, activation & status must fail closed
    monkeypatch.setattr(license_cmd_mod, "DEFAULT_PUBLIC_KEY_PEM", None)
    with pytest.raises(ValueError, match="public_key_not_configured"):
        activate_license(token)
    monkeypatch.setenv("VERAXI_LICENSE_KEY", token)
    st = license_status(now=1_900_000_000)
    assert st["active"] is False
    assert st["reason"] == "public_key_not_configured"

    # RFC 8032 Test Vector #1 public key must always be rejected
    rfc_test_pub = (
        "-----BEGIN PUBLIC KEY-----\n"
        "MCowBQYDK2VwAyEA11qYAYKxCrfVS/7TyWQHOg7hcvPapiMlrwIaaPcHURo=\n"
        "-----END PUBLIC KEY-----\n"
    )
    monkeypatch.setenv("VERAXI_LICENSE_PUBLIC_KEY_PEM", rfc_test_pub)
    st_rfc = license_status(now=1_900_000_000)
    assert st_rfc["active"] is False
    assert st_rfc["reason"] == "disallowed_test_public_key"
