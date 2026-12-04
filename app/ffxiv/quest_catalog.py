"""Versioned FFXIV quest journal and objectives."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from django.conf import settings

from app.ffxiv.item_catalog import CatalogUnavailable


def catalog_file():
    return Path(getattr(settings, 'FFXIV_QUEST_CATALOG_PATH',
                        Path(settings.BASE_DIR) / 'runtime_data/ffxiv/quest-catalog.sqlite3'))


def _catalog_path():
    return catalog_file().resolve().as_uri() + '?mode=ro'


def get_quest(quest_id):
    try:
        with closing(sqlite3.connect(_catalog_path(), uri=True)) as db:
            row = db.execute('SELECT payload FROM quests WHERE id = ?', (quest_id,)).fetchone()
    except sqlite3.Error as exc:
        raise CatalogUnavailable from exc
    return json.loads(row[0]) if row else None


def existing_quest_ids(quest_ids):
    if not quest_ids:
        return set()
    placeholders = ','.join('?' for _ in quest_ids)
    try:
        with closing(sqlite3.connect(_catalog_path(), uri=True)) as db:
            return {row[0] for row in db.execute(
                f'SELECT id FROM quests WHERE id IN ({placeholders})', tuple(quest_ids),
            )}
    except sqlite3.Error:
        return set()
