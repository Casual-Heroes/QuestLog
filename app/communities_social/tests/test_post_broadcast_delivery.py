from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from app.questlog_web.fluxer_webhooks import (
    _public_post_media_url,
    _request_discord_webhook,
)
from app.questlog_web.views_admin import _notification_config_has_destination


class PostBroadcastConfigurationTests(SimpleTestCase):
    def test_discord_only_configuration_is_a_valid_destination(self):
        config = SimpleNamespace(
            event_type="new_post",
            channel_id=None,
            discord_webhook_url='https://discord.com/api/webhooks/id/token',
        )

        self.assertTrue(_notification_config_has_destination(config))

    def test_configuration_without_any_destination_is_not_enabled(self):
        config = SimpleNamespace(event_type="new_post", channel_id=None, discord_webhook_url=None)

        self.assertFalse(_notification_config_has_destination(config))


class PostBroadcastRequestTests(SimpleTestCase):
    def test_relative_uploaded_image_becomes_a_public_embed_url(self):
        self.assertEqual(
            _public_post_media_url('/media/uploads/questlog/post.png'),
            'https://questlog.casual-heroes.com/media/uploads/questlog/post.png',
        )

    def test_invalid_image_value_is_omitted_from_external_embed(self):
        self.assertIsNone(_public_post_media_url('uploads/private-file.png'))
        self.assertIsNone(_public_post_media_url('//other-site.example/image.png'))

    @patch('app.questlog_web.fluxer_webhooks.time.sleep')
    @patch('requests.request')
    def test_rate_limited_webhook_retries_and_preserves_wait_parameter(
        self, request, sleep
    ):
        limited = MagicMock(status_code=429)
        limited.json.return_value = {'retry_after': 0.01}
        delivered = MagicMock(status_code=200)
        delivered.json.return_value = {'id': 'message-1'}
        request.side_effect = [limited, delivered]

        response = _request_discord_webhook(
            'POST',
            'https://discord.com/api/webhooks/id/token',
            {'embeds': [{'title': 'Test'}]},
            wait_for_message=True,
        )

        self.assertIs(response, delivered)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args.kwargs['params'], {'wait': 'true'})
        sleep.assert_called_once()

    @patch('requests.request')
    def test_permanent_webhook_failure_is_returned_without_retry(self, request):
        rejected = MagicMock(status_code=404)
        request.return_value = rejected

        response = _request_discord_webhook(
            'POST',
            'https://discord.com/api/webhooks/id/token',
            {'embeds': []},
        )

        self.assertIs(response, rejected)
        request.assert_called_once()
