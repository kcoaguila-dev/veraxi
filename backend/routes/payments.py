"""Modular payment endpoints — optional Stripe billing plugin for Enterprise/SaaS deployments.

In self-hosted / OSS mode (IS_ENTERPRISE=false or no STRIPE_API_KEY), routes
gracefully return 501 Not Implemented and never import `stripe` or `supabase`
at module load time.
"""

import asyncio
from datetime import UTC, datetime
import logging
from typing import Any

import sentry_sdk
from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel

from backend.config import get_config

logger = logging.getLogger(__name__)


class CheckoutSessionRequest(BaseModel):
    plan: str


def _get_stripe() -> Any:
    """Lazy-import stripe so OSS/self-hosted installs don't require it at startup."""
    try:
        import stripe  # type: ignore[import-not-found]

        return stripe
    except ImportError as exc:
        raise HTTPException(
            status_code=501,
            detail="Stripe SDK is not installed in this environment.",
        ) from exc


def _verify_stripe_signature(
    payload: bytes, sig_header: str | None, webhook_secret: str
) -> dict[str, Any]:
    if not sig_header:
        raise HTTPException(status_code=400, detail="Missing Stripe signature")
    stripe = _get_stripe()
    try:
        return stripe.Webhook.construct_event(payload, sig_header, webhook_secret)
    except ValueError as exc:
        logger.error("Invalid Stripe payload")
        raise HTTPException(status_code=400, detail="Invalid payload") from exc
    except stripe.error.SignatureVerificationError as exc:
        logger.error("Invalid Stripe signature")
        raise HTTPException(status_code=400, detail="Invalid signature") from exc


def _create_supabase_client(config: Any) -> Any:
    """Create a Supabase service-role client (seam for tests)."""
    from supabase import create_client

    return create_client(config.supabase_url, config.supabase_service_key)


_PLAN_CATALOG: dict[str, dict[str, Any]] = {
    "pro_annual": {
        "name": "Veraxi Pro Indie Annual",
        "unit_amount": 9900,
        "interval": "year",
        "tier": "pro",
        "max_repos": 5,
    },
    "team_monthly": {
        "name": "Veraxi Team CI Monthly",
        "unit_amount": 4900,
        "interval": "month",
        "tier": "team",
        "max_repos": 5,
    },
    "team_annual": {
        "name": "Veraxi Team CI Annual",
        "unit_amount": 49000,
        "interval": "year",
        "tier": "team",
        "max_repos": 5,
    },
    # Legacy aliases kept for backward compatibility with existing Flutter callers.
    "monthly": {
        "name": "Veraxi Pro Monthly",
        "unit_amount": 1900,
        "interval": "month",
        "tier": "pro",
        "max_repos": 5,
    },
    "annual": {
        "name": "Veraxi Pro Annual",
        "unit_amount": 19000,
        "interval": "year",
        "tier": "pro",
        "max_repos": 5,
    },
}

_TIER_MAX_REPOS: dict[str, int] = {
    "pro": 5,
    "team": 5,
}


def _resolve_plan_spec(plan: str) -> dict[str, Any]:
    return _PLAN_CATALOG.get(plan, _PLAN_CATALOG["monthly"])


async def _set_tenant_subscription(
    tenant_id: str | None,
    subscribed: bool,
    config: Any,
    redis: Any,
    *,
    stripe_customer_id: str | None = None,
    subscription_tier: str | None = None,
    subscription_status: str | None = None,
    current_period_end: str | None = None,
) -> None:
    """Persist subscription state synchronously so Stripe retries on failure."""
    if not tenant_id:
        return

    payload: dict[str, Any] = {"is_subscribed": subscribed}
    if stripe_customer_id:
        payload["stripe_customer_id"] = stripe_customer_id
    if subscription_tier:
        payload["subscription_tier"] = subscription_tier
    if subscription_status:
        payload["subscription_status"] = subscription_status
    if current_period_end:
        payload["current_period_end"] = current_period_end

    def _update_db() -> None:
        supabase_client = _create_supabase_client(config)
        res = (
            supabase_client.table("users")
            .update(payload)
            .eq("id", tenant_id)
            .execute()
        )
        # If the user row does not exist yet on activation, upsert so paying
        # customers never silently get 0 rows updated.
        if (
            subscribed
            and isinstance(getattr(res, "data", None), list)
            and len(res.data) == 0
        ):
            supabase_client.table("users").upsert(
                {"id": tenant_id, **payload}, on_conflict="id"
            ).execute()

    await asyncio.to_thread(_update_db)
    logger.info("Database updated: user %s is_subscribed=%s.", tenant_id, subscribed)
    if redis is not None:
        await redis.setex(
            f"tenant:{tenant_id}:subscription_status",
            86400,
            "true" if subscribed else "false",
        )


def _normalize_subscription_status(event_type: str, obj: dict[str, Any]) -> str | None:
    """Map Stripe object statuses to normalized subscription_status values."""
    raw_status = obj.get("status")
    if not raw_status:
        return None
    if event_type == "checkout.session.completed":
        return "active"
    if event_type == "customer.subscription.deleted":
        return "canceled"
    if event_type == "invoice.payment_failed":
        return "past_due"
    return str(raw_status)


def _extract_current_period_end(obj: dict[str, Any]) -> str | None:
    """Convert Stripe Unix current_period_end into an ISO-8601 UTC timestamp."""
    raw_ts = obj.get("current_period_end")
    if raw_ts is None:
        items = (obj.get("items") or {}).get("data") or []
        if items and isinstance(items[0], dict):
            raw_ts = items[0].get("current_period_end")
    if isinstance(raw_ts, (int, float)) and raw_ts > 0:
        return datetime.fromtimestamp(int(raw_ts), tz=UTC).isoformat()
    return None


def _checkout_redirect_base(config: Any) -> str:
    base_url = getattr(config, "public_app_url", "http://localhost:3000").rstrip("/")
    if base_url.endswith("/app"):
        return f"{base_url}/#/checkout"
    return f"{base_url}/app/#/checkout"


def _extract_event_metadata(obj: dict[str, Any]) -> dict[str, Any]:
    """Return the most specific metadata dict attached to a Stripe event object."""
    for candidate in (
        obj.get("metadata"),
        (obj.get("subscription_details") or {}).get("metadata"),
        ((obj.get("parent") or {}).get("subscription_details") or {}).get("metadata"),
    ):
        if isinstance(candidate, dict) and candidate:
            return candidate
    return {}


def _extract_event_tenant_id(obj: dict[str, Any]) -> str | None:
    metadata = _extract_event_metadata(obj)
    return obj.get("client_reference_id") or metadata.get("tenant_id")


def _extract_event_tier(obj: dict[str, Any]) -> str | None:
    metadata = _extract_event_metadata(obj)
    tier = metadata.get("tier")
    return str(tier) if tier else None


def _resolve_tenant_id_by_customer(customer_id: str | None, config: Any) -> str | None:
    """Fallback lookup by stripe_customer_id when a webhook omits metadata.tenant_id."""
    if not customer_id:
        return None
    sb = _create_supabase_client(config)
    res = (
        sb.table("users")
        .select("id")
        .eq("stripe_customer_id", customer_id)
        .execute()
    )
    if res.data:
        return res.data[0].get("id")
    return None


def register_payment_routes(
    app_router: Any,
    get_tenant_id: Any,
    verify_infrastructure_access: Any,
    limiter: Any,
    config: Any,
) -> None:
    """Register payment routes with modular enterprise/self-hosted guards."""

    @app_router.post("/api/v1/payments/create-checkout-session")
    @app_router.post("/v1/payments/create-checkout-session", include_in_schema=False)
    async def create_checkout_session(
        request: CheckoutSessionRequest, tenant_id: str = Depends(get_tenant_id)
    ) -> dict[str, Any]:
        active_config = get_config()
        if (
            not getattr(active_config, "is_enterprise", False)
            or not active_config.stripe_api_key
        ):
            raise HTTPException(
                status_code=501,
                detail="Billing is disabled in self-hosted / non-enterprise mode.",
            )
        stripe = _get_stripe()
        stripe.api_key = active_config.stripe_api_key
        checkout_base = _checkout_redirect_base(active_config)
        try:
            plan_spec = _resolve_plan_spec(request.plan)
            unit_amount = plan_spec["unit_amount"]
            plan_name = plan_spec["name"]
            interval = plan_spec["interval"]
            tier = plan_spec["tier"]

            def _create_session():
                return stripe.checkout.Session.create(
                    line_items=[
                        {
                            "price_data": {
                                "currency": "usd",
                                "product_data": {"name": plan_name},
                                "unit_amount": unit_amount,
                                "recurring": {"interval": interval},
                            },
                            "quantity": 1,
                        }
                    ],
                    mode="subscription",
                    metadata={"tenant_id": tenant_id, "tier": tier, "plan": request.plan},
                    subscription_data={
                        "metadata": {
                            "tenant_id": tenant_id,
                            "tier": tier,
                            "plan": request.plan,
                        }
                    },
                    success_url=f"{checkout_base}?success=true",
                    cancel_url=f"{checkout_base}?canceled=true",
                    client_reference_id=tenant_id,
                )

            session = await asyncio.to_thread(_create_session)
            return {"checkout_url": session.url}
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.error("Stripe checkout session creation failed: %s", e)
            raise HTTPException(
                status_code=500, detail="Failed to create checkout session."
            ) from e

    @app_router.post("/api/v1/payments/portal")
    @app_router.post("/v1/payments/portal", include_in_schema=False)
    async def create_billing_portal_session(
        tenant_id: str = Depends(get_tenant_id),
    ) -> dict[str, Any]:
        """Create a Stripe Customer Portal session so users can manage or cancel."""
        active_config = get_config()
        if (
            not getattr(active_config, "is_enterprise", False)
            or not active_config.stripe_api_key
        ):
            raise HTTPException(
                status_code=501,
                detail="Billing is disabled in self-hosted / non-enterprise mode.",
            )
        stripe = _get_stripe()
        stripe.api_key = active_config.stripe_api_key
        checkout_base = _checkout_redirect_base(active_config)

        def _fetch_customer_id() -> str | None:
            sb = _create_supabase_client(active_config)
            res = (
                sb.table("users")
                .select("stripe_customer_id")
                .eq("id", tenant_id)
                .execute()
            )
            if res.data:
                return res.data[0].get("stripe_customer_id")
            return None

        customer_id = await asyncio.to_thread(_fetch_customer_id)
        if not customer_id:
            raise HTTPException(
                status_code=404, detail="No active billing customer found."
            )
        try:
            portal = await asyncio.to_thread(
                stripe.billing_portal.Session.create,
                customer=customer_id,
                return_url=checkout_base,
            )
            return {"portal_url": portal.url}
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.error("Stripe billing portal creation failed: %s", e)
            raise HTTPException(
                status_code=500, detail="Failed to open billing portal."
            ) from e

    @app_router.get("/api/v1/payments/status")
    @app_router.get("/v1/payments/status", include_in_schema=False)
    async def get_billing_status(
        tenant_id: str = Depends(get_tenant_id),
    ) -> dict[str, Any]:
        """Return the authenticated tenant's subscription tier and billing status."""
        active_config = get_config()
        if not getattr(active_config, "is_enterprise", False):
            return {
                "is_subscribed": False,
                "tier": "community",
                "subscription_status": "self_hosted",
                "current_period_end": None,
                "has_customer": False,
            }

        def _fetch_status() -> dict[str, Any]:
            sb = _create_supabase_client(active_config)
            res = (
                sb.table("users")
                .select(
                    "is_subscribed, subscription_tier, subscription_status, "
                    "current_period_end, stripe_customer_id"
                )
                .eq("id", tenant_id)
                .execute()
            )
            return res.data[0] if res.data else {}

        row = await asyncio.to_thread(_fetch_status)
        return {
            "is_subscribed": bool(row.get("is_subscribed", False)),
            "tier": str(row.get("subscription_tier") or "community"),
            "subscription_status": str(row.get("subscription_status") or "inactive"),
            "current_period_end": row.get("current_period_end"),
            "has_customer": bool(row.get("stripe_customer_id")),
        }

    @app_router.post("/api/admin/stripe-webhook")
    @app_router.post("/admin/stripe-webhook", include_in_schema=False)
    async def stripe_webhook(request: Request) -> dict[str, str]:
        """Receives subscription lifecycle events from Stripe."""
        active_config = get_config()
        if (
            not getattr(active_config, "is_enterprise", False)
            or not active_config.stripe_api_key
        ):
            raise HTTPException(
                status_code=501,
                detail="Billing webhook is disabled in self-hosted mode.",
            )
        stripe = _get_stripe()
        stripe.api_key = active_config.stripe_api_key
        payload = await request.body()
        sig_header = request.headers.get("stripe-signature")
        event = _verify_stripe_signature(
            payload, sig_header, active_config.stripe_webhook_secret
        )
        event_type = event["type"]
        obj = event["data"]["object"]
        tenant_id = _extract_event_tenant_id(obj)
        tier = _extract_event_tier(obj)
        status_str = _normalize_subscription_status(event_type, obj)
        period_end = _extract_current_period_end(obj)
        redis = getattr(request.app.state, "redis", None)

        try:
            if not tenant_id and obj.get("customer"):
                tenant_id = await asyncio.to_thread(
                    _resolve_tenant_id_by_customer, obj.get("customer"), active_config
                )

            if event_type == "checkout.session.completed":
                payment_status = obj.get("payment_status")
                if payment_status is not None and payment_status != "paid":
                    logger.info(
                        "Deferring activation for unpaid checkout session (tenant=%s, payment_status=%s)",
                        tenant_id,
                        payment_status,
                    )
                else:
                    logger.info("Stripe checkout completed for tenant: %s", tenant_id)
                    await _set_tenant_subscription(
                        tenant_id,
                        True,
                        active_config,
                        redis,
                        stripe_customer_id=obj.get("customer"),
                        subscription_tier=tier,
                        subscription_status=status_str,
                        current_period_end=period_end,
                    )
            elif event_type == "checkout.session.async_payment_succeeded":
                logger.info("Stripe async payment succeeded for tenant: %s", tenant_id)
                await _set_tenant_subscription(
                    tenant_id,
                    True,
                    active_config,
                    redis,
                    stripe_customer_id=obj.get("customer"),
                    subscription_tier=tier,
                    subscription_status=status_str,
                    current_period_end=period_end,
                )
            elif event_type == "customer.subscription.updated":
                is_active = obj.get("status") in ("active", "trialing")
                await _set_tenant_subscription(
                    tenant_id,
                    is_active,
                    active_config,
                    redis,
                    subscription_tier=tier,
                    subscription_status=status_str,
                    current_period_end=period_end,
                )
            elif event_type in (
                "customer.subscription.deleted",
                "invoice.payment_failed",
            ):
                logger.info(
                    "Revoking subscription for tenant %s on %s", tenant_id, event_type
                )
                revoked_tier = (
                    "community" if event_type == "customer.subscription.deleted" else None
                )
                await _set_tenant_subscription(
                    tenant_id,
                    False,
                    active_config,
                    redis,
                    subscription_tier=revoked_tier,
                    subscription_status=status_str,
                    current_period_end=period_end,
                )
            else:
                logger.info("Unhandled Stripe event type: %s", event_type)
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.error("Failed processing Stripe webhook %s: %s", event_type, e)
            raise HTTPException(
                status_code=500, detail="Failed to process billing event."
            ) from e

        return {"status": "success"}

    @app_router.get("/api/v1/payments/license")
    @app_router.get("/v1/payments/license", include_in_schema=False)
    async def get_offline_license_key(
        tenant_id: str = Depends(get_tenant_id),
    ) -> dict[str, Any]:
        """Issue a signed offline Ed25519 ``vxlic.*`` key for subscribed tenants."""
        import os
        import time

        from backend.licensing import sign_license

        active_config = get_config()
        if not getattr(active_config, "is_enterprise", False):
            raise HTTPException(
                status_code=501,
                detail="Offline license issuance is disabled in self-hosted mode.",
            )
        private_pem = (
            os.environ.get("VERAXI_LICENSE_PRIVATE_KEY_PEM", "")
            .strip()
            .replace("\\n", "\n")
        )
        if not private_pem:
            raise HTTPException(
                status_code=501,
                detail="License signing key is not configured.",
            )

        def _fetch_subscription_row() -> dict[str, Any]:
            sb = _create_supabase_client(active_config)
            res = (
                sb.table("users")
                .select("is_subscribed, subscription_tier")
                .eq("id", tenant_id)
                .execute()
            )
            return res.data[0] if res.data else {}

        sub_row = await asyncio.to_thread(_fetch_subscription_row)
        if not bool(sub_row.get("is_subscribed", False)):
            raise HTTPException(
                status_code=402,
                detail="Active Pro or Team subscription required to issue a license key.",
            )

        tier = str(sub_row.get("subscription_tier") or "pro")
        if tier == "community":
            tier = "pro"
        max_repos = _TIER_MAX_REPOS.get(tier, 5)
        exp = int(time.time()) + (35 * 86400)
        token = sign_license(
            {
                "sub": tenant_id,
                "tier": tier,
                "max_repos": max_repos,
                "features": ["scip_multi_repo", "reachability_reports", "pr_bot", "vex_gates"],
                "exp": exp,
                "grace_days": 14,
            },
            private_pem.encode("utf-8"),
        )
        return {"license_key": token, "tier": tier, "expires_at": exp}
