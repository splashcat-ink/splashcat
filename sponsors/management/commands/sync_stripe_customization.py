import stripe
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from sponsors.billing import BillingUnavailable, check_customization_price, sync_customization_access
from users.models import User


class Command(BaseCommand):
    help = "Reconcile paid customization with Stripe, or verify the configured annual Price."

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--user-id", type=int, help="Reconcile only this linked user.")
        mode.add_argument("--check-price", action="store_true", help="Verify the annual Price without changing access.")

    def handle(self, *args, user_id=None, check_price=False, **options):
        if check_price:
            try:
                check_customization_price()
            except BillingUnavailable as exc:
                raise CommandError(str(exc)) from exc
            except stripe.StripeError as exc:
                raise CommandError(f"Could not read the Stripe Price ({type(exc).__name__}).") from exc
            self.stdout.write(self.style.SUCCESS("Stripe Price is active at US$20/year."))
            return

        users = User.objects.filter(stripe_customer_id__isnull=False).order_by("pk")
        if user_id is not None:
            users = users.filter(pk=user_id)
        synced = failed = 0
        for pk, customer_id in users.values_list("pk", "stripe_customer_id").iterator():
            try:
                sync_customization_access(customer_id)
            except (BillingUnavailable, stripe.StripeError, DatabaseError) as exc:
                self.stderr.write(f"Could not reconcile user {pk} ({type(exc).__name__}).")
                failed += 1
            else:
                synced += 1
        if failed:
            raise CommandError(f"Stripe reconciliation failed for {failed} user(s); {synced} succeeded.")
        if user_id is not None and not synced:
            raise CommandError(f"User {user_id} does not have a linked Stripe customer.")
        self.stdout.write(self.style.SUCCESS(f"Reconciled {synced} Stripe customer(s)."))
