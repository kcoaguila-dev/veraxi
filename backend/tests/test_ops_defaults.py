"""Regression tests for self-host Docker Compose and SearXNG configuration defaults."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_searxng_settings_has_no_hardcoded_veraxi_secret_and_disables_image_proxy():
    settings_path = REPO_ROOT / "searxng" / "settings.yml"
    content = settings_path.read_text(encoding="utf-8")
    assert "myveraxisecretkey123" not in content
    assert 'secret_key: "ultrasecretkey"' in content
    assert "image_proxy: false" in content


def test_docker_compose_self_host_defaults():
    compose_path = REPO_ROOT / "docker-compose.yml"
    content = compose_path.read_text(encoding="utf-8")
    assert "WORKER_MODE=${WORKER_MODE:-inline}" in content
    assert "WORKER_MODE=${WORKER_MODE:-arq}" not in content
    assert "API_URL=${API_URL:-/api}" in content
    assert "API_URL=${API_URL:-https://api.veraxi.me/api}" not in content
