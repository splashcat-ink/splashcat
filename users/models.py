import hashlib
from datetime import timedelta
import re
from PIL import Image, ImageOps
import io
from uuid import uuid4

import requests
from django.contrib.auth.models import AbstractUser
from django.contrib.auth.tokens import default_token_generator
from django.contrib.sites.models import Site
from django.core.files.base import ContentFile
from django.core.validators import URLValidator
from django.db import models
from django.db.models import Prefetch
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.utils.translation import gettext_lazy as _
from django_choices_field import TextChoicesField

from battles.models import Battle, Player
from splatnet_assets.common_model_choices import XBattleDivisions, PlayerNameShown
from splatnet_assets.fields import ColorField


class User(AbstractUser):
    username = models.CharField(
        _("username"),
        max_length=30,
        unique=True,
        help_text=_(
            "Required. 30 characters or fewer. Letters, digits and @/./+/-/_ only."
        ),
        validators=[AbstractUser.username_validator],
        error_messages={
            "unique": _("A user with that username already exists."),
        },
    )
    display_name = models.CharField(_("display name"), max_length=30)
    first_name = None
    last_name = None
    verified_email = models.BooleanField(_("verified email"), default=False)
    email = models.EmailField(_("email address"), unique=True)
    preferred_pronouns = models.CharField(_("preferred pronouns"), max_length=20, blank=True, null=True)

    x_battle_division = TextChoicesField(verbose_name=_("X Battle division"), choices_enum=XBattleDivisions,
                                         default=XBattleDivisions.UNSPECIFIED)

    last_data_export = models.DateTimeField(_("last data export"), blank=True, null=True)
    data_export_pending = models.BooleanField(_("data export pending"), default=False)

    profile_picture = models.ImageField(_("profile picture"), upload_to='profile_pictures', blank=True, null=True)
    profile_cover = models.ImageField(_("profile cover"), upload_to='profile_covers', blank=True, null=True)
    page_background = models.ImageField(_("page background"), upload_to='page_backgrounds', blank=True, null=True)
    saved_favorite_color = ColorField(default="9333eaff")
    approved_to_upload_videos = models.BooleanField(_("approved to upload videos"), default=False)
    video_collection_id = models.CharField(_("video collection id"), max_length=100, blank=True, null=True)
    stripe_customer_id = models.CharField(_("stripe customer id"), max_length=100, blank=True, null=True)
    stripe_customization_until = models.DateTimeField(null=True, blank=True)
    _stripe_entitlements = models.JSONField(_("stripe entitlements"), default=list, blank=True)
    coral_friend_url = models.URLField(_("Nintendo Switch Online app friend URL"), blank=True, null=True,
                                       validators=[URLValidator(
                                           regex=r"^https:\/\/lounge\.nintendo\.com\/friendcode\/\d{4}-\d{4}-\d{4}\/[A-Za-z0-9]{10}$")])
    show_player_names = TextChoicesField(verbose_name=_("show player names"), choices_enum=PlayerNameShown,
                                         default=PlayerNameShown.ALWAYS)

    class Meta(AbstractUser.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["stripe_customer_id"],
                condition=models.Q(stripe_customer_id__isnull=False),
                name="users_user_unique_stripe_customer_id",
            ),
        ]

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        for field_name in ['profile_picture', 'profile_cover', 'page_background']:
            if update_fields is not None and field_name not in update_fields:
                continue
            image = getattr(self, field_name)
            if image and not image._committed:
                try:
                    with Image.open(image) as img:
                        img = ImageOps.exif_transpose(img)

                        img_no_exif = Image.new(img.mode, img.size)
                        img_no_exif.putdata(list(img.getdata()))

                        buffer = io.BytesIO()

                        output_format = 'JPEG'
                        img_no_exif.save(buffer, format=output_format)
                        buffer.seek(0)

                        new_filename = f"{uuid4()}.{output_format.lower()}"
                        image.save(new_filename, ContentFile(buffer.read()), save=False)
                except Exception as e:
                    print(f"Error processing image for {field_name}: {e}")

        super().save(*args, **kwargs)

    @property
    def has_paid_customization(self):
        return self.stripe_customization_until is not None and self.stripe_customization_until > timezone.now()

    @property
    def coral_friend_code(self):
        if not self.coral_friend_url:
            return None
        matches = re.search(r"^https://lounge\.nintendo\.com/friendcode/(\d{4}-\d{4}-\d{4})/[A-Za-z0-9]{10}$",
                            self.coral_friend_url)
        if matches:
            return matches.group(1)

    @property
    def favorite_color(self):
        if self.has_paid_customization:
            return self.saved_favorite_color

    @property
    def display_sponsor_badge(self):
        if self.has_paid_customization:
            return True
        github_link = getattr(self, "github_link", None)
        return github_link is not None and github_link.is_sponsor and github_link.is_sponsor_public

    def get_full_name(self):
        return self.display_name.strip()

    def get_short_name(self):
        return self.display_name.strip()

    def get_absolute_url(self):
        return reverse("profile", kwargs={"username": self.username})

    @property
    def has_mastodon_account(self):
        return False  # Token.objects.filter(user=self, client_id=1).exists()

    @property
    def is_verified_for_export_download(self):
        return (
            self.verified_email
            and self.date_joined < timezone.now() - timedelta(days=1)
            and self.battles.count() >= 5
        )

    def get_latest_battle(self):
        try:
            return self.battles.with_prefetch().latest('played_time')
        except Battle.DoesNotExist:
            return None

    @property
    def get_splashtag(self):
        try:
            player_prefetch_queryset = Player.objects \
                .select_related('title_adjective__string', 'title_subject__string', 'nameplate_background__image',
                                'nameplate_badge_1__image', 'nameplate_badge_2__image', 'nameplate_badge_3__image',
                                'nameplate_badge_1__description', 'nameplate_badge_2__description',
                                'nameplate_badge_3__description').filter(is_self=True)
            player_prefetch = Prefetch(
                'teams__players',
                queryset=player_prefetch_queryset,
            )
            return self.battles.prefetch_related(player_prefetch).latest('played_time').splashtag
        except Battle.DoesNotExist:
            return None

    def get_npln_id(self):
        try:
            player_prefetch_queryset = Player.objects \
                .only('npln_id').filter(is_self=True)
            player_prefetch = Prefetch(
                'teams__players',
                queryset=player_prefetch_queryset,
            )
            return self.battles.prefetch_related(player_prefetch).latest('played_time').player.npln_id
        except Battle.DoesNotExist:
            return None

    def send_verification_email(self):
        if not self.verified_email:
            site = Site.objects.get_current()
            token = default_token_generator.make_token(self)
            message_contents = render_to_string('emails/verify_email.txt', {
                'user': self,
                'token': token,
                'site': site,
            })
            self.email_user('Verify your email address', message_contents)

    def get_groups(self):
        return list(self.groups_owned.all()) + list(self.group_set.all())

    def save_splatoon_identicon(self):
        response = requests.get('https://fancy.org.uk/api/nxapi/lhub-icon/splatoon-3')
        image_hash = hashlib.sha256(response.content).hexdigest()
        self.profile_picture = ContentFile(response.content, name=f'identicon-{image_hash}.png')
        self.save(update_fields=["profile_picture"])


def generate_key():
    return get_random_string(30)


class ApiKey(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='api_keys')
    key = models.CharField(max_length=40, primary_key=True, unique=True, default=generate_key)
    created = models.DateTimeField(auto_now_add=True)
    note = models.TextField(blank=True, null=True)

    def __str__(self):
        return f'API Key {self.key} (@{self.user.username})'


class GitHubLink(models.Model):
    class Meta:
        verbose_name = "GitHub Link"

    linked_user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='github_link', blank=True,
                                       null=True)
    github_id = models.IntegerField(unique=True)
    github_username = models.CharField(max_length=39)
    is_sponsor = models.BooleanField(default=False)
    is_sponsor_public = models.BooleanField(default=False)
    sponsorship_amount_usd = models.DecimalField(max_digits=8, decimal_places=2, blank=True, null=True)


class ProfileUrl(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="profile_urls")
    url = models.URLField()
    is_rel_me_verified = models.BooleanField(default=False)
