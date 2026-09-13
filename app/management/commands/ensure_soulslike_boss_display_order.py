from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_db_session


class Command(BaseCommand):
    help = "Add and backfill stable per-run boss defeat display order."

    def handle(self, *args, **options):
        with get_db_session() as db:
            column_exists = db.execute(text("""
                SELECT COUNT(*)
                FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA=DATABASE()
                  AND TABLE_NAME='sl_session_bosses'
                  AND COLUMN_NAME='display_order'
            """)).scalar() or 0
            if not column_exists:
                db.execute(text(
                    "ALTER TABLE sl_session_bosses "
                    "ADD COLUMN display_order INT NULL AFTER defeated_at"
                ))
                db.commit()

            session_ids = db.execute(text("""
                SELECT DISTINCT session_id
                FROM sl_session_bosses
                WHERE is_defeated=1 AND display_order IS NULL
            """)).scalars().all()

            updated = 0
            for session_id in session_ids:
                rows = db.execute(text("""
                    SELECT id
                    FROM sl_session_bosses
                    WHERE session_id=:sid AND is_defeated=1
                    ORDER BY COALESCE(defeated_at, 0), id
                """), {'sid': session_id}).scalars().all()
                for sequence, row_id in enumerate(rows, start=1):
                    result = db.execute(text("""
                        UPDATE sl_session_bosses
                        SET display_order=:sequence
                        WHERE id=:row_id AND display_order IS NULL
                    """), {'sequence': sequence, 'row_id': row_id})
                    updated += result.rowcount
            db.commit()

        self.stdout.write(self.style.SUCCESS(
            f"Boss display order ready; backfilled {updated} defeated bosses."
        ))
