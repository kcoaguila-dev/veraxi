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

    priv, _ = generate_keypair()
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
