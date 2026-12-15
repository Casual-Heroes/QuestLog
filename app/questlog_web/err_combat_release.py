"""Isolated ERR 2.3.8.1 calculation inputs; historical ER receipts stay intact."""
from copy import deepcopy
from functools import lru_cache
import gzip
import hashlib
import json
import math
from pathlib import Path

VERSION = '2.3.11.3'
RELEASE_ID = 'err-2.3.11.3-combat-candidate01'
ARCHIVE_SHA256 = '2e4111925afbd5fc920e45f74d1110909080148d922c18ba9070b953b0c75eed'
ROOT = Path(__file__).resolve().parents[1] / 'runtime_data/err_combat/releases' / RELEASE_ID
RECEIPT_SHA256 = 'db91c73a2be990b983909fa4f19c0f1220469e0fceca191024c59c471234ef58'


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



class _BoundedJsonReader:
    """Decode one value at a time; never buffer a complete parameter table."""
    def __init__(self, stream):
        self.stream = stream
        self.buffer = ''
        self.position = 0
        self.eof = False
        self.decoder = json.JSONDecoder()

    def more(self):
        self.buffer = self.buffer[self.position:]
        self.position = 0
        chunk = self.stream.read(64 * 1024)
        self.eof = not chunk
        self.buffer += chunk
        if len(self.buffer) > 8 * 1024 * 1024:
            raise RuntimeError('ERR parameter row exceeds bounded read')

    def peek(self):
        while True:
            while self.position < len(self.buffer) and self.buffer[self.position].isspace():
                self.position += 1
            if self.position < len(self.buffer):
                return self.buffer[self.position]
            if self.eof:
                return ''
            self.more()

    def expect(self, character):
        if self.peek() != character:
            raise RuntimeError('Invalid streamed ERR parameter table')
        self.position += 1

    def value(self):
        self.peek()
        while True:
            try:
                result, end = self.decoder.raw_decode(self.buffer, self.position)
            except json.JSONDecodeError:
                if self.eof:
                    raise RuntimeError('Incomplete streamed ERR parameter value') from None
                self.more()
                continue
            # A number/literal may end exactly at a chunk boundary. Decode it
            # again after obtaining its delimiter rather than accepting a prefix.
            if (end == len(self.buffer) or (isinstance(result, (int, float))
                    and end < len(self.buffer) and self.buffer[end] in '.eE+-0123456789')) and not self.eof:
                self.more()
                continue
            self.position = end
            return result


def _category_fields(category, effect_ids, field_names):
    """Select exact verified effect fields without loading the 1GiB table.

    Verify the same compressed artifact checksum/receipt as artifact(), then
    consume its entire JSON document one row at a time. No generated sidecar,
    source substitution, checksum exception or calculator change is involved.
    """
    if category not in {'sp_effect', 'npc'}:
        raise ValueError('Unsupported streamed ERR category')
    wanted = None if effect_ids is None else frozenset(int(value) for value in effect_ids if int(value) > 0)
    names = frozenset(field_names)
    if wanted is not None and not wanted:
        return {}
    expected = receipt()['artifacts'].get(category + '.json.gz')
    if not expected:
        raise ValueError('Unregistered ERR artifact')
    path = ROOT / (category + '.json.gz')
    hashed = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(64 * 1024), b''):
            hashed.update(chunk)
    if hashed.hexdigest() != expected:
        raise RuntimeError('ERR combat artifact checksum mismatch: ' + category)
    result = {}
    metadata = {}
    count = 0
    with gzip.open(path, 'rt', encoding='utf-8') as source:
        reader = _BoundedJsonReader(source)
        reader.expect('{')
        while reader.peek() != '}':
            key = reader.value()
            if not isinstance(key, str) or key in metadata:
                raise RuntimeError('Invalid streamed ERR parameter key')
            reader.expect(':')
            if key == 'rows':
                metadata[key] = True
                reader.expect('[')
                while reader.peek() != ']':
                    row = reader.value()
                    if not isinstance(row, dict) or type(row.get('id')) is not int:
                        raise RuntimeError('Invalid streamed ERR parameter row')
                    count += 1
                    if wanted is None or row['id'] in wanted:
                        if row['id'] in result or not isinstance(row.get('fields'), dict):
                            raise RuntimeError('Invalid selected ERR parameter row')
                        result[row['id']] = {key: row['fields'][key] for key in names if key in row['fields']}
                    if reader.peek() == ']':
                        break
                    reader.expect(',')
                    if reader.peek() == ']':
                        raise RuntimeError('Invalid trailing ERR row separator')
                reader.expect(']')
            else:
                metadata[key] = reader.value()
            if reader.peek() == '}':
                break
            reader.expect(',')
            if reader.peek() == '}':
                raise RuntimeError('Invalid trailing ERR document separator')
        reader.expect('}')
        if reader.peek():
            raise RuntimeError('Trailing streamed ERR parameter content')
    if (metadata.get('game') != 'err' or metadata.get('version') != VERSION
            or metadata.get('category') != category or metadata.get('row_count') != count
            or metadata.get('rows') is not True):
        raise RuntimeError('Invalid ERR category payload')
    return result


_EFFECT_FIELDS = (
    'magParamChange', 'miracleParamChange', 'magicSubCategoryChange1',
    'magicSubCategoryChange2', 'magicSubCategoryChange3',
    'physicsAttackRate', 'magicAttackRate', 'fireAttackRate',
    'thunderAttackRate', 'darkAttackRate', 'maxHpRate',
    *(prefix + name for prefix in ('atkEnemyDmgCorrectRate_', 'atkPlayerDmgCorrectRate_')
      for name in ('Physics', 'Magic', 'Fire', 'Thunder', 'Dark')),
)


@lru_cache(maxsize=1)
def _compact_sp_effect_fields():
    # Reuse the small exact field projection across held effects, Fortunes and
    # boss HP during one worker call; do not decode the large table three times.
    return _category_fields('sp_effect', None, _EFFECT_FIELDS)


def sp_effect_fields(effect_ids, field_names):
    names = frozenset(field_names)
    if not names <= frozenset(_EFFECT_FIELDS):
        return _category_fields('sp_effect', effect_ids, names)
    rows = _compact_sp_effect_fields()
    return {identifier: {key: rows[identifier][key] for key in names if key in rows[identifier]}
            for identifier in frozenset(int(value) for value in effect_ids)
            if identifier in rows}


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
    names = tuple(prefix + name for prefix in ('atkEnemyDmgCorrectRate_', 'atkPlayerDmgCorrectRate_')
                  for name in ('Physics', 'Magic', 'Fire', 'Thunder', 'Dark'))
    fields = sp_effect_fields((9033000,), names)[9033000]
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
    """Refresh combat values using verified encounter and parameter identities.

    The prior archive remains the source for MSB/EMEVD identities. Its complete
    component records, not stale display NPC IDs or rounded HP ratios, select
    the exact current NpcParam row and resident maxHpRate multiplier.
    """
    changed = {r['id']: r for r in artifact('deltas')['NpcParam']['changed']}
    affected = [row for row in historical['final_encounter_hp.json']
                if row['game'] == 'err' and any(
                    'hp' in changed.get(component.get('npc_param_id'), {}).get('fields', {})
                    for component in row.get('components') or ())]
    npc = _category_fields('npc',
        (component['npc_param_id'] for row in affected for component in row.get('components') or ()),
        ('hp',))
    effects = sp_effect_fields(
        (effect['row_id'] for row in affected for component in row.get('components') or ()
         for effect in component.get('resident_hp_effects', ())), ('maxHpRate',))
    profiles = games['err']['bosses']
    for profile in profiles.values():
        identifier = profile.get('npc_param_id')
        fields = changed.get(identifier, {}).get('fields', {})
        # Phase and player-style profiles can combine multiple native rows.
        # Only overwrite a direct NPC value when it matches the prior input.
        for source_key, profile_key in (
            ('superArmorDurability', 'stance'),
            ('superArmorRecoverCorrection', 'stance_recovery'),
        ):
            change = fields.get(source_key)
            if change and profile.get(profile_key) == change['old']:
                profile[profile_key] = change['new']
                profile.setdefault('npc_stat_verification', {})[profile_key] = {
                    'source_npc_param_id': identifier, 'source_field': source_key,
                    'game_version': VERSION, 'archive_sha256': ARCHIVE_SHA256,
                }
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
        'from_version': receipt()['baseline'], 'to_version': VERSION,
        'handoff_archive_sha256': ARCHIVE_SHA256,
        'changed_binary_tables': receipt()['coverage']['changed_binary_tables'],
        'identity_and_geometry': 'preserved_from_checksum_verified_historical_handoffs',
    }
