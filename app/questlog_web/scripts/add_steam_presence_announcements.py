#!/usr/bin/env python3
"""Add the explicit Steam game-launch announcement opt-in."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "casualsite.settings")

import django

from sqlalchemy import text

django.setup()

from app.db import get_engine


def run():
    with get_engine().connect() as db:
        exists = db.execute(text(
            "SELECT 1 FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='web_users' "
            "AND COLUMN_NAME='announce_game_launches' LIMIT 1"
        )).fetchone()
        if not exists:
            db.execute(text(
                "ALTER TABLE web_users ADD COLUMN announce_game_launches "
                "BOOLEAN NOT NULL DEFAULT FALSE AFTER show_playing_status"
            ))
            print("Added web_users.announce_game_launches.")
        else:
            print("web_users.announce_game_launches already exists - skipping.")
        db.commit()


if __name__ == "__main__":
    run()
