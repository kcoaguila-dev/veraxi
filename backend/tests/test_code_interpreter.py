"""Security and resource-cap tests for backend/code_interpreter/main.py and compose isolation."""

from __future__ import annotations

from pathlib import Path

import yaml
from fastapi.testclient import TestClient


def _load_ci_app():
    from backend.code_interpreter.main import app

    return app


def test_code_interpreter_fails_closed_when_secret_unset(monkeypatch):
    monkeypatch.delenv("CODE_INTERPRETER_SECRET", raising=False)
    monkeypatch.delenv("CODE_INTERPRETER_ALLOW_UNAUTHENTICATED", raising=False)

    client = TestClient(_load_ci_app())
    resp = client.post("/execute", json={"code": "print('hi')"})
    assert resp.status_code == 503


def test_code_interpreter_enforces_bearer_secret(monkeypatch):
    monkeypatch.setenv("CODE_INTERPRETER_SECRET", "super-secret-ci-token")
    monkeypatch.delenv("CODE_INTERPRETER_ALLOW_UNAUTHENTICATED", raising=False)

    client = TestClient(_load_ci_app())
    unauth = client.post("/execute", json={"code": "print('hi')"})
    assert unauth.status_code == 401

    wrong = client.post(
        "/execute",
        json={"code": "print('hi')"},
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert wrong.status_code == 401

    ok = client.post(
        "/execute",
        json={"code": "print('hello-sandbox')"},
        headers={"Authorization": "Bearer super-secret-ci-token"},
    )
    assert ok.status_code == 200
    assert "hello-sandbox" in ok.json()["stdout"]
    assert ok.json()["exit_code"] == 0


def test_code_interpreter_streams_and_caps_runaway_output(monkeypatch):
    monkeypatch.setenv("CODE_INTERPRETER_SECRET", "cap-secret")
    monkeypatch.delenv("CODE_INTERPRETER_ALLOW_UNAUTHENTICATED", raising=False)

    client = TestClient(_load_ci_app())
    # Emits ~5 MB of stdout; must be capped incrementally without OOMing.
    resp = client.post(
        "/execute",
        json={"code": "print('A' * 5_000_000)", "timeout": 10},
        headers={"Authorization": "Bearer cap-secret"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["stdout"].encode("utf-8")) <= 65_536 + 64
    assert "truncated" in body["stdout"].lower()


def test_docker_compose_isolates_code_interpreter_network():
    compose_path = Path(__file__).resolve().parents[2] / "docker-compose.yml"
    compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))

    networks = compose.get("networks", {})
    assert "sandbox_net" in networks
    assert networks["sandbox_net"].get("internal") is True

    services = compose["services"]
    ci_nets = set(services["code_interpreter"].get("networks", []))
    assert ci_nets == {"sandbox_net"}

    for data_svc in ("redis", "qdrant", "neo4j"):
        svc_nets = set(services[data_svc].get("networks", []))
        assert "sandbox_net" not in svc_nets
