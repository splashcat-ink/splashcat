from django.db import migrations, models


def normalize_stripe_customer_ids(apps, schema_editor):
    users = apps.get_model("users", "User").objects.using(schema_editor.connection.alias)
    users.filter(stripe_customer_id="").update(stripe_customer_id=None)
    if (
        users.exclude(stripe_customer_id__isnull=True)
        .order_by()
        .values("stripe_customer_id")
        .annotate(customer_count=models.Count("pk"))
        .filter(customer_count__gt=1)
        .exists()
    ):
        raise RuntimeError("Resolve duplicate Stripe customer IDs using verified billing records before migrating.")


class Migration(migrations.Migration):
    dependencies = [("users", "0029_user_show_player_names_and_more")]

    operations = [
        migrations.AddField(
            model_name="user",
            name="stripe_customization_until",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(normalize_stripe_customer_ids, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="user",
            constraint=models.UniqueConstraint(
                fields=("stripe_customer_id",),
                condition=models.Q(stripe_customer_id__isnull=False),
                name="users_user_unique_stripe_customer_id",
            ),
        ),
    ]
