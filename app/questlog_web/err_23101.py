"""Shared ERR 2.3.11.3 sources for the website, reference and desktop."""
from copy import deepcopy
from functools import lru_cache
import gzip
import hashlib
import json
from pathlib import Path

VERSION = '2.3.11.3'
ROOT = Path(__file__).resolve().parents[1] / 'runtime_data/err_matched/releases/err-2.3.11.3-v1'
RECEIPT_SHA256 = '48cfc8c60cd45cf2c4fa66231168029743557048ef7c0425289067ac14944efe'


@lru_cache(maxsize=1)
def receipt():
    raw = (ROOT / 'receipt.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != RECEIPT_SHA256:
        raise RuntimeError('ERR matched release receipt mismatch')
    result = json.loads(raw)
    if result['version'] != VERSION:
        raise RuntimeError('ERR matched release version mismatch')
    return result


def read(name):
    raw = (ROOT / name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != receipt()['files'][name]:
        raise RuntimeError(f'ERR matched release artifact mismatch: {name}')
    return raw


@lru_cache(maxsize=1)
def atlas():
    return json.loads(gzip.decompress(read('err_maps.json.gz')))


@lru_cache(maxsize=1)
def catalog():
    return json.loads(read('catalog-additions.json'))


def map_payload():
    dataset = atlas()
    base = {key: dataset[key] for key in ('game', 'regulation_version', 'canvas', 'layers', 'kinds', 'markers')}
    base.update(map_marker_release=VERSION,
                atlas_base_regulation_version=dataset['provenance']['atlas_regulation_version'],
                geometry_source=dataset['provenance']['geometry_source'],
                weapon_release_versions={'acquisition_version': VERSION, 'calculation_version': VERSION,
                                         'calculation_upgrade_pending': False})
    return deepcopy(base)


WEAPON_SKILLS_PATH = ROOT / 'weapon-skills.json'
WEAPON_SKILLS_SHA256 = '04dade91e9fdfe5955c6357fed64bc6bf81b6afbd7994df241e01d116d2e53f9'


@lru_cache(maxsize=1)
def weapon_skills():
    raw = WEAPON_SKILLS_PATH.read_bytes()
    if hashlib.sha256(raw).hexdigest() != WEAPON_SKILLS_SHA256:
        raise RuntimeError('ERR weapon skill inventory checksum mismatch')
    data = json.loads(raw)
    if data['version'] != VERSION:
        raise RuntimeError('ERR weapon skill inventory version mismatch')
    return data['skills']


def equipment(category):
    from .err_combat_release import receipt as combat_receipt
    dataset = atlas()
    records = deepcopy(dataset['records'][{
        'armor': 'armor', 'weapon': 'weapons', 'talisman': 'talismans',
    }[category]])
    if category == 'weapon':
        skills = weapon_skills()
        if set(skills) != {str(row['id']) for row in records}:
            raise RuntimeError('ERR weapon skill inventory is incomplete')
        for row in records:
            row['skill'] = dict(skills[str(row['id'])])
    return {'game': 'err', 'version': VERSION, 'regulation_version': VERSION,
            'source_archive_sha256': dataset['source_archive_sha256'],
            'source_member_sha256': receipt()['files']['err_maps.json.gz'],
            'regulation_source_sha256': combat_receipt()['artifacts'][category + '.json.gz'],
            'records': records}


@lru_cache(maxsize=1)
def pickups_by_id():
    from django.utils.html import strip_tags
    from django.utils.text import slugify
    from .views_er_err_catalog import _map_url
    markers = {row['id']: row for row in catalog()['markers']}
    rows = {}
    for record in catalog()['records']:
        if record['kind'] != 'spell':
            continue
        item_id = record['id']
        item = {**record, 'kind': 'Incantation', 'icon_category': 'spell',
                'route_key': f'goods-{item_id}-{slugify(record["name"])}',
                'caption': record['description'],
                'description': strip_tags(record['short_description']),
                'fp_cost': record['calculation']['mp'],
                'weight': 0.0, 'event_locations': []}
        acquisitions = []
        for route in record['acquisitions']:
            marker = markers[route['marker_id']]
            coords = {'map_layer': marker['layer'], 'map_x': marker['x'], 'map_y': marker['y']}
            acquisition = {**route, **coords, 'quantity': 1, 'regulation_version': VERSION,
                           'description': f'Pick it up in {route["label"]}.'}
            acquisition['url'] = _map_url('elden-ring-reforged', acquisition, record['name'], 'spell')
            acquisitions.append(acquisition)
        item['acquisitions'] = acquisitions
        rows[item_id] = item
    return rows


def update_goods(rows):
    fresh = pickups_by_id()
    texts = catalog()['updated_captions']
    retired_shops = frozenset(catalog()['removed_shop_rows'])
    for row in rows:
        if caption := texts.get(str(row.get('id'))):
            row['caption'] = caption
        if 'acquisitions' in row:
            row['acquisitions'] = [entry for entry in row['acquisitions'] if not (
                entry.get('source_id') in retired_shops and entry.get('source_type') in {'shop', 'purchase', 'merchant'})]
    release_rows = _goods_review_rows()
    for row in rows:
        if current := release_rows.get(row.get('id')):
            for key in ('fp_cost', 'hp_cost', 'max_quantity', 'sell_value', 'price', 'weight'):
                if key in current:
                    row[key] = current[key]
            changes = {method.get('source_id'): method for method in current.get('acquisitions', ())
                       if method.get('regulation_version') == VERSION}
            retired = {56913400, 56913410, 37115}
            existing = {method.get('source_id') for method in row.get('acquisitions', ())}
            row['acquisitions'] = [
                {**method, **changes[method['source_id']]} if method.get('source_id') in changes else method
                for method in row.get('acquisitions', ()) if method.get('source_id') not in retired
            ] + [dict(method) for key, method in changes.items() if key not in existing]
    return [row for row in rows if row.get('id') not in fresh] + deepcopy(list(fresh.values()))


@lru_cache(maxsize=1)
def _goods_review_rows():
    return {row['id']: row for row in json.loads(gzip.decompress(read('err_goods.current.json.gz')))}



def optional_acquisitions(stable_id):
    return [deepcopy(row) for row in catalog()['optional_acquisitions'].get(stable_id, ())]


def icon_key(category, normalized_name):
    for record in catalog()['records']:
        if (record['kind'] == category and record['name'].casefold().replace('’', "'") == normalized_name):
            return f'err-{VERSION}/icons/{record["icon_id"]}.webp'
    return ''


def public_asset(key):
    entries = catalog()['webp_icons']
    if key not in entries:
        return None
    name = entries[key]
    body = read(name)
    return ROOT / name, {'mime': 'image/webp', 'sha256': receipt()['files'][name], 'bytes': len(body)}


def spell_detail(spell_id):
    source = pickups_by_id().get(spell_id)
    if source is None:
        return None
    from .er_err_site_release import item_icon_url
    calculation = source['calculation']
    route = source['acquisitions'][0]
    return {'id': spell_id, 'regulation_id': spell_id, 'name': source['name'], 'game': 'err',
            'spell_type': source['kind'], 'school': 'Hornsent', 'image_url': item_icon_url('err', 'spell', source['name']),
            'description': source['caption'], 'fp_cost': calculation['mp'], 'stamina_cost': calculation['stamina'],
            'slots_required': calculation['slotLength'], 'int_requirement': 0,
            'fai_requirement': calculation['requirementFaith'], 'arc_requirement': 0,
            'acquisition_type': 'World pickup', 'acquisition_detail': route['description'],
            'location_region': route['label'], 'map_url': route['url'], 'regulation_verified': True,
            'regulation_version': VERSION, 'resource_scale': 100}


def extra_spell_choices(existing, query, spell_type):
    known = {str(row[1]).casefold() for row in existing}
    rows = list(existing)
    for identifier, source in pickups_by_id().items():
        name = source['name']
        if name.casefold() in known or query.casefold() not in name.casefold():
            continue
        if spell_type and spell_type.casefold() != 'incantation':
            continue
        numbers = source['calculation']
        rows.append((identifier, name, 'Incantation', numbers['mp'], numbers['slotLength'], 0,
                     numbers['requirementFaith'], 0, None, 'Hornsent'))
    return sorted(rows, key=lambda row: (row[2] or '', row[1]))



@lru_cache(maxsize=1)
def historical_goods_ids():
    return frozenset(row['id'] for row in json.loads(read('err_goods.history-index.json')))


def stance_regulation():
    return json.loads(gzip.decompress(read('stance-regulation.json.gz')))
