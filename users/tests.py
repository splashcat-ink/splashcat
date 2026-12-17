from datetime import timedelta
from io import BytesIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image as PillowImage

from battles.models import Battle
from splatnet_album.models import AlbumImage
from splatnet_assets.common_model_choices import PlayerNameShown, XBattleDivisions
from splatnet_assets.models import Image, LocalizationString, Stage
from splatnet_assets.templatetags.mask_id import get_color
from users.forms import PasswordResetConfirmForm
from users.models import GitHubLink, User


@override_settings(DEBUG=True, MEDIA_URL="/fixture-album/", STORAGES={
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
})
class ProfileAlbumTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(username="album", email="album@example.com")
        cls.other = User.objects.create_user(username="other-album", email="other-album@example.com")
        AlbumImage.objects.bulk_create([
            AlbumImage(user=cls.owner, splatnet_url=f"https://downloads.example.invalid/{n}",
                       npln_image_id=str(n), image=f"splatnet_album/{n}.jpg", width=1280, height=720)
            for n in range(25)
        ])

    def test_public_album_pages_use_saved_images_without_external_frontend(self):
        url = reverse("profile_album", args=[self.owner.username])
        first = self.client.get(url)
        self.assertContains(first, 'href="/fixture-album/splatnet_album/24.jpg"')
        self.assertContains(first, '?page=2')
        self.assertNotContains(first, '/fixture-album/splatnet_album/0.jpg')
        self.assertNotContains(first, "downloads.example.invalid")
        self.assertNotContains(first, "new.splashcat.ink")

        second = self.client.get(url, {"page": "2"})
        self.assertContains(second, 'href="/fixture-album/splatnet_album/0.jpg"')
        self.assertNotContains(second, "/fixture-album/splatnet_album/24.jpg")

    def test_empty_album_does_not_show_another_users_images(self):
        response = self.client.get(reverse("profile_album", args=[self.other.username]))
        self.assertContains(response, "No album photos yet.")
        self.assertNotContains(response, "/fixture-album/splatnet_album/")


@override_settings(
    DEBUG=True,
    MEDIA_URL="/fixture-media/",
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class SupporterAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="profile", email="profile@example.com", display_name="Original name",
            verified_email=True,
            profile_picture="profile_pictures/profile.png", page_background="page_backgrounds/original.jpg",
            saved_favorite_color="123456ff", _stripe_entitlements=["sponsor-badge", "favorite-color", "page-backgrounds"],
        )

    def _set_expiry(self, value):
        User.objects.filter(pk=self.user.pk).update(stripe_customization_until=value)
        self.user.refresh_from_db()

    def _settings_post(self, display_name, color):
        image = BytesIO()
        PillowImage.new("RGB", (2, 2), "red").save(image, format="PNG")
        return self.client.post(reverse("users:settings"), {
            "display_name": display_name,
            "saved_favorite_color": color,
            "page_background": SimpleUploadedFile("new-background.png", image.getvalue(), content_type="image/png"),
            "x_battle_division": XBattleDivisions.UNSPECIFIED,
            "show_player_names": PlayerNameShown.ALWAYS,
            "profile_urls-TOTAL_FORMS": "0",
            "profile_urls-INITIAL_FORMS": "0",
        })

    def test_unpaid_multipart_post_saves_free_settings_but_not_paid_fields(self):
        self.client.force_login(self.user)
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            response = self._settings_post("Updated name", "#abcdef")
        self.assertRedirects(response, reverse("users:settings"), fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "Updated name")
        self.assertEqual(self.user.saved_favorite_color.to_hex(), "123456ff")
        self.assertEqual(self.user.page_background.name, "page_backgrounds/original.jpg")
        page = self.client.get(reverse("users:settings"))
        self.assertContains(page, "Get Splashcat Supporter")
        self.assertNotContains(page, 'name="saved_favorite_color"')
        self.assertNotContains(page, 'name="page_background"')

    def test_paid_settings_persist_and_renewal_reapplies_them_after_lapse(self):
        self._set_expiry(timezone.now() + timedelta(days=1))
        self.client.force_login(self.user)
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            self.assertContains(self.client.get(reverse("users:settings")), 'name="page_background"')
            response = self._settings_post("Name while subscribed", "#abcdef")
            self.assertRedirects(response, reverse("users:settings"), fetch_redirect_response=False)
            self.user.refresh_from_db()
            self.assertEqual(self.user.favorite_color.to_hex(), "abcdefff")
            background = self.user.page_background.name
            self.assertNotEqual(background, "page_backgrounds/original.jpg")
            with self.user.page_background.open() as saved_image:
                self.assertEqual(PillowImage.open(saved_image).size, (2, 2))

            self._set_expiry(timezone.now() - timedelta(seconds=1))
            self.assertIsNone(self.user.favorite_color)
            self.assertNotIn(background, render_to_string("users/includes/page-background.html", {"profile": self.user}))
            self._set_expiry(timezone.now() + timedelta(days=1))
            self.assertEqual(self.user.favorite_color.to_hex(), "abcdefff")
            self.assertIn(background, render_to_string("users/includes/page-background.html", {"profile": self.user}))

    def test_graphql_and_profile_json_only_expose_applied_color(self):
        query = '''{
            userByUsername(username: "profile") { savedFavoriteColor }
            __type(name: "User") { fields { name type { name kind } } }
        }'''
        profile_json = reverse("profile_json", args=[self.user.username])
        for expiry, expected in ((None, None), (timezone.now() + timedelta(days=1), "#123456ff")):
            with self.subTest(expiry=expiry):
                self._set_expiry(expiry)
                result = self.client.post("/graphql", {"query": query}, content_type="application/json").json()
                self.assertNotIn("errors", result)
                self.assertEqual(result["data"]["userByUsername"]["savedFavoriteColor"], expected)
                fields = {field["name"]: field["type"] for field in result["data"]["__type"]["fields"]}
                self.assertEqual(fields["savedFavoriteColor"], {"name": "Color", "kind": "SCALAR"})
                self.assertEqual(self.client.get(profile_json).json()["sponsor_favorite_color"], expected)

    def test_opengraph_hides_background_when_unpaid_and_handles_missing_paid_background(self):
        splashtag = {"name": "Profile", "name_id": "1234"}
        for template, context in (
            ("users/opengraph/user.html", {"profile_user": self.user, "splashtag": splashtag}),
            ("battles/groups/opengraph.html", {"battle_group": SimpleNamespace(creator=self.user), "splashtag": splashtag}),
        ):
            with self.subTest(template=template):
                self.user.page_background = "page_backgrounds/original.jpg"
                self.user.stripe_customization_until = None
                self.assertNotIn("original.jpg", render_to_string(template, context))
                self.user.stripe_customization_until = timezone.now() + timedelta(days=1)
                self.assertIn("original.jpg", render_to_string(template, context))
                self.user.page_background = ""
                self.assertIn("images/dark-bg.jpg", render_to_string(template, context))

    def test_mask_color_prefers_valid_uploader_then_valid_viewer_at_exact_expiration(self):
        now = timezone.now()
        viewer = User.objects.create_user(
            username="viewer", email="viewer@example.com", saved_favorite_color="fedcbaff",
            stripe_customization_until=now + timedelta(days=2),
        )
        viewer.refresh_from_db()
        self._set_expiry(now + timedelta(days=1))
        with patch("users.models.timezone.now", return_value=now):
            context = {"user": viewer}
            get_color(context, self.user)
            self.assertEqual(context["color"].to_hex(), "123456ff")
            self.user.stripe_customization_until = now
            self.assertFalse(self.user.has_paid_customization)
            context = {"user": viewer}
            get_color(context, self.user)
            self.assertEqual(context["color"].to_hex(), "fedcbaff")

    def test_github_public_recognition_does_not_grant_customization(self):
        self.assertFalse(self.user.display_sponsor_badge)
        link = GitHubLink.objects.create(linked_user=self.user, github_id=42, github_username="donor",
                                         is_sponsor=True, is_sponsor_public=False, sponsorship_amount_usd=1)
        self.assertFalse(self.user.display_sponsor_badge)
        link.is_sponsor_public = True
        link.save(update_fields=["is_sponsor_public"])
        self.assertTrue(self.user.display_sponsor_badge)
        self.assertFalse(self.user.has_paid_customization)
        self.assertIsNone(self.user.favorite_color)
        link.is_sponsor_public = False
        link.save(update_fields=["is_sponsor_public"])
        self._set_expiry(timezone.now() + timedelta(days=1))
        self.assertTrue(self.user.display_sponsor_badge)

    def test_password_reset_does_not_overwrite_newly_reconciled_billing_fields(self):
        password = "a7XX!a_New-LocalPassword23"
        form = PasswordResetConfirmForm(self.user, {"new_password1": password, "new_password2": password})
        self.assertTrue(form.is_valid(), form.errors)
        expiry = timezone.now() + timedelta(days=1)
        User.objects.filter(pk=self.user.pk).update(stripe_customer_id="cus_paid", stripe_customization_until=expiry)
        form.save()
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(password))
        self.assertEqual(self.user.stripe_customer_id, "cus_paid")
        self.assertEqual(self.user.stripe_customization_until, expiry)

    def test_stripe_customer_can_link_to_only_one_user(self):
        self.user.stripe_customer_id = "cus_unique"
        self.user.save(update_fields=["stripe_customer_id"])
        other_user = User.objects.create_user(username="other", email="other@example.com")
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.filter(pk=other_user.pk).update(stripe_customer_id=self.user.stripe_customer_id)
        other_user.refresh_from_db()
        self.assertIsNone(other_user.stripe_customer_id)

    def test_global_export_requires_verified_email_age_and_five_battles_even_when_paid(self):
        now = timezone.now()
        cutoff = now - timedelta(days=1)
        self._set_expiry(now + timedelta(days=1))
        self.client.force_login(self.user)
        self.user.verified_email = True
        self.user.date_joined = cutoff - timedelta(seconds=1)
        self.user.save(update_fields=["verified_email", "date_joined"])

        stage_name = LocalizationString.objects.create(
            internal_id="export-stage", type=LocalizationString.Type.OTHER, string_en_us="Test Stage",
        )
        image = Image.objects.create(image="splatnet_assets/test.png", type="stage", asset_name="test")
        stage = Stage.objects.create(
            internal_id="export-stage", splatnet_id=98, name=stage_name, image=image, image_banner=image,
        )
        battles = [Battle(uploader=self.user, data_type="splashcat", raw_data={}, vs_mode=Battle.VsMode.REGULAR,
                          vs_rule=Battle.VsRule.TURF_WAR, vs_stage=stage, played_time=now - timedelta(minutes=i),
                          duration=timedelta(minutes=3), judgement=Battle.BattleJudgement.WIN) for i in range(5)]
        url = reverse("battles:redirect_global_data_export")
        download = "https://downloads.example.com/export.tar.zst"
        with patch("users.models.timezone.now", return_value=now), patch(
            "battles.views.get_latest_export_download_url", return_value=download,
        ):
            Battle.objects.bulk_create(battles[:4])
            self.assertEqual(self.client.get(url).status_code, 403)
            battles[4].save()
            users = User.objects.filter(pk=self.user.pk)
            users.update(date_joined=cutoff)
            self.assertEqual(self.client.get(url).status_code, 403)
            users.update(date_joined=cutoff - timedelta(seconds=1), verified_email=False)
            self.user.refresh_from_db()
            self.assertFalse(self.user.is_verified_for_export_download)
            users.update(verified_email=True)
            self.assertRedirects(self.client.get(url), download, fetch_redirect_response=False)
