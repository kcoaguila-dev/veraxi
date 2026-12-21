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
    mock_sb.table.return_value.update.assert_called_with(
        {"is_subscribed": False, "subscription_tier": "community"}
    )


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


def test_webhook_invoice_payment_failed_resolves_tenant_by_customer_id(client):
    mock_stripe = MagicMock()
    mock_cfg = MagicMock(
        is_enterprise=True,
        stripe_api_key="sk_test_123",
        stripe_webhook_secret="whsec_test",
        supabase_url="https://example.supabase.co",
        supabase_service_key="service-key",
    )
    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"id": "tenant-from-customer"}]
    )
    mock_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock()

    mock_stripe.Webhook.construct_event.return_value = {
        "type": "invoice.payment_failed",
        "data": {"object": {"customer": "cus_123"}},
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
    mock_sb.table.return_value.update.return_value.eq.assert_called_with(
        "id", "tenant-from-customer"
    )
    app.state.redis.setex.assert_awaited_with(
        "tenant:tenant-from-customer:subscription_status", 86400, "false"
    )


def test_checkout_supports_pro_annual_and_team_monthly_plans(client):
    mock_stripe = MagicMock()
    mock_stripe.checkout.Session.create.return_value = MagicMock(
        url="https://checkout.stripe.com/c/pay/plan"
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
        resp_pro = client.post(
            "/v1/payments/create-checkout-session", json={"plan": "pro_annual"}
        )
        assert resp_pro.status_code == HTTPStatus.OK
        _, kwargs_pro = mock_stripe.checkout.Session.create.call_args
        assert kwargs_pro["line_items"][0]["price_data"]["unit_amount"] == 9900
        assert kwargs_pro["line_items"][0]["price_data"]["recurring"]["interval"] == "year"

        resp_team = client.post(
            "/v1/payments/create-checkout-session", json={"plan": "team_monthly"}
        )
        assert resp_team.status_code == HTTPStatus.OK
        _, kwargs_team = mock_stripe.checkout.Session.create.call_args
        assert kwargs_team["line_items"][0]["price_data"]["unit_amount"] == 4900
        assert kwargs_team["line_items"][0]["price_data"]["recurring"]["interval"] == "month"


def test_users_billing_migration_declares_stripe_customer_id():
    from pathlib import Path

    migration = Path(__file__).resolve().parents[1] / "migrations" / "009_users_billing.sql"
    assert migration.is_file()
    sql = migration.read_text(encoding="utf-8")
    assert "stripe_customer_id" in sql
    assert "subscription_tier" in sql
    assert "idx_users_stripe_customer_id" in sql
    assert "handle_new_auth_user" in sql
    assert "SET search_path = ''" in sql
    assert "ON CONFLICT (id) DO NOTHING" in sql


def test_api_prefixed_payment_routes_and_webhook_status_normalization(client):
    mock_stripe = MagicMock()
    mock_stripe.checkout.Session.create.return_value = MagicMock(
        url="https://checkout.stripe.com/c/pay/api-prefixed"
    )
    mock_cfg = MagicMock(
        is_enterprise=True,
        stripe_api_key="sk_test_123",
        stripe_webhook_secret="whsec_test",
        public_app_url="https://veraxi.me",
        supabase_url="https://example.supabase.co",
        supabase_service_key="service-key",
    )
    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[
            {
                "is_subscribed": True,
                "subscription_tier": "team",
                "subscription_status": "active",
                "current_period_end": "2030-01-01T00:00:00+00:00",
                "stripe_customer_id": "cus_999",
            }
        ]
    )
    mock_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock()

    with (
        patch("backend.routes.payments.get_config", return_value=mock_cfg),
        patch("backend.routes.payments._get_stripe", return_value=mock_stripe),
        patch("backend.routes.payments._create_supabase_client", return_value=mock_sb),
    ):
        resp = client.post(
            "/api/v1/payments/create-checkout-session", json={"plan": "pro_annual"}
        )
        assert resp.status_code == HTTPStatus.OK
        _, kwargs = mock_stripe.checkout.Session.create.call_args
        assert kwargs["success_url"] == "https://veraxi.me/app/#/checkout?success=true"
        assert kwargs["cancel_url"] == "https://veraxi.me/app/#/checkout?canceled=true"

        st_resp = client.get("/api/v1/payments/status")
        assert st_resp.status_code == HTTPStatus.OK
        assert st_resp.json()["tier"] == "team"
        assert st_resp.json()["has_customer"] is True

        # Webhook normalizes checkout "complete" -> "active" and persists current_period_end
        mock_stripe.Webhook.construct_event.return_value = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "client_reference_id": "tenant-pro-1",
                    "customer": "cus_999",
                    "status": "complete",
                    "metadata": {"tier": "pro"},
                    "current_period_end": 1893456000,
                }
            },
        }
        wh_resp = client.post(
            "/api/admin/stripe-webhook",
            headers={"stripe-signature": "sig"},
            content=b"{}",
        )
        assert wh_resp.status_code == HTTPStatus.OK
        mock_sb.table.return_value.update.assert_called_with(
            {
                "is_subscribed": True,
                "stripe_customer_id": "cus_999",
                "subscription_tier": "pro",
                "subscription_status": "active",
                "current_period_end": "2030-01-01T00:00:00+00:00",
            }
        )


def test_webhook_upserts_user_row_when_update_affects_zero_rows(client):
    mock_stripe = MagicMock()
    mock_cfg = MagicMock(
        is_enterprise=True,
        stripe_api_key="sk_test_123",
        stripe_webhook_secret="whsec_test",
        supabase_url="https://example.supabase.co",
        supabase_service_key="service-key",
    )
    mock_sb = MagicMock()
    # Simulate Postgres UPDATE matching 0 rows for a brand-new user
    mock_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[]
    )
    mock_sb.table.return_value.upsert.return_value.execute.return_value = MagicMock(
        data=[{"id": "new-tenant"}]
    )

    mock_stripe.Webhook.construct_event.return_value = {
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "client_reference_id": "new-tenant",
                "customer": "cus_new",
            }
        },
    }
    with (
        patch("backend.routes.payments.get_config", return_value=mock_cfg),
        patch("backend.routes.payments._get_stripe", return_value=mock_stripe),
        patch("backend.routes.payments._create_supabase_client", return_value=mock_sb),
    ):
        resp = client.post(
            "/api/admin/stripe-webhook",
            headers={"stripe-signature": "sig"},
            content=b"{}",
        )

    assert resp.status_code == HTTPStatus.OK
    mock_sb.table.return_value.upsert.assert_called_once_with(
        {
            "id": "new-tenant",
            "is_subscribed": True,
            "stripe_customer_id": "cus_new",
        },
        on_conflict="id",
    )
