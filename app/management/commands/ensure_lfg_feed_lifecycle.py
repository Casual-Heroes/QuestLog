"""Add and backfill canonical LFG feed-lifecycle fields."""

import json

from django.core.management.base import BaseCommand
from sqlalchemy import inspect, text

from app.db import get_engine


class Command(BaseCommand):
    help = 'Add LFG feed promotion timestamps and canonical post references.'

    def handle(self, *args, **options):
        engine = get_engine()
        inspector = inspect(engine)
        group_columns = {c['name'] for c in inspector.get_columns('web_lfg_groups')}
        post_columns = {c['name'] for c in inspector.get_columns('web_posts')}
        with engine.begin() as db:
            if 'feed_published_at' not in group_columns:
                db.execute(text(
                    'ALTER TABLE web_lfg_groups '
                    'ADD COLUMN feed_published_at BIGINT NULL'
                ))
                self.stdout.write(self.style.SUCCESS('feed_published_at: added'))
            else:
                self.stdout.write('feed_published_at: already present')
            if 'lfg_group_id' not in post_columns:
                db.execute(text(
                    'ALTER TABLE web_posts ADD COLUMN lfg_group_id INT NULL'
                ))
                db.execute(text(
                    'CREATE INDEX idx_web_posts_lfg_group_id '
                    'ON web_posts (lfg_group_id)'
                ))
                self.stdout.write(self.style.SUCCESS('lfg_group_id: added'))
            else:
                self.stdout.write('lfg_group_id: already present')

            db.execute(text(
                'UPDATE web_lfg_groups SET feed_published_at=created_at '
                'WHERE feed_published_at IS NULL'
            ))
            rows = db.execute(text(
                "SELECT id, link_preview FROM web_posts "
                "WHERE post_type='lfg_group' AND lfg_group_id IS NULL"
            )).fetchall()
            backfilled = 0
            for post_id, raw_preview in rows:
                try:
                    preview = json.loads(raw_preview or '{}')
                    group_id = int(preview.get('group_id'))
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                db.execute(text(
                    'UPDATE web_posts SET lfg_group_id=:group_id WHERE id=:post_id'
                ), {'group_id': group_id, 'post_id': post_id})
                backfilled += 1
            terminal = "'completed','cancelled','closed'"
            db.execute(text(
                'UPDATE web_posts SET is_deleted=1 '
                'WHERE post_type=\'lfg_group\' AND lfg_group_id IN '
                f'(SELECT id FROM web_lfg_groups WHERE status IN ({terminal}))'
            ))
            db.execute(text(
                'UPDATE web_community_posts SET is_deleted=1 '
                'WHERE community_id IS NOT NULL AND parent_id IS NULL '
                'AND lfg_group_id IN '
                f'(SELECT id FROM web_lfg_groups WHERE status IN ({terminal}))'
            ))
            self.stdout.write(self.style.SUCCESS(
                f'Backfilled {backfilled} existing LFG feed post(s).'
            ))
