"""Backfill recent verified members into the New Players feed."""

import time

from django.core.management.base import BaseCommand

from app.db import get_db_session
from app.questlog_web.member_welcome import ensure_member_joined_post
from app.questlog_web.models import WebPost, WebUser


class Command(BaseCommand):
    help = "Create missing New Players join activity for recent verified members."

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=30)
        parser.add_argument('--limit', type=int, default=100)
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        days = max(1, min(options['days'], 365))
        limit = max(1, min(options['limit'], 1000))
        cutoff = int(time.time()) - (days * 86400)

        with get_db_session() as db:
            users = db.query(WebUser).filter(
                WebUser.created_at >= cutoff,
                WebUser.email_verified == True,
                WebUser.is_banned == False,
                WebUser.is_disabled == False,
                WebUser.is_hidden == False,
                WebUser.allow_discovery == True,
            ).order_by(WebUser.created_at.desc()).limit(limit).all()

            if options['dry_run']:
                self.stdout.write(
                    f"{len(users)} recent verified players are eligible."
                )
                return

            created = 0
            for user in users:
                existing = db.query(WebPost.id).filter(
                    WebPost.author_id == user.id,
                    WebPost.post_type == 'member_joined',
                ).first()
                if existing:
                    continue
                ensure_member_joined_post(
                    db,
                    user,
                    created_at=user.created_at,
                )
                created += 1
            db.commit()

        self.stdout.write(
            self.style.SUCCESS(
                f"New Players activity is ready for {created} recent players."
            )
        )
