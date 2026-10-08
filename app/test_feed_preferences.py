import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase
from sqlalchemy import select

from app.questlog_web.models import WebPost, WebUser
from app.questlog_web.views_social import (
    _feed_preferences,
    _filter_regular_feed_query,
    api_feed_preferences,
)


def _undecorated(view):
    while hasattr(view, '__wrapped__'):
        view = view.__wrapped__
    return view


class FeedPreferenceTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_missing_preferences_default_to_everything_visible(self):
        preferences = _feed_preferences(SimpleNamespace())
        self.assertEqual(preferences, {
            'feed_show_posts': True,
            'feed_show_lfg': True,
            'feed_show_community': True,
        })

    def test_regular_post_and_play_together_filters_are_canonical(self):
        base = select(WebPost)
        posts_sql = str(_filter_regular_feed_query(base, {
            'feed_show_posts': True,
            'feed_show_lfg': False,
        }).compile(compile_kwargs={'literal_binds': True}))
        lfg_sql = str(_filter_regular_feed_query(base, {
            'feed_show_posts': False,
            'feed_show_lfg': True,
        }).compile(compile_kwargs={'literal_binds': True}))
        empty_sql = str(_filter_regular_feed_query(base, {
            'feed_show_posts': False,
            'feed_show_lfg': False,
        }).compile(compile_kwargs={'literal_binds': True}))

        self.assertIn("web_posts.post_type != 'lfg_group'", posts_sql)
        self.assertIn("web_posts.post_type = 'lfg_group'", lfg_sql)
        self.assertIn('web_posts.id IS NULL', empty_sql)

    def test_api_rejects_turning_every_feed_type_off(self):
        request = self.factory.put(
            '/api/feed/preferences/',
            data=json.dumps({
                'feed_show_posts': False,
                'feed_show_lfg': False,
                'feed_show_community': False,
            }),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(
            id=7,
            feed_show_posts=True,
            feed_show_lfg=True,
            feed_show_community=True,
        )

        response = _undecorated(api_feed_preferences)(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn('at least one', response.content.decode())

    def test_api_get_returns_saved_account_choices(self):
        request = self.factory.get('/api/feed/preferences/')
        request.web_user = SimpleNamespace(
            id=7,
            feed_show_posts=True,
            feed_show_lfg=False,
            feed_show_community=True,
        )

        response = _undecorated(api_feed_preferences)(request)
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload['preferences'], {
            'feed_show_posts': True,
            'feed_show_lfg': False,
            'feed_show_community': True,
        })

    def test_api_persists_valid_account_preferences(self):
        request = self.factory.put(
            '/api/feed/preferences/',
            data=json.dumps({'feed_show_lfg': False}),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(
            id=7,
            feed_show_posts=True,
            feed_show_lfg=True,
            feed_show_community=True,
        )
        stored_user = SimpleNamespace(
            id=7,
            feed_show_posts=True,
            feed_show_lfg=True,
            feed_show_community=True,
            updated_at=0,
        )
        db = MagicMock()
        db.query.return_value.filter_by.return_value.first.return_value = stored_user
        session_context = MagicMock()
        session_context.__enter__.return_value = db
        session_context.__exit__.return_value = False

        with patch('app.questlog_web.views_social.get_db_session', return_value=session_context):
            response = _undecorated(api_feed_preferences)(request)

        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(payload['preferences']['feed_show_lfg'])
        self.assertFalse(stored_user.feed_show_lfg)
        db.commit.assert_called_once()

    def test_model_defaults_all_feed_types_on(self):
        user = WebUser()
        self.assertIsNone(user.feed_show_posts)
        self.assertEqual(WebUser.__table__.c.feed_show_posts.server_default.arg, '1')
        self.assertEqual(WebUser.__table__.c.feed_show_lfg.server_default.arg, '1')
        self.assertEqual(WebUser.__table__.c.feed_show_community.server_default.arg, '1')
