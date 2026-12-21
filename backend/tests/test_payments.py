"""Tests for recurring Stripe subscriptions, reliable webhook handling, and billing portal."""

from http import HTTPStatus
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.api_gateway import app, get_tenant_id


@pytest.fixture(autouse=True)
def _clear_overrides():
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def client():
    app.dependency_overrides[get_tenant_id] = lambda: "tenant-pro-1"
    app.state.redis = MagicMock(
        setex=AsyncMock(),
        delete=AsyncMock(),
    )
    return TestClient(app, raise_server_exceptions=False)


def test_checkout_uses_subscription_mode_and_sanitizes_errors(client):
    mock_stripe = MagicMock()
    mock_stripe.checkout.Session.create.return_value = MagicMock(
        url="https://checkout.stripe.com/c/pay/test"
    )
    mock_cfg = MagicMock(
        is_enterprise=True,
        stripe_api_key="sk_test_123",
        public_app_url="https://veraxi.me",
    )
    with (
        patch("backend.routes.payments.get_config", return_value=mock_cfg),
        patch("backend.routes.payments._get_stripe", return_value=mock_stripe),
    ):
        resp = client.post("/v1/payments/create-checkout-session", json={"plan": "monthly"})

    assert resp.status_code == HTTPStatus.OK
    assert resp.json()["checkout_url"] == "https://checkout.stripe.com/c/pay/test"
    _, kwargs = mock_stripe.checkout.Session.create.call_args
    assert kwargs["mode"] == "subscription"
    assert kwargs["line_items"][0]["price_data"]["recurring"]["interval"] == "month"


def test_checkout_error_does_not_leak_raw_stripe_exception(client):
    mock_stripe = MagicMock()
    mock_stripe.checkout.Session.create.side_effect = RuntimeError(
        "sk_live_secret_leak_internal_error"
    )
    mock_cfg = MagicMock(
        is_enterprise=True,
        stripe_api_key="sk_test_123",
        public_app_url="https://veraxi.me",
    )
    with (
        patch("backend.routes.payments.get_config", return_value=mock_cfg),
        patch("backend.routes.payments._get_stripe", return_value=mock_stripe),
    ):
        resp = client.post("/v1/payments/create-checkout-session", json={"plan": "monthly"})

    assert resp.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    assert "sk_live_secret_leak" not in resp.json()["detail"]


def test_webhook_activates_and_revokes_synchronously(client):
    mock_stripe = MagicMock()
    mock_cfg = MagicMock(
        is_enterprise=True,
        stripe_api_key="sk_test_123",
        stripe_webhook_secret="whsec_test",
        supabase_url="https://example.supabase.co",
        supabase_service_key="service-key",
    )

    mock_sb = MagicMock()
    mock_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock()

    # 1. Activation on checkout.session.completed
    mock_stripe.Webhook.construct_event.return_value = {
        "type": "checkout.session.completed",
        "data": {"object": {"client_reference_id": "tenant-pro-1", "customer": "cus_123"}},
    }
    with (
        patch("backend.routes.payments.get_config", return_value=mock_cfg),
        patch("backend.routes.payments._get_stripe", return_value=mock_stripe),
        patch("backend.routes.payments._create_supabase_client", return_value=mock_sb),
    ):
        resp = client.post(
            "/admin/stripe-webhook",
            headers={"stripe-signature": "sig"},
            content=b"{}",
        )
    assert resp.status_code == HTTPStatus.OK
    mock_sb.table.return_value.update.assert_called_with(
        {"is_subscribed": True, "stripe_customer_id": "cus_123"}
    )
    app.state.redis.setex.assert_awaited()

    # 2. Revocation on customer.subscription.deleted
    mock_stripe.Webhook.construct_event.return_value = {
        "type": "customer.subscription.deleted",
        "data": {"object": {"customer": "cus_123", "metadata": {"tenant_id": "tenant-pro-1"}}},
    }
    with (
        patch("backend.routes.payments.get_config", return_value=mock_cfg),
        patch("backend.routes.payments._get_stripe", return_value=mock_stripe),
        patch("backend.routes.payments._create_supabase_client", return_value=mock_sb),
    ):
        resp = client.post(
            "/admin/stripe-webhook",
            headers={"stripe-signature": "sig"},
            content=b"{}",
        )
    assert resp.status_code == HTTPStatus.OK
    mock_sb.table.return_value.update.assert_called_with({"is_subscribed": False})


def test_webhook_returns_500_when_db_update_fails_so_stripe_retries(client):
    mock_stripe = MagicMock()
    mock_stripe.Webhook.construct_event.return_value = {
        "type": "checkout.session.completed",
        "data": {"object": {"client_reference_id": "tenant-pro-1"}},
    }
    mock_cfg = MagicMock(
        is_enterprise=True,
        stripe_api_key="sk_test_123",
        stripe_webhook_secret="whsec_test",
        supabase_url="https://example.supabase.co",
        supabase_service_key="service-key",
    )
    with (
        patch("backend.routes.payments.get_config", return_value=mock_cfg),
        patch("backend.routes.payments._get_stripe", return_value=mock_stripe),
        patch(
            "backend.routes.payments._create_supabase_client",
            side_effect=RuntimeError("supabase timeout"),
        ),
    ):
        resp = client.post(
            "/admin/stripe-webhook",
            headers={"stripe-signature": "sig"},
            content=b"{}",
        )
    assert resp.status_code == HTTPStatus.INTERNAL_SERVER_ERROR


def test_subscribed_tenant_can_issue_offline_ed25519_license(client, monkeypatch):
    from backend.licensing import generate_keypair, verify_license

    priv, pub = generate_keypair()
    monkeypatch.setenv("VERAXI_LICENSE_PRIVATE_KEY_PEM", priv.decode("utf-8"))
    mock_cfg = MagicMock(
        is_enterprise=True,
        supabase_url="https://example.supabase.co",
        supabase_service_key="service-key",
    )
    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"is_subscribed": True}]
    )
    with (
        patch("backend.routes.payments.get_config", return_value=mock_cfg),
        patch("backend.routes.payments._create_supabase_client", return_value=mock_sb),
    ):
        resp = client.get("/v1/payments/license")

    assert resp.status_code == HTTPStatus.OK
    token = resp.json()["license_key"]
    status = verify_license(token, pub)
    assert status.valid is True
    assert status.sub == "tenant-pro-1"
    assert status.tier == "pro"
