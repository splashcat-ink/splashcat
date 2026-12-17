from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from battles.models import Battle
from splatnet_assets.models import Image, LocalizationString, Stage
from users.models import ApiKey, User


@override_settings(DEBUG=True)
class BattleSummaryRetirementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.uploader = User.objects.create_user(
            username="uploader",
            email="uploader@example.com",
            verified_email=True,
            stripe_customization_until=timezone.now() + timedelta(days=1),
            _stripe_entitlements=["assistant", "ai-battle-descriptions"],
        )
        stage_name = LocalizationString.objects.create(
            internal_id="stage-fixture", type=LocalizationString.Type.OTHER, string_en_us="Test Stage",
        )
        image = Image.objects.create(image="splatnet_assets/test.png", type="stage", asset_name="test")
        cls.stage = Stage.objects.create(
            internal_id="stage-fixture", splatnet_id=97, name=stage_name, image=image, image_banner=image,
        )

    def test_paid_user_cannot_read_stored_summary_in_html_or_graphql(self):
        battle = Battle.objects.create(
            uploader=self.uploader, data_type="splashcat", raw_data={}, vs_mode=Battle.VsMode.REGULAR,
            vs_rule=Battle.VsRule.TURF_WAR, vs_stage=self.stage, played_time=timezone.now(),
            duration=timedelta(minutes=3), judgement=Battle.BattleJudgement.WIN,
            gpt_description="Stored summary must not leak", gpt_description_generated=True,
        )
        self.client.force_login(self.uploader)
        # The summary rendering doesn't require a full Splatoon gear/weapon fixture.
        with patch.object(Battle, "splashtag", {"name": "Uploader", "name_id": "1234"}):
            response = self.client.get(reverse("battles:view_battle", args=[battle.pk]))
        self.assertContains(response, 'property="og:description"')
        self.assertNotContains(response, battle.gpt_description)
        self.assertNotContains(response, "Create Assistant Thread")

        result = self.client.post("/graphql", {
            "query": '{ __type(name: "Battle") { fields { name } } }',
        }, content_type="application/json").json()
        self.assertNotIn("errors", result)
        fields = {field["name"] for field in result["data"]["__type"]["fields"]}
        self.assertIn("playedTime", fields)
        self.assertTrue(fields.isdisjoint({"gptDescription", "gptDescriptionGenerated", "gptDescriptionGeneratedAt"}))

    def test_paid_user_can_upload_without_enqueuing_summary(self):
        api_key = ApiKey.objects.create(user=self.uploader)
        payload = {
            "data_type": "splashcat",
            "battle": {
                "splatnetId": "test-battle",
                "vsMode": "REGULAR",
                "vsRule": "TURF_WAR",
                "vsStageId": self.stage.splatnet_id,
                "playedTime": timezone.now().isoformat(),
                "duration": 180,
                "judgement": "WIN",
                "teams": [],
                "awards": [],
            },
        }
        with patch("celery.app.task.Task.apply_async") as enqueue:
            response = self.client.post(
                reverse("battles:upload_battle"), payload,
                content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {api_key.key}",
            )
        self.assertEqual(response.status_code, 200, response.content)
        battle = Battle.objects.get(uploader=self.uploader, splatnet_id="test-battle")
        self.assertEqual(response.json(), {"status": "ok", "battle_id": battle.pk})
        self.assertFalse(battle.gpt_description_generated)
        enqueue.assert_not_called()
