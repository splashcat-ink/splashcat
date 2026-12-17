from django.test import TestCase, override_settings

from assistant.models import SharedThread, Thread
from users.models import User


@override_settings(DEBUG=True)
class AssistantRetirementTests(TestCase):
    def test_existing_shared_thread_and_logged_in_htmx_actions_are_not_public(self):
        owner = User.objects.create_user(username='owner', email='owner@example.com', verified_email=True)
        thread = Thread.objects.create(creator=owner, openai_thread_id='thread_historical')
        share = SharedThread.objects.create(creator=owner, thread=thread, data={'message': 'private'})

        self.assertEqual(self.client.get(f'/assistant/threads/shared/{share.uuid}/').status_code, 404)
        self.client.force_login(owner)
        for path in (
            '/assistant/threads/',
            f'/assistant/threads/{thread.pk}/messages/',
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path, HTTP_HX_REQUEST='true').status_code, 404)
        for path in (
            f'/assistant/threads/{thread.pk}/messages/send/',
            f'/assistant/threads/{thread.pk}/share/',
            '/assistant/threads/create/',
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.post(path, HTTP_HX_REQUEST='true').status_code, 404)
        self.assertTrue(SharedThread.objects.filter(uuid=share.uuid).exists())
