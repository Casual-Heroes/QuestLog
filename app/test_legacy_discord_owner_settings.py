"""Exercise server-side legacy Discord account settings without live accounts."""
import os
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.context_processors import subscription_info
from app.views import _leaderboard_hidden_discord_ids


class LegacyDiscordOwnerSettingsTests(SimpleTestCase):
    def test_hidden_users_ignore_invalid_values_and_duplicates(self):
        with patch.dict(os.environ, {
            'DISCORD_LEADERBOARD_HIDDEN_USER_IDS': f'42,err,42, 73 ,0,{2**64}',
        }):
            self.assertEqual(_leaderboard_hidden_discord_ids(), ('42', '73'))

    @patch('app.context_processors._get_emoji_map_json', return_value='{}')
    def test_site_management_requires_the_configured_owner(self, _emoji_map):
        request = RequestFactory().get('/questlog/')
        request.session = {'discord_user': {'id': '42'}}
        for owner, expected in [('42', True), ('73', False), ('', False)]:
            with patch.dict(os.environ, {'BOT_OWNER_ID': owner}):
                self.assertEqual(subscription_info(request)['is_legacy_bot_owner'], expected)
