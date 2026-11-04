"""Isolated ERR 2.3.8.1 calculation inputs; historical ER receipts stay intact."""
from copy import deepcopy
from functools import lru_cache
import gzip
import hashlib
import json
import math
from pathlib import Path

VERSION = '2.3.8.1'
RELEASE_ID = 'err-2.3.8.1-combat-v2'
ARCHIVE_SHA256 = '7b8f16f6b92232fa31f3760c03f9ecb0c2d33becf3c8da3dcad3856290fc2a67'
ROOT = Path(__file__).resolve().parents[1] / 'runtime_data/err_combat/releases' / RELEASE_ID
RECEIPT_SHA256 = '1a618b68e46c82e8de7d80de52fde70378a46aba74a9010dee32b7734f73276b'


@lru_cache(maxsize=1)
def receipt():
    raw = (ROOT / 'receipt.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != RECEIPT_SHA256:
        raise RuntimeError('ERR combat receipt checksum mismatch')
    result = json.loads(raw)
    if (result.get('version') != VERSION or result.get('archive_sha256') != ARCHIVE_SHA256
            or len(result.get('categories', ())) != 32):
        raise RuntimeError('Invalid ERR combat promotion contract')
    return result


@lru_cache(maxsize=36)
def artifact(name):
    # Only manifest-owned, fixed application keys reach the filesystem.
    expected = receipt()['artifacts'].get(name + '.json.gz')
    if not expected or '/' in name or '\\' in name:
        raise ValueError('Unsupported ERR artifact')
    raw = (ROOT / (name + '.json.gz')).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise RuntimeError('ERR combat artifact checksum mismatch: ' + name)
    return json.loads(gzip.decompress(raw))


def categories():
    return frozenset(receipt()['categories'])


def verify_effect_contract(contract):
    """Carry a deterministic contract only if no referenced effect was changed.

    This deliberately conservative walk includes numeric keys and values, not
    only expected evidence keys, so a new contract layout cannot bypass it.
    """
    def ids(value):
        if isinstance(value, int):
            yield value
        elif isinstance(value, dict):
            for key, child in value.items():
                if str(key).isdigit():
                    yield int(key)
                yield from ids(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                yield from ids(child)
    delta = artifact('deltas')['SpEffectParam']
    changed = {row['id'] for row in delta['changed'] + delta['removed']}
    if changed.intersection(ids(contract)):
        raise RuntimeError('Changed ERR effect requires an explicit deterministic contract migration')
    contract['current_release_verification'] = {
        'game_version': VERSION, 'archive_sha256': ARCHIVE_SHA256,
        'status': 'unchanged_referenced_effects',
    }
    return contract


def apply_goods(rows):
    goods_changes = {r['id']: r['fields'] for r in artifact('deltas')['EquipParamGoods']['changed']}
    shop_changes = {r['id']: r['fields'] for r in artifact('deltas')['ShopLineupParam']['changed']}
    for row in rows:
        change = goods_changes.get(row.get('id', row.get('regulation_id')), {})
        if 'consumeMP' in change:
            row['fp_cost'] = change['consumeMP']['new']
        for acquisition in row.get('acquisitions', ()):
            fields = shop_changes.get(acquisition.get('source_id'), {})
            if 'value' in fields:
                acquisition['price'] = fields['value']['new']
                acquisition['value'] = fields['value']['new']
                acquisition['regulation_version'] = VERSION
    return rows


def refresh_fortune_contract(contract):
    # This stable Fortune binding is independently used by the existing ERR
    # builder's weight-source exporter. The old deterministic contract carried
    # only END/equip load and omitted the attack-rate drawback entirely.
    fields = next(r['fields'] for r in category_payload('sp_effect')['rows'] if r['id'] == 9033000)
    bulwark = contract['main_fortunes']['Bulwark']
    for public, prefix in (('attackPve', 'atkEnemyDmgCorrectRate_'),
                           ('attackPvp', 'atkPlayerDmgCorrectRate_')):
        bulwark[public] = {str(index): round(float(fields[prefix+name]), 6)
                          for index, name in enumerate(('Physics','Magic','Fire','Thunder','Dark'))}
    contract['current_release_verification'] = {
        'game_version': VERSION, 'archive_sha256': ARCHIVE_SHA256,
        'status': 'unchanged_effects_carried_forward_and_changed_Bulwark_rates_recomputed',
        'recomputed_source_row': 9033000,
    }
    return contract


def category_payload(category):
    if category not in categories():
        raise ValueError('Unsupported ERR category')
    value = artifact(category)
    if (value.get('game') != 'err' or value.get('version') != VERSION
            or value.get('category') != category or value.get('row_count') != len(value.get('rows', ()))):
        raise RuntimeError('Invalid ERR category payload')
    return value


def apply_aow(payload):
    """Refresh SwordArts FP costs without modifying either game's compatibility."""
    rows = {r['id']: r['fields'] for r in category_payload('sword_arts')['rows']}
    game = payload['games']['err']
    for row in game['ashes'].values():
        # Gems bind the exact SwordArts ID, not a fuzzy player-facing name.
        identifier = row.get('sword_art_id', row.get('sword_arts_id'))
        fields = rows.get(identifier)
        if fields and 'fp_costs' in row:
            for cost in row['fp_costs']:
                field = {'L2': 'useMagicPoint_L2', 'R1 follow-up': 'useMagicPoint_R1',
                         'R2 follow-up': 'useMagicPoint_R2'}.get(cost.get('input'))
                if field:
                    cost['cost'] = fields[field]
            primary = next((cost['cost'] for cost in row['fp_costs'] if cost.get('input') == 'L2'), None)
            if primary is not None:
                row['fp_cost'] = primary
    game['baseline_regulation_version'] = game.get('regulation_version')
    game['regulation_version'] = VERSION
    game['calculation_release'] = VERSION
    game['regulation_archive_sha256'] = ARCHIVE_SHA256
    game['baseline_source_archive_sha256'] = game.get('source_archive_sha256')
    game['source_archive_sha256'] = ARCHIVE_SHA256
    game['sword_arts_source_version'] = VERSION
    game['baseline_sword_arts_param_sha256'] = game.pop('sword_arts_param_sha256', None)
    game['sword_arts_category_gzip_sha256'] = receipt()['artifacts']['sword_arts.json.gz']
    return payload


def apply_bosses(games, historical):
    """Recompute changed HP using the verified encounter identity/effect chain.

    The prior archive remains the source for MSB/EMEVD identities. Its complete
    component records, not stale display NPC IDs or rounded HP ratios, select
    the exact current NpcParam row and resident maxHpRate multiplier.
    """
    npc = {r['id']: r['fields'] for r in category_payload('npc')['rows']}
    effects = {r['id']: r['fields'] for r in category_payload('sp_effect')['rows']}
    changed = {r['id']: r for r in artifact('deltas')['NpcParam']['changed']}
    profiles = games['err']['bosses']
    for row in historical['final_encounter_hp.json']:
        if row['game'] != 'err':
            continue
        components = row.get('components') or []
        if not any('hp' in changed.get(c.get('npc_param_id'), {}).get('fields', {}) for c in components):
            continue
        if row['health_pool_model'] != 'single_persistent_pool' or len(components) != 1:
            raise RuntimeError('Changed boss HP needs an explicit compound-pool migration')
        component = components[0]
        identifier = component['npc_param_id']
        fields = npc[identifier]
        multiplier = 1.0
        for effect in component.get('resident_hp_effects', ()):
            multiplier *= float(effects[effect['row_id']]['maxHpRate'])
        hp = int(fields['hp'])
        final = math.trunc(hp * multiplier)
        profile = profiles[row['boss_key']]
        previous_verification = deepcopy(profile.get('encounter_hp_verification') or {})
        profile.update({'npc_param_id': identifier, 'hp': hp, 'base_npc_hp': hp,
                        'encounter_effective_hp': final})
        profile.setdefault('area_scaling', {}).update({'area_scaled_hp': final,
                                                       'hp_multiplier': multiplier})
        profile['encounter_hp_verification'] = {
            'game_version': VERSION, 'formula': f'trunc({hp} * {multiplier!r})',
            'archive_sha256': ARCHIVE_SHA256,
            'identity_source_archive_sha256': previous_verification.get('archive_sha256'),
            'source_npc_param_id': identifier,
        }
    games['err']['regulation_version'] = VERSION
    games['err']['verification'] = {
        'status': 'carried_forward_with_verified_regulation_delta',
        'from_version': '2.3.7.1', 'to_version': VERSION,
        'handoff_archive_sha256': ARCHIVE_SHA256,
        'changed_binary_tables': receipt()['coverage']['changed_binary_tables'],
        'identity_and_geometry': 'preserved_from_checksum_verified_historical_handoffs',
    }
