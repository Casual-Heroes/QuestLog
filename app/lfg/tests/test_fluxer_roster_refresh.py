from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from app.fluxer_guild import webhooks


class FluxerRosterRefreshTests(SimpleTestCase):
    def test_roster_edit_uses_absolute_cover_and_canonical_start(self):
        group = SimpleNamespace(
            id=65, creator_id=7, share_token='fixture', game_name='Final Fantasy XIV Online',
            title='Duty', description='Dungeon run', group_size=10, current_size=2,
            scheduled_time=1796515200, game_image_url='/api/game-artwork/igdb/t_cover_big/fixture.jpg',
            use_roles=False, tanks_needed=0, healers_needed=0, dps_needed=0,
            support_needed=0, role_schema=None, duration_hours=2, voice_link=None,
            server_invite_link=None, status='open',
        )
        db = MagicMock()
        db.query.return_value.filter_by.return_value.first.side_effect = [
            group, SimpleNamespace(display_name='Leader'),
        ]
        with (
            patch.object(webhooks, 'get_db_session', return_value=nullcontext(db)),
            patch.object(webhooks, 'queue_lfg_embed_edit') as queue,
        ):
            webhooks.queue_lfg_embed_edit_for_group(group.id)

        queue.assert_called_once()
        group_id, platform, embed = queue.call_args.args
        self.assertEqual((group_id, platform), (65, 'web'))
        self.assertEqual(embed['thumbnail'], 'https://questlog.casual-heroes.com/api/game-artwork/igdb/t_cover_big/fixture.jpg')
        self.assertEqual(embed['lfg_scheduled_time'], 1796515200)
        self.assertEqual(next(f['value'] for f in embed['fields'] if f['name'] == 'Group Size'), '2/10')
