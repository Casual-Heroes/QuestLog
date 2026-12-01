from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase
from sqlalchemy import create_engine, text

from app.admin_operations.views_admin import _signup_account_counts
from app.management.commands import ensure_signup_method


def seed_schema(db):
    db.execute(text("""
        CREATE TABLE web_users (
            id INTEGER PRIMARY KEY, created_at INTEGER NOT NULL, discord_id VARCHAR(50),
            fluxer_id VARCHAR(50), is_banned INTEGER, is_disabled INTEGER,
            discord_protection_status VARCHAR(20)
        )
    """))
    db.execute(text("""
        CREATE TABLE web_page_views (
            user_id INTEGER, created_at INTEGER NOT NULL, section VARCHAR(100),
            utm_source VARCHAR(100), path VARCHAR(500), utm_campaign VARCHAR(100)
        )
    """))


def seed_signups(db):
    accounts = [
        (1, 200, 'fluxer', '1', '1', 0, 0, None),
        (2, 200, 'email', None, '2', 0, 0, None),
        (3, 200, 'discord', '3', None, 0, 0, None),
        (4, 200, None, '4', '4', 0, 0, None),
        (5, 200, None, '5', '5', 0, 0, None),
        (6, 200, None, None, '6', 0, 0, None),
        (7, 200, 'fluxer', None, '7', 0, 1, None),
        (8, 200, 'discord', '8', None, 0, 0, 'restricted'),
        (9, 200, 'email', None, None, 1, 0, None),
        (10, 99, 'fluxer', None, '10', 0, 0, None),
        (11, 200, 'discord', '11', None, 0, 0, 'appeal_pending'),
        (12, 200, None, None, '12', 0, 0, None),
    ]
    db.execute(text("""
        INSERT INTO web_users
        (id, created_at, signup_method, discord_id, fluxer_id,
         is_banned, is_disabled, discord_protection_status)
        VALUES (:id, :created, :signup, :discord, :fluxer, :banned, :disabled, :protection)
    """), [dict(zip(
        ('id', 'created', 'signup', 'discord', 'fluxer', 'banned', 'disabled', 'protection'),
        account,
    )) for account in accounts])

    events = [
        (1, 'discord', 'succeeded'),  # Persisted origin takes precedence.
        (4, 'fluxer', 'succeeded'),
        (4, 'fluxer', 'succeeded'),  # Duplicate evidence still counts one account.
        (5, 'discord', 'succeeded'),
        (5, 'fluxer', 'succeeded'),  # Conflicting history has no verified origin.
        (None, 'fluxer', 'succeeded'),  # Browser events have no server-bound user.
        (6, 'fluxer', 'method_selected'),
        (12, 'email', 'succeeded'),
    ]
    db.execute(text("""
        INSERT INTO web_page_views
        (user_id, created_at, section, utm_source, path, utm_campaign)
        VALUES (:id, 205, 'interaction', 'registration', :path, :context)
    """), [
        {
            'id': user_id,
            'path': f'/interaction/registration_{event}',
            'context': f'intent=general|method={method}|detail=success|device=desktop',
        }
        for user_id, method, event in events
    ])


class SignupAttributionTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        with self.engine.begin() as db:
            seed_schema(db)

    def test_migration_preserves_existing_rows_and_can_be_repeated(self):
        with self.engine.begin() as db:
            db.execute(text("INSERT INTO web_users (id, created_at) VALUES (1, 100)"))
        with patch.object(ensure_signup_method, 'get_engine', return_value=self.engine):
            with self.assertRaisesMessage(CommandError, 'web_users.signup_method is missing'):
                call_command('ensure_signup_method', '--check', stdout=StringIO())
            for args in ((), (), ('--check',)):
                call_command('ensure_signup_method', *args, stdout=StringIO())
        with self.engine.connect() as db:
            self.assertEqual(db.execute(text('SELECT id, signup_method FROM web_users')).all(), [(1, None)])

    def test_counts_original_signup_against_current_provider_links(self):
        with patch.object(ensure_signup_method, 'get_engine', return_value=self.engine):
            call_command('ensure_signup_method', stdout=StringIO())
        with self.engine.begin() as db:
            seed_signups(db)
            expected = {'email': 2, 'discord': 1, 'fluxer': 2, 'unknown': 2}
            self.assertEqual(_signup_account_counts(db, 100), expected)
            db.execute(text("UPDATE web_users SET discord_id='linked', fluxer_id=NULL WHERE id=2"))
            self.assertEqual(_signup_account_counts(db, 100), expected)
