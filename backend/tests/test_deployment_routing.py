"""Static verification tests for production deployment routing (Slice 1)."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_caddyfile_strips_app_prefix_and_redirects_bare_app() -> None:
    caddyfile = (REPO_ROOT / "Caddyfile").read_text(encoding="utf-8")
    assert "redir /app /app/ 308" in caddyfile
    assert "handle_path /app/*" in caddyfile
    assert "handle /app*" not in caddyfile


def test_docker_compose_mounts_site_and_passes_base_href() -> None:
    compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "./docs/site:/srv/site:ro" in compose
    assert "BASE_HREF=${WEB_BASE_HREF:-/app/}" in compose


def test_app_dockerfile_uses_base_href_build_arg() -> None:
    dockerfile = (REPO_ROOT / "app" / "Dockerfile").read_text(encoding="utf-8")
    assert "ARG BASE_HREF=/app/" in dockerfile
    assert "--base-href=${BASE_HREF}" in dockerfile
