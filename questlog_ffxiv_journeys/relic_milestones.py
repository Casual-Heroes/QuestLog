"""Versioned relic scope discovery and grouped readback for an existing Journey."""
from hashlib import sha256
import json
import time

from django.urls import reverse
from app.alfador_tracker.protocol import SCOPES
from app.alfador_tracker.views import endpoint
from app.ffxiv import item_catalog
from . import milestones, state

DOMAIN = 'relic_milestones'
FAMILIES = ('zodiac', 'anima', 'eureka', 'resistance', 'manderville', 'phantom')


def fingerprint(ids):
    return sha256(json.dumps(ids, separators=(',', ':')).encode()).hexdigest()


def scope(pin, catalog):
    if pin is None:
        return None
    try:
        ids = json.loads(pin['ids'])
    except (ValueError, TypeError):
        return None
    if not isinstance(ids, list) or any(type(i) is not int for i in ids):
        return None
    ids = sorted(ids)
    if ids == [2857]:
        return 'blade_2857', ids
    if ids == sorted(catalog) and len(ids) == 372:
        return 'relic_372', ids
    return None


@endpoint(['GET'], scope=SCOPES[2])
def discovery(request, db, principal, journey_id):
    now = int(time.time())
    row = milestones.authorized(db, principal.owner, journey_id, now, principal=principal)
    value = json.loads(row['state'])
    active = milestones.current(value, now)
    pin = milestones.producer_rows(db, journey_id).get(DOMAIN)
    catalog, _ = milestones.contract()
    approved = scope(pin, catalog[DOMAIN])
    producer = None
    if approved:
        name, ids = approved
        cursor = milestones.cursor(db, row, DOMAIN, value) if active else None
        producer = {'scope': name, 'ids_count': len(ids), 'ids_sha256': fingerprint(ids),
                    'game_build': pin['game_build'], 'producer': pin['producer'],
                    'last_sequence': cursor['sequence'] if cursor else 0}
    return {'schema': 'questlog.ffxiv.relic-milestone-discovery.v1', 'journey_id': journey_id,
            'catalog_sha256': milestones.CATALOG_PIN, 'batch_limit': 32, 'max_write_bytes': 8192,
            'freshness_seconds': state.LEASE, 'generation': value['generation'] if active else None,
            'producer': producer}


def group(entries):
    catalog, _ = milestones.contract()
    names = {}
    ids = sorted({item_id for entry in entries for item_id in catalog[DOMAIN][entry['record_id']]['item_ids']})
    if ids:
        try:
            with item_catalog.open_catalog() as db:
                names = {r['id']: r['name'] for r in db.execute(
                    'SELECT id,name FROM items WHERE id IN (' + ','.join('?' for _ in ids) + ')', ids)}
        except item_catalog.CatalogUnavailable:
            pass
    grouped = {}
    for entry in entries:
        named = catalog[DOMAIN][entry['record_id']]
        items = [{'id': item_id, 'name': names.get(item_id, f'Item {item_id}'),
                  'url': reverse('ffxiv_item', args=[item_id])} for item_id in named['item_ids']]
        label = ('Blade’s Honor and Blade’s Fortitude' if entry['record_id'] == 2857
                 else ' / '.join(item['name'] for item in items))
        step = {**{key: entry[key] for key in ('record_id', 'source', 'state', 'observed_at', 'freshness')},
                'step': named['step'], 'name': label, 'items': items}
        grouped.setdefault(named['family'], {}).setdefault(named['job'], []).append(step)
    return [{'family': family, 'jobs': [
        {'job': job, 'steps': sorted(steps, key=lambda item: (item['step'], item['record_id']))}
        for job, steps in sorted(grouped[family].items())]}
        for family in FAMILIES if family in grouped]


@endpoint(['GET'], scope=SCOPES[2])
def read(request, db, principal, journey_id):
    value = milestones.read(db, principal, journey_id, int(time.time()))
    return {'schema': 'questlog.ffxiv.relic-milestone-read.v1', 'journey_id': value['journey_id'],
            'catalog_sha256': value['catalog_sha256'], 'families': group(value[DOMAIN])}
