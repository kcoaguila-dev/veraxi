"""Modular payment endpoints — optional Stripe billing plugin for Enterprise/SaaS deployments.

In self-hosted / OSS mode (IS_ENTERPRISE=false or no STRIPE_API_KEY), routes
gracefully return 501 Not Implemented and never import `stripe` or `supabase`
at module load time.
"""

import asyncio
import logging
from typing import Any

import sentry_sdk
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from backend.config import get_config

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["payments"])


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


async def _set_tenant_subscription(
    tenant_id: str | None,
    subscribed: bool,
    config: Any,
    redis: Any,
    *,
    stripe_customer_id: str | None = None,
) -> None:
    """Persist subscription state synchronously so Stripe retries on failure."""
    if not tenant_id:
        return

    payload: dict[str, Any] = {"is_subscribed": subscribed}
    if stripe_customer_id:
        payload["stripe_customer_id"] = stripe_customer_id

    def _update_db() -> None:
        supabase_client = _create_supabase_client(config)
        supabase_client.table("users").update(payload).eq("id", tenant_id).execute()

    await asyncio.to_thread(_update_db)
    logger.info("Database updated: user %s is_subscribed=%s.", tenant_id, subscribed)
    if redis is not None:
        await redis.setex(
            f"tenant:{tenant_id}:subscription_status",
            86400,
            "true" if subscribed else "false",
        )


def _extract_event_tenant_id(obj: dict[str, Any]) -> str | None:
    metadata = obj.get("metadata") or {}
    return obj.get("client_reference_id") or metadata.get("tenant_id")


def register_payment_routes(
    app_router: Any,
    get_tenant_id: Any,
    verify_infrastructure_access: Any,
    limiter: Any,
    config: Any,
) -> None:
    """Register payment routes with modular enterprise/self-hosted guards."""

    @app_router.post("/v1/payments/create-checkout-session")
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
        base_url = getattr(
            active_config, "public_app_url", "http://localhost:3000"
        ).rstrip("/")
        try:
            is_annual = request.plan == "annual"
            unit_amount = 19000 if is_annual else 1900
            plan_name = "Veraxi Pro Annual" if is_annual else "Veraxi Pro Monthly"
            interval = "year" if is_annual else "month"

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
                    subscription_data={"metadata": {"tenant_id": tenant_id}},
                    success_url=f"{base_url}/#/admin?success=true",
                    cancel_url=f"{base_url}/#/admin?canceled=true",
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

    @app_router.post("/v1/payments/portal")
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
        base_url = getattr(
            active_config, "public_app_url", "http://localhost:3000"
        ).rstrip("/")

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
                return_url=f"{base_url}/#/admin",
            )
            return {"portal_url": portal.url}
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.error("Stripe billing portal creation failed: %s", e)
            raise HTTPException(
                status_code=500, detail="Failed to open billing portal."
            ) from e

    @app_router.post("/admin/stripe-webhook")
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
        redis = getattr(request.app.state, "redis", None)

        try:
            if event_type == "checkout.session.completed":
                logger.info("Stripe checkout completed for tenant: %s", tenant_id)
                await _set_tenant_subscription(
                    tenant_id,
                    True,
                    active_config,
                    redis,
                    stripe_customer_id=obj.get("customer"),
                )
            elif event_type == "customer.subscription.updated":
                is_active = obj.get("status") in ("active", "trialing")
                await _set_tenant_subscription(
                    tenant_id, is_active, active_config, redis
                )
            elif event_type in (
                "customer.subscription.deleted",
                "invoice.payment_failed",
            ):
                logger.info(
                    "Revoking subscription for tenant %s on %s", tenant_id, event_type
                )
                await _set_tenant_subscription(tenant_id, False, active_config, redis)
            else:
                logger.info("Unhandled Stripe event type: %s", event_type)
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.error("Failed processing Stripe webhook %s: %s", event_type, e)
            raise HTTPException(
                status_code=500, detail="Failed to process billing event."
            ) from e

        return {"status": "success"}

    @app_router.get("/v1/payments/license")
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
        private_pem = os.environ.get("VERAXI_LICENSE_PRIVATE_KEY_PEM", "").strip()
        if not private_pem:
            raise HTTPException(
                status_code=501,
                detail="License signing key is not configured.",
            )

        def _is_subscribed() -> bool:
            sb = _create_supabase_client(active_config)
            res = (
                sb.table("users")
                .select("is_subscribed")
                .eq("id", tenant_id)
                .execute()
            )
            return bool(res.data and res.data[0].get("is_subscribed", False))

        if not await asyncio.to_thread(_is_subscribed):
            raise HTTPException(
                status_code=402,
                detail="Active Pro or Team subscription required to issue a license key.",
            )

        exp = int(time.time()) + (35 * 86400)
        token = sign_license(
            {
                "sub": tenant_id,
                "tier": "pro",
                "max_repos": 5,
                "features": ["scip_multi_repo", "reachability_reports", "pr_bot", "vex_gates"],
                "exp": exp,
                "grace_days": 14,
            },
            private_pem.encode("utf-8"),
        )
        return {"license_key": token, "tier": "pro", "expires_at": exp}
