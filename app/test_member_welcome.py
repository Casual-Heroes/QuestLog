from types import SimpleNamespace
from unittest.mock import MagicMock

from django.test import SimpleTestCase

from app.questlog_web.member_welcome import (
    WELCOME_MESSAGES,
    ensure_member_joined_post,
)


class MemberWelcomeTests(SimpleTestCase):
    def test_has_exactly_one_hundred_unique_messages(self):
        self.assertEqual(len(WELCOME_MESSAGES), 100)
        self.assertEqual(len(set(WELCOME_MESSAGES)), 100)

    def test_creates_interactive_join_post_for_verified_member(self):
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = None
        user = SimpleNamespace(id=42, email_verified=True)

        post = ensure_member_joined_post(db, user, created_at=123456)

        self.assertEqual(post.author_id, 42)
        self.assertEqual(post.post_type, 'member_joined')
        self.assertIn(post.content, WELCOME_MESSAGES)
        self.assertEqual(post.created_at, 123456)
        db.add.assert_called_once_with(post)
        db.flush.assert_called_once()

    def test_does_not_duplicate_existing_join_post(self):
        existing = object()
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = existing
        user = SimpleNamespace(id=42, email_verified=True)

        result = ensure_member_joined_post(db, user)

        self.assertIs(result, existing)
        db.add.assert_not_called()

    def test_unverified_member_does_not_create_join_activity(self):
        db = MagicMock()
        user = SimpleNamespace(id=42, email_verified=False)

        result = ensure_member_joined_post(db, user)

        self.assertIsNone(result)
        db.query.assert_not_called()
