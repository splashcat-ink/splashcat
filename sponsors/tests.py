import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone as datetime_timezone
from io import StringIO
from unittest.mock import patch
from urllib.parse import urlsplit

import stripe
from django.core.management import call_command
from django.core.management.base import CommandError
from django.http import QueryDict
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from users.models import GitHubLink, User

ANNUAL = "price_annual"
LEGACY = "price_legacy"
CUSTOMER = "cus_fixture"
SIGNER = "whsec_fixture"
CHECKOUT_URL = "https://checkout.stripe.com/pay/fixture"


def stripe_list(url, *objects, has_more=False):
    return {"object": "list", "url": url, "data": list(objects), "has_more": has_more}


def subscription(subscription_id, *, price=ANNUAL, status="active", cancel_at=None):
    return {
        "id": subscription_id, "object": "subscription", "status": status, "cancel_at": cancel_at,
        "items": stripe_list("/v1/subscription_items", {"id": "si_fixture", "price": {"id": price}}),
    }


def invoice(invoice_id, *lines, has_more=False):
    return {"id": invoice_id, "object": "invoice", "lines": stripe_list(
        f"/v1/invoices/{invoice_id}/lines", *lines, has_more=has_more,
    )}


def invoice_line(line_id, start, end, *, price=ANNUAL, proration=False):
    return {
        "id": line_id, "type": "subscription", "proration": proration,
        "period": {"start": start, "end": end}, "price": {"id": price},
    }


@override_settings(
    DEBUG=True,
    STRIPE_SECRET_KEY="sk_test_fixture",
    STRIPE_WEBHOOK_SECRET=SIGNER,
    STRIPE_CUSTOMIZATION_PRICE_ID=ANNUAL,
    STRIPE_LEGACY_PRICE_IDS=frozenset({LEGACY}),
    STRIPE_PORTAL_CONFIGURATION_ID="bpc_fixture",
    STRIPE_CHECKOUT_ENABLED=True,
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class StripeBillingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="customer", email="customer@example.com", verified_email=True)
        self.checkout = reverse("sponsors:create_checkout_session")
        self.portal = reverse("sponsors:redirect_to_portal")
        self.webhook = reverse("sponsors:webhook_received")
        self.success = reverse("sponsors:checkout_success")
        self.settings_page = reverse("users:settings")
        self.provider = {}
        self.provider_requests = []
        patcher = patch.object(stripe.RequestsClient, "request", side_effect=self._stripe_response)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _stripe_response(self, method, url, headers, post_data=None):
        self.assertEqual(headers["Stripe-Version"], "2024-06-20")
        url = urlsplit(url)
        self.assertEqual(url.netloc, "api.stripe.com")
        method = method.upper()
        params = QueryDict(post_data if method == "POST" else url.query)
        self.provider_requests.append((method, url.path, params, headers))
        response = self.provider[(method, url.path)]
        if isinstance(response, Exception):
            raise response
        if callable(response):
            response = response(params)
        return json.dumps(response).encode(), 200, {}

    def _link_customer(self):
        self.user.stripe_customer_id = CUSTOMER
        self.user.save(update_fields=["stripe_customer_id"])

    def _event(self, event_type="invoice.paid", customer=CUSTOMER, event_id="evt_fixture"):
        return json.dumps({"id": event_id, "object": "event", "type": event_type, "data": {
            "object": {"id": "in_notification_only", "customer": customer, "period_end": 9_999_999_999},
        }}).encode()

    def _signed_post(self, payload):
        timestamp = int(time.time())
        signature = hmac.new(SIGNER.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
        return self.client.post(self.webhook, payload, content_type="application/json",
                                HTTP_STRIPE_SIGNATURE=f"t={timestamp},v1={signature}")

    def test_only_annual_offer_and_legacy_sales_paths_are_closed(self):
        self.client.force_login(self.user)
        page = self.client.get(reverse("sponsor"))
        self.assertContains(page, "US$20/year", count=1)
        self.assertContains(page, f'action="{self.checkout}"', count=1)
        self.assertNotContains(page, "price_")
        self.assertEqual(self.client.post(f"{self.checkout}price_retired/").status_code, 404)
        result = self.client.post("/graphql", {
            "query": 'mutation { beginSubscription(priceId: "price_retired") }',
        }, content_type="application/json").json()
        self.assertIn("Cannot query field 'beginSubscription'", result["errors"][0]["message"])

    def test_rejects_anonymous_csrf_and_billing_selections(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(self.client.post(self.checkout).status_code, 302)
        client.force_login(self.user)
        self.assertEqual(client.post(self.checkout).status_code, 403)
        client.get(reverse("sponsor"))
        token = client.cookies["csrftoken"].value
        for fields in ({"price_id": LEGACY}, {"customer": "cus_other"}, {"quantity": 2}):
            with self.subTest(fields=fields):
                self.assertEqual(client.post(self.checkout, fields, HTTP_X_CSRFTOKEN=token).status_code, 400)
        self.assertEqual(client.post(self.checkout, {"price": LEGACY}, content_type="application/json",
                                     HTTP_X_CSRFTOKEN=token).status_code, 400)
        self.assertEqual(client.post(f"{self.checkout}?quantity=2", HTTP_X_CSRFTOKEN=token).status_code, 400)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.stripe_customer_id)

    @override_settings(STRIPE_CHECKOUT_ENABLED=False)
    def test_checkout_disabled(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(self.checkout).status_code, 503)
        self.assertNotContains(self.client.get(reverse("sponsor")), f'action="{self.checkout}"')

    def test_checkout_uses_server_price_and_reuses_open_annual_session(self):
        self.client.force_login(self.user)
        sessions = "/v1/checkout/sessions"
        existing = {"id": "cs_fixture", "object": "checkout.session", "mode": "subscription", "url": CHECKOUT_URL}
        self.provider.update({
            ("POST", "/v1/customers"): {"id": CUSTOMER, "object": "customer"},
            ("GET", sessions): stripe_list(sessions),
            ("GET", "/v1/subscriptions"): stripe_list("/v1/subscriptions"),
            ("POST", sessions): existing,
        })
        response = self.client.post(self.checkout, secure=True)
        self.assertRedirects(response, CHECKOUT_URL, fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertEqual(self.user.stripe_customer_id, CUSTOMER)
        self.assertFalse(self.user.has_paid_customization)
        self.provider[("GET", sessions)] = stripe_list(sessions, existing)
        lines = f"{sessions}/cs_fixture/line_items"
        self.provider[("GET", lines)] = stripe_list(lines, {"price": {"id": ANNUAL}, "quantity": 1})
        self.assertRedirects(self.client.post(self.checkout, secure=True), CHECKOUT_URL, fetch_redirect_response=False)

        customer_calls = [request for request in self.provider_requests if request[:2] == ("POST", "/v1/customers")]
        self.assertEqual(len(customer_calls), 1)
        self.assertEqual(customer_calls[0][3]["Idempotency-Key"], f"splashcat-customer-{self.user.pk}")
        checkout_calls = [request for request in self.provider_requests if request[:2] == ("POST", sessions)]
        self.assertEqual(len(checkout_calls), 1)
        params = checkout_calls[0][2]
        self.assertEqual(params["line_items[0][price]"], ANNUAL)
        self.assertEqual(params["line_items[0][quantity]"], "1")
        self.assertEqual(params["customer"], CUSTOMER)
        self.assertEqual(params["mode"], "subscription")
        self.assertEqual(params["client_reference_id"], f"user-{self.user.pk}")
        self.assertEqual(params["success_url"], f"https://testserver{self.success}")
        self.assertEqual(params["cancel_url"], "https://testserver/sponsor/")
        self.assertEqual(params["automatic_tax[enabled]"].lower(), "true")

    def test_existing_legacy_subscription_and_paid_through_prevent_new_checkout(self):
        self.client.force_login(self.user)
        self._link_customer()
        self.provider[("GET", "/v1/checkout/sessions")] = stripe_list("/v1/checkout/sessions")
        self.provider[("GET", "/v1/subscriptions")] = stripe_list(
            "/v1/subscriptions", subscription("sub_legacy", price=LEGACY, status="incomplete"),
        )
        self.assertRedirects(self.client.post(self.checkout), self.settings_page, fetch_redirect_response=False)
        self.provider.clear()
        User.objects.filter(pk=self.user.pk).update(stripe_customization_until=timezone.now() + timedelta(days=1))
        self.assertRedirects(self.client.post(self.checkout), self.settings_page, fetch_redirect_response=False)

    def test_checkout_provider_failure_can_retry_without_losing_customer_mapping(self):
        self.client.force_login(self.user)
        self.provider[("POST", "/v1/customers")] = {"id": CUSTOMER, "object": "customer"}
        sessions = "/v1/checkout/sessions"
        self.provider[("GET", sessions)] = stripe.APIConnectionError("Unavailable")
        self.assertEqual(self.client.post(self.checkout).status_code, 503)
        self.user.refresh_from_db()
        self.assertEqual(self.user.stripe_customer_id, CUSTOMER)
        self.assertFalse(self.user.has_paid_customization)
        del self.provider[("POST", "/v1/customers")]
        self.provider[("GET", sessions)] = stripe_list(sessions)
        self.provider[("GET", "/v1/subscriptions")] = stripe_list("/v1/subscriptions")
        self.provider[("POST", sessions)] = {"id": "cs_fixture", "object": "checkout.session", "url": CHECKOUT_URL}
        self.assertRedirects(self.client.post(self.checkout), CHECKOUT_URL, fetch_redirect_response=False)

    def test_portal_uses_linked_customer_and_success_cannot_grant_access(self):
        self.assertIn("login", self.client.get(self.success).url)
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(self.portal).status_code, 400)
        self._link_customer()
        self.provider[("POST", "/v1/billing_portal/sessions")] = {
            "id": "bps_fixture", "object": "billing_portal.session", "url": "https://billing.stripe.com/fixture",
        }
        response = self.client.post(self.portal, {"customer": "cus_other"}, secure=True)
        self.assertRedirects(response, "https://billing.stripe.com/fixture", fetch_redirect_response=False)
        self.assertEqual(self.provider_requests[-1][2].dict(), {
            "customer": CUSTOMER, "configuration": "bpc_fixture", "return_url": f"https://testserver{self.settings_page}",
        })
        self.assertRedirects(self.client.get(f"{self.success}?session_id=cs_forged"), self.settings_page,
                             fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertFalse(self.user.has_paid_customization)

    def test_webhook_authentication_and_unlinked_customer(self):
        self._link_customer()
        expiry = timezone.now() + timedelta(days=1)
        User.objects.filter(pk=self.user.pk).update(stripe_customization_until=expiry)
        payload = self._event()
        with override_settings(STRIPE_WEBHOOK_SECRET=""):
            self.assertEqual(self._signed_post(payload).status_code, 503)
        self.assertEqual(self.client.post(self.webhook, payload, content_type="application/json").status_code, 400)
        self.assertEqual(self.client.post(self.webhook, payload, content_type="application/json",
                                          HTTP_STRIPE_SIGNATURE="t=1,v1=forged").status_code, 400)
        for bad_payload in (b"{", b"[]", b"{}", self._event(customer=None)):
            self.assertEqual(self._signed_post(bad_payload).status_code, 400)
        self.assertEqual(self._signed_post(self._event("entitlements.active_entitlement_summary.updated")).status_code,
                         204)
        self.assertEqual(self._signed_post(self._event(customer="cus_unlinked")).status_code, 204)
        self.user.refresh_from_db()
        self.assertEqual(self.user.stripe_customization_until, expiry)
        self.assertEqual(self.user.stripe_customer_id, CUSTOMER)

    def test_sync_paginates_paid_periods_and_caps_access_at_cancellation(self):
        self._link_customer()
        now = int(time.time())
        cancel_at = now + 365
        subscriptions, invoices = "/v1/subscriptions", "/v1/invoices"
        future_only = invoice("in_future", invoice_line("il_future", now + 86400, now + 172800))
        paid = invoice("in_paid", invoice_line("il_proration", now - 10, now + 3000, proration=True), has_more=True)
        lines = "/v1/invoices/in_paid/lines"

        def subscription_page(params):
            self.assertEqual(params["customer"], CUSTOMER)
            self.assertEqual(params["status"], "all")
            if params.get("starting_after") == "sub_canceled":
                return stripe_list(subscriptions, subscription("sub_paid", status="past_due", cancel_at=cancel_at))
            return stripe_list(subscriptions, subscription("sub_canceled", status="canceled"), has_more=True)

        def invoice_page(params):
            self.assertEqual(params["status"], "paid")
            self.assertEqual(params["subscription"], "sub_paid")
            if params.get("starting_after") == "in_future":
                return stripe_list(invoices, paid)
            return stripe_list(invoices, future_only, has_more=True)

        self.provider.update({
            ("GET", subscriptions): subscription_page,
            ("GET", invoices): invoice_page,
            ("GET", lines): stripe_list(lines, invoice_line("il_paid", now - 10, now + 500)),
        })
        self.assertEqual(self._signed_post(self._event("invoice.payment_failed")).status_code, 204)
        self.user.refresh_from_db()
        self.assertEqual(self.user.stripe_customization_until, datetime.fromtimestamp(cancel_at, datetime_timezone.utc))

        self.provider[("GET", subscriptions)] = stripe_list(subscriptions, subscription("sub_paid", status="canceled"))
        self.assertEqual(self._signed_post(self._event("customer.subscription.deleted")).status_code, 204)
        self.assertEqual(self._signed_post(self._event("invoice.paid", event_id="evt_older")).status_code, 204)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.stripe_customization_until)

    def test_sync_failure_does_not_replace_verified_access_and_can_retry(self):
        self._link_customer()
        expiry = timezone.now() + timedelta(days=1)
        User.objects.filter(pk=self.user.pk).update(stripe_customization_until=expiry)
        now = int(time.time())
        subscriptions, invoices = "/v1/subscriptions", "/v1/invoices"
        self.provider[("GET", subscriptions)] = stripe_list(
            subscriptions, subscription("sub_legacy", price=LEGACY, status="past_due"),
        )
        self.provider[("GET", invoices)] = stripe.APIConnectionError("Unavailable")
        payload = self._event("invoice.payment_failed")
        self.assertEqual(self._signed_post(payload).status_code, 503)
        self.user.refresh_from_db()
        self.assertEqual(self.user.stripe_customization_until, expiry)
        self.provider[("GET", invoices)] = stripe_list(invoices, invoice(
            "in_expired", invoice_line("il_expired", now - 1000, now - 5, price=LEGACY),
        ))
        self.assertEqual(self._signed_post(payload).status_code, 204)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.stripe_customization_until)

    def test_price_check_is_read_only_and_rejects_wrong_interval_count(self):
        key = ("GET", f"/v1/prices/{ANNUAL}")
        self.provider[key] = {"id": ANNUAL, "object": "price", "active": True, "currency": "usd", "unit_amount": 2000,
                              "recurring": {"interval": "year", "interval_count": 1}}
        call_command("sync_stripe_customization", check_price=True, stdout=StringIO())
        self.provider[key]["recurring"]["interval_count"] = 2
        with self.assertRaisesMessage(CommandError, "not an active US$20/year Price"):
            call_command("sync_stripe_customization", check_price=True, stdout=StringIO())

    def test_reconciliation_command_reports_provider_failure(self):
        self._link_customer()
        self.provider[("GET", "/v1/subscriptions")] = stripe.APIConnectionError("Unavailable")
        stderr = StringIO()
        with self.assertRaisesMessage(CommandError, "failed for 1 user(s)"):
            call_command("sync_stripe_customization", user_id=self.user.pk, stdout=StringIO(), stderr=stderr)
        self.assertIn(f"Could not reconcile user {self.user.pk}", stderr.getvalue())

    def test_sponsor_directory_only_lists_opt_in_github_supporters(self):
        self._link_customer()
        User.objects.filter(pk=self.user.pk).update(stripe_customization_until=timezone.now() + timedelta(days=1))
        for public in (True, False):
            username = "public-donor" if public else "private-donor"
            donor = User.objects.create_user(username=username, email=f"{username}@example.com", display_name=username)
            GitHubLink.objects.create(linked_user=donor, github_id=int(public), github_username=username,
                                      is_sponsor=True, is_sponsor_public=public, sponsorship_amount_usd=1)
        response = self.client.get(reverse("sponsor"))
        self.assertContains(response, reverse("profile", args=["public-donor"]))
        self.assertNotContains(response, reverse("profile", args=["private-donor"]))
        self.assertNotContains(response, reverse("profile", args=[self.user.username]))
