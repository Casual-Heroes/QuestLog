"""Read-only public collection records keyed by game category and row ID."""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings
from django.urls import reverse

from app.ffxiv.item_catalog import CatalogUnavailable, normalize_name


CATEGORIES = {
    'mounts': 'Mounts', 'minions': 'Minions', 'achievements': 'Achievements',
    'hairstyles': 'Hairstyles', 'emotes': 'Emotes', 'orchestrions': 'Orchestrion rolls',
    'spells': 'Blue Magic', 'bardings': 'Chocobo bardings', 'fashions': 'Fashion accessories',
    'records': 'Field records', 'cards': 'Triple Triad cards',
}


def catalog_path() -> Path:
    return Path(getattr(settings, 'FFXIV_COLLECTION_CATALOG_PATH',
                        Path(settings.BASE_DIR) / 'runtime_data/ffxiv/collection-catalog.sqlite3'))


@contextmanager
def open_catalog():
    try:
        connection = sqlite3.connect(catalog_path().resolve().as_uri() + '?mode=ro', uri=True)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise CatalogUnavailable from exc


def item_relationships(item_id):
    """Return exact unlocks and possible container outcomes for a game item."""
    try:
        with open_catalog() as db:
            rows = db.execute(
                'SELECT c.category, c.id, c.name FROM collection_items AS link '
                'JOIN collectibles AS c USING (category, id) '
                "WHERE link.item_id = ? AND link.relation = 'unlock' ORDER BY c.category, c.name, c.id",
                (item_id,),
            )
            unlocks = [dict(row) for row in rows]
            rewards = [dict(row) for row in db.execute(
                'SELECT item_id, name, jobs FROM contained_items WHERE container_id = ? ORDER BY name, item_id',
                (item_id,),
            )]
    except CatalogUnavailable:
        return [], []
    return unlocks, rewards


def detail(db, category, entry_id):
    row = db.execute('SELECT payload FROM collectibles WHERE category = ? AND id = ?', (category, entry_id)).fetchone()
    if not row:
        return None
    result = json.loads(row['payload'])
    result['items'] = [dict(item) for item in db.execute(
        'SELECT item_id, name, relation FROM collection_items WHERE category = ? AND id = ? ORDER BY relation, name, item_id',
        (category, entry_id),
    )]
    return result


def list_entry(row):
    record = json.loads(row['payload'])
    return {'id': row['id'], 'name': row['name'], 'icon': record.get('icon')}


def add_source_targets(db, entry):
    for source in entry.get('sources', []):
        if source.get('related_type') != 'Achievement' or type(source.get('related_id')) is not int:
            continue
        if db.execute("SELECT 1 FROM collectibles WHERE category = 'achievements' AND id = ?",
                      (source['related_id'],)).fetchone():
            source['achievement_id'] = source['related_id']
    record_id = entry.get('linked_record_id')
    if record_id:
        related = db.execute("SELECT id, name FROM collectibles WHERE category = 'records' AND id = ?",
                             (record_id,)).fetchone()
        if related:
            entry['related_record'] = dict(related)


def add_public_profile_links(category, entries):
    """Resolve name-only Lodestone rows only when the catalog match is unique."""
    try:
        with open_catalog() as db:
            for item in entries:
                if not item.get('name'):
                    continue
                achievement_id = item.get('url', '').rstrip('/').rsplit('/', 1)[-1]
                if category == 'achievements' and achievement_id.isascii() and achievement_id.isdecimal():
                    rows = db.execute('SELECT id FROM collectibles WHERE category = ? AND id = ?',
                                      (category, achievement_id)).fetchall()
                else:
                    rows = db.execute('SELECT id FROM collectibles WHERE category = ? AND search_name = ? LIMIT 2',
                                      (category, normalize_name(item['name']))).fetchall()
                if len(rows) == 1:
                    item['url'] = reverse('ffxiv_collection_entry', args=(category, rows[0]['id']))
    except CatalogUnavailable:
        return
