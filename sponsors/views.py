import logging

import stripe
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import DatabaseError, transaction
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_POST

from users.models import User
from .billing import (
    BillingUnavailable,
    customer_subscriptions,
    recognized_price_ids,
    stripe_client,
    subscription_prices,
    sync_customization_access,
)

logger = logging.getLogger(__name__)

CUSTOMIZATION_EVENTS = {
    "customer.subscription.created",
    "customer.subscription.updated",
    "customer.subscription.deleted",
    "invoice.paid",
    "invoice.payment_failed",
}
BILLING_ERRORS = (BillingUnavailable, stripe.StripeError, DatabaseError)


def _billing_unavailable():
    return HttpResponse("Billing is temporarily unavailable. Please try again later.", status=503)


def _manage_billing(request):
    messages.info(request, "You already have a Splashcat subscription or paid access. Manage billing in Settings.")
    return redirect("users:settings")


def _open_checkout_session(client, customer_id, annual_price):
    sessions = client.checkout.sessions.list({"customer": customer_id, "status": "open", "limit": 100})
    for session in sessions.auto_paging_iter():
        if session["mode"] != "subscription":
            continue
        lines = client.checkout.sessions.line_items.list(session["id"], {"limit": 2})
        if not lines["has_more"] and len(lines["data"]) == 1:
            line = lines["data"][0]
            if line["price"]["id"] == annual_price and line["quantity"] == 1:
                return session
    return None


@require_POST
@login_required
@csrf_protect
def create_checkout_session(request):
    if request.GET or request.POST.keys() - {"csrfmiddlewaretoken"} or request.FILES or (
        request.content_type not in {"application/x-www-form-urlencoded", "multipart/form-data"} and request.body
    ):
        return HttpResponseBadRequest("Checkout does not accept billing selections.")

    annual_price = settings.STRIPE_CUSTOMIZATION_PRICE_ID
    if not settings.STRIPE_CHECKOUT_ENABLED or not annual_price:
        return _billing_unavailable()

    try:
        with transaction.atomic():
            user = User.objects.select_for_update().only("email", "stripe_customer_id", "stripe_customization_until").get(
                pk=request.user.pk,
            )
            if user.has_paid_customization:
                return _manage_billing(request)

            try:
                client = stripe_client()
                if not user.stripe_customer_id:
                    customer = client.customers.create(
                        {"email": user.email},
                        options={"idempotency_key": f"splashcat-customer-{user.pk}"},
                    )
                    User.objects.filter(pk=user.pk).update(stripe_customer_id=customer.id)
                    user.stripe_customer_id = customer.id

                customer_id = user.stripe_customer_id
                # Look for an open session first: if it just completed, the subsequent
                # subscription read can still see the subscription it created.
                session = _open_checkout_session(client, customer_id, annual_price)
                prices = recognized_price_ids()
                if any(
                    subscription["status"] not in {"canceled", "incomplete_expired"}
                    and subscription_prices(client, subscription, prices)
                    for subscription in customer_subscriptions(client, customer_id)
                ):
                    return _manage_billing(request)

                if session is None:
                    session = client.checkout.sessions.create({
                        "line_items": [{"price": annual_price, "quantity": 1}],
                        "mode": "subscription",
                        "client_reference_id": f"user-{user.pk}",
                        "customer": customer_id,
                        "customer_update": {"address": "auto", "name": "auto"},
                        "success_url": request.build_absolute_uri(reverse("sponsors:checkout_success")),
                        "cancel_url": request.build_absolute_uri(reverse("sponsor")),
                        "automatic_tax": {"enabled": True},
                    })
                if not session.url:
                    raise BillingUnavailable("Stripe did not return a Checkout URL.")
                return redirect(session.url)
            except (BillingUnavailable, stripe.StripeError) as exc:
                # Preserve a successfully created customer mapping if a later Stripe call fails.
                logger.warning("Stripe checkout unavailable (%s)", type(exc).__name__)
                return _billing_unavailable()
    except DatabaseError as exc:
        logger.warning("Stripe checkout database failure (%s)", type(exc).__name__)
        return _billing_unavailable()


@csrf_exempt
@require_POST
def webhook_received(request):
    secret = settings.STRIPE_WEBHOOK_SECRET
    if not secret:
        logger.warning("Stripe webhook signing is not configured")
        return _billing_unavailable()
    signature = request.headers.get("Stripe-Signature")
    if not signature:
        return HttpResponseBadRequest()
    try:
        event = stripe.Webhook.construct_event(request.body, signature, secret)
    except (ValueError, AttributeError, stripe.SignatureVerificationError):
        return HttpResponseBadRequest()

    event_id = event.get("id")
    event_type = event.get("type")
    data = event.get("data")
    if not isinstance(event_id, str) or not event_id or not isinstance(event_type, str) or not event_type:
        return HttpResponseBadRequest()
    if not isinstance(data, dict) or not isinstance(data.get("object"), dict):
        return HttpResponseBadRequest()
    if event_type not in CUSTOMIZATION_EVENTS:
        logger.info("Ignored Stripe event %s", event_id)
        return HttpResponse(status=204)

    customer_id = data["object"].get("customer")
    if not isinstance(customer_id, str) or not customer_id:
        return HttpResponseBadRequest()
    try:
        sync_customization_access(customer_id)
    except BILLING_ERRORS as exc:
        logger.warning("Stripe event %s reconciliation failed (%s)", event_id, type(exc).__name__)
        return _billing_unavailable()
    logger.info("Processed Stripe event %s", event_id)
    return HttpResponse(status=204)


@require_POST
@login_required
@csrf_protect
def redirect_to_portal(request):
    if not request.user.stripe_customer_id:
        return HttpResponseBadRequest("No Stripe customer is linked to this account.")
    if not settings.STRIPE_PORTAL_CONFIGURATION_ID:
        return _billing_unavailable()
    try:
        session = stripe_client().billing_portal.sessions.create({
            "customer": request.user.stripe_customer_id,
            "configuration": settings.STRIPE_PORTAL_CONFIGURATION_ID,
            "return_url": request.build_absolute_uri(reverse("users:settings")),
        })
        if not session.url:
            raise BillingUnavailable("Stripe did not return a portal URL.")
        return redirect(session.url)
    except (BillingUnavailable, stripe.StripeError) as exc:
        logger.warning("Stripe portal unavailable (%s)", type(exc).__name__)
        return _billing_unavailable()


@login_required
def checkout_success(request):
    messages.info(request, "Thanks for supporting Splashcat! Your payment confirmation is pending.")
    return redirect("users:settings")
