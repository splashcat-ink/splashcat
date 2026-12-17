import logging
from datetime import datetime, timezone as datetime_timezone

import stripe
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from users.models import User

logger = logging.getLogger(__name__)

STRIPE_API_VERSION = "2024-06-20"


class BillingUnavailable(Exception):
    pass


def stripe_client() -> stripe.StripeClient:
    if not settings.STRIPE_SECRET_KEY:
        raise BillingUnavailable("Stripe API key is not configured.")
    return stripe.StripeClient(
        settings.STRIPE_SECRET_KEY,
        stripe_version=STRIPE_API_VERSION,
        http_client=stripe.RequestsClient(timeout=5),
        max_network_retries=0,
    )


def recognized_price_ids() -> frozenset[str]:
    prices = settings.STRIPE_LEGACY_PRICE_IDS
    if settings.STRIPE_CUSTOMIZATION_PRICE_ID:
        return prices | {settings.STRIPE_CUSTOMIZATION_PRICE_ID}
    if not prices:
        raise BillingUnavailable("No Splashcat Stripe prices are configured.")
    return prices


def customer_subscriptions(client, customer_id):
    return client.subscriptions.list({"customer": customer_id, "status": "all", "limit": 100}).auto_paging_iter()


def subscription_prices(client, subscription, recognized_prices):
    items = subscription["items"]
    first_page = items["data"]
    prices = {item["price"]["id"] for item in first_page} & recognized_prices
    if items["has_more"] and prices != recognized_prices:
        remaining_items = client.subscription_items.list({
            "subscription": subscription["id"],
            "limit": 100,
            "starting_after": first_page[-1]["id"],
        }).auto_paging_iter()
        prices.update(item["price"]["id"] for item in remaining_items if item["price"]["id"] in recognized_prices)
    return prices


def _invoice_lines(client, invoice):
    lines = invoice["lines"]
    first_page = lines["data"]
    yield from first_page
    if lines["has_more"]:
        yield from client.invoices.line_items.list(invoice["id"], {
            "limit": 100,
            "starting_after": first_page[-1]["id"],
        }).auto_paging_iter()


def _paid_through_timestamp(client, subscription, prices, now):
    # Stripe lists invoices newest first. A future-only invoice or proration is not a paid term.
    invoices = client.invoices.list({"subscription": subscription["id"], "status": "paid", "limit": 100})
    for invoice in invoices.auto_paging_iter():
        paid_through = max((
            line["period"]["end"]
            for line in _invoice_lines(client, invoice)
            if line["type"] == "subscription"
            and not line["proration"]
            and (line.get("price") or {}).get("id") in prices
            and line["period"]["start"] <= now
        ), default=None)
        if paid_through is not None:
            cancel_at = subscription.get("cancel_at")
            return min(paid_through, cancel_at) if cancel_at is not None else paid_through
    return None


@transaction.atomic
def sync_customization_access(customer_id: str) -> None:
    user = User.objects.select_for_update().only("stripe_customization_until").filter(
        stripe_customer_id=customer_id,
    ).first()
    if user is None:
        logger.info("Ignoring Stripe sync for an unlinked customer")
        return

    recognized_prices = recognized_price_ids()
    client = stripe_client()
    now = timezone.now().timestamp()
    latest = now
    for subscription in customer_subscriptions(client, customer_id):
        if subscription["status"] not in {"active", "past_due"}:
            continue
        prices = subscription_prices(client, subscription, recognized_prices)
        if prices:
            paid_through = _paid_through_timestamp(client, subscription, prices, now)
            if paid_through is not None and paid_through > latest:
                latest = paid_through

    # Do not touch the local value until all necessary Stripe pages have been read successfully.
    expiry = datetime.fromtimestamp(latest, tz=datetime_timezone.utc) if latest > now else None
    if expiry != user.stripe_customization_until:
        User.objects.filter(pk=user.pk).update(stripe_customization_until=expiry)


def check_customization_price() -> None:
    price_id = settings.STRIPE_CUSTOMIZATION_PRICE_ID
    if not price_id:
        raise BillingUnavailable("STRIPE_CUSTOMIZATION_PRICE_ID is not configured.")
    price = stripe_client().prices.retrieve(price_id)
    recurring = price.get("recurring") or {}
    if not (
        price.get("active")
        and price.get("currency") == "usd"
        and price.get("unit_amount") == 2000
        and recurring.get("interval") == "year"
        and recurring.get("interval_count") == 1
    ):
        raise BillingUnavailable("The configured Stripe Price is not an active US$20/year Price.")
