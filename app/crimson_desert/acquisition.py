"""Pinned additive acquisition projection, separate from sealed R11 equipment."""
from functools import lru_cache
import hashlib
import json
import re

from . import wiki_data

ARCHIVE_SHA256 = '15f155d0bbb5a0642141eeb30f59a76b9bb652a1ba9bf45d1f8b491c3f0f4f42'
ROOT = wiki_data.ROOT.parent / '3479-r11-acquisition-r1'
ROUTE_FIELDS = frozenset({
    'kind', 'name', 'instructions', 'availability', 'probability', 'runtime_observed',
    'confirmed_pickup', 'output_enhancement_level', 'quest_name', 'station', 'fee',
    'output_role', 'account_requirement', 'death_branch_enabled', 'throw_branch_enabled',
    'store_id', 'mission_id', 'quest_id', 'character_id', 'entitlement_id', 'recipe_id',
    'target_variant_id', 'container_id', 'materials', 'material_groups', 'prerequisite',
})


def public_routes(routes):
    allowed = {'shop', 'crafting', 'mission_reward', 'equipped_item_drop', 'entitlement_reward', 'random_container'}
    output = []
    for route in routes:
        if route.get('kind') not in allowed:
            raise ValueError('Unreviewed acquisition route kind')
        if route.get('confirmed_pickup') is not False or route.get('runtime_observed') is not False or route.get('probability') is not None:
            raise ValueError('Acquisition review must not claim observed grants or chances')
        value = {key: val for key, val in route.items() if key in ROUTE_FIELDS}
        for field in ('materials', 'material_groups'):
            if field in value:
                value[field] = [{key: val for key, val in item.items() if key in {
                    'item_id', 'group_id', 'name', 'count', 'enchant_level', 'member_ids'}} for item in value[field]]
        if value.get('prerequisite'):
            prerequisite = value['prerequisite']
            value['prerequisite'] = {key: prerequisite[key] for key in ('knowledge_id', 'name') if key in prerequisite}
            value['prerequisite']['learning_items'] = [{
                'variant_id': item.get('variant_id'), 'name': item.get('name'),
                'acquisition': item.get('acquisition') or [],
                'container_sources': [{'name': container['name'],
                    'shops': [name for name in container.get('shops', []) if not name.startswith('Store_')]}
                    for container in item.get('container_sources', [])],
            } for item in prerequisite.get('learning_items', [])]
        output.append(value)
    return output


def validate_equipment(before, after):
    original = {r['variant_id']: r for r in before}
    updated = {r['variant_id']: r for r in after}
    if len(original) != len(before) or len(updated) != len(after) or original.keys() != updated.keys():
        raise ValueError('Acquisition additions changed equipment identities')
    for identity, old in original.items():
        new = updated[identity]
        if set(new) - set(old) - {'acquisition_routes', 'initial_crafting_recipes'}:
            raise ValueError('Unexpected equipment field')
        if any(key not in new or new[key] != value for key, value in old.items() if key != 'acquisition'):
            raise ValueError('Non-acquisition equipment changed')
        if not set(old.get('acquisition', [])).issubset(new.get('acquisition', [])):
            raise ValueError('Existing acquisition guidance removed')
    return updated


@lru_cache(maxsize=1)
def projection():
    if not ROOT.exists():
        return None
    receipt = json.loads((ROOT / 'installation.json').read_text())
    path = ROOT / 'player-acquisition.json'
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    if receipt['archive_sha256'] != ARCHIVE_SHA256 or receipt['baseline_manifest_sha256'] != wiki_data.MANIFEST_SHA256 or digest != receipt['projection_sha256']:
        raise ValueError('Acquisition overlay integrity mismatch')
    return json.loads(path.read_text())


def status():
    data = projection()
    return {'revision': 'acquisition-r1' if data else None,
            'archive_sha256': ARCHIVE_SHA256 if data else None,
            'baseline_manifest_sha256': wiki_data.MANIFEST_SHA256,
            'coverage': data['coverage']['public_equipment'] if data else {},
            'authored_routes_are_confirmed_pickups': False}


@lru_cache(maxsize=1)
def _entity_links():
    from .player_entities import ENTITY_DOMAINS, entity_rows
    return {(category, row['id']): {key: row[key] for key in ('name', 'category', 'database_url')}
            for category in ENTITY_DOMAINS for row in entity_rows(category)}


def display_text(text):
    """An internal store symbol is not a translated shop name or a location."""
    return re.sub(r'\bStore_[A-Za-z0-9_]+', 'shop (display name unavailable)', str(text))


def linked_routes(routes):
    output = []
    for route in routes:
        links = []
        for field, category, table in (('quest_id', 'quests', 'questinfo'), ('mission_id', 'missions', 'missioninfo'),
                                       ('character_id', 'npcs', 'characterinfo')):
            match = re.fullmatch(r'(base|dlc/dlc_01):'+table+r':(\d+)', str(route.get(field) or ''))
            if match:
                identity = match[2] if match[1] == 'base' else 'dlc_01-' + match[2]
                link = _entity_links().get((category, identity))
                if link:
                    links.append(link)
        prerequisite = route.get('prerequisite') or {}
        match = re.fullmatch(r'(base|dlc/dlc_01):knowledgeinfo:(\d+)', str(prerequisite.get('knowledge_id') or ''))
        if match:
            identity = match[2] if match[1] == 'base' else 'dlc_01-' + match[2]
            link = _entity_links().get(('knowledge', identity))
            if link:
                links.append(link)
        value = {**route, 'links': links}
        for field in ('name', 'instructions'):
            if field in value:
                value[field] = display_text(value[field])
        if value.get('prerequisite'):
            value['prerequisite'] = {**value['prerequisite'], 'learning_items': [
                {**book, 'acquisition': [display_text(note) for note in book['acquisition']]}
                for book in value['prerequisite']['learning_items']]}
        output.append(value)
    return output


def enrich(item, variant_id):
    """Called ONLY after existing player visibility/identity checks have passed."""
    data = projection()
    addition = data['items'].get(variant_id) if data else None
    if not addition:
        return item
    notes = list(dict.fromkeys(display_text(note) for note in [*(item.get('acquisition') or []), *addition['acquisition']]))
    return {**item, 'acquisition': notes, 'acquisition_routes': linked_routes(addition['acquisition_routes']),
            'initial_crafting_recipes': linked_routes(addition['initial_crafting_recipes']),
            'acquisition_revision': 'acquisition-r1'}
