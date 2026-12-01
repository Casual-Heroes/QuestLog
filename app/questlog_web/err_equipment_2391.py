"""Load exact-ID current ERR equipment data with separate acquisition provenance."""
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re

from . import err_combat_release
from .err_interior_acquisition import INTERIOR_ACQUISITION
from .err_reviewed_equipment import REVIEWED_EQUIPMENT
from .err_remaining_event_routes import REMAINING_EVENT_ROUTES
from .er_err_equipment_locations import SITE_OFFSET, player_map_locations, projected_coordinate

_ROOT = Path(__file__).resolve().parents[1] / 'runtime_data/err_map_site/releases/err-2.3.9.1-equipment-v1'
_SHA256 = 'b1bbb780a0de4cd03e601b9122c6ce414aed586b29696c7ad51b0af995925a0c'
_TREASURE_EVIDENCE = _ROOT.parent / 'err-2.3.9.1-treasure-evidence-v1' / 'treasure-evidence.json'
_TREASURE_EVIDENCE_SHA256 = 'cf15c9f093731903c5960f2118557841357a3922c539f90a464ef2141483f17f'


_MAP_DELTA = _ROOT.parent / 'err-2.3.9.1-map-media-v1' / 'map-entity-delta.json.gz'
_MAP_DELTA_SHA256 = '4a3441ca726542fa4121ee7d57f73aec0fd195b99c86cd06f253addd8c581214'
# Exact source identity for the two published enemy placements that moved.
_MOVED = {
    ('m60_37_47_00', 'c3360_9004', 33600020): 'Part/Enemy/c3360_9004.xml',
    ('m60_38_46_00', 'c3660_9001', 36600020): 'Part/Enemy/c3660_9001.xml',
}
_DISABLED = ('m11_10_00_00', 'cDebug_9000', 43210012)


@lru_cache(maxsize=1)
def _enemy_placement_changes():
    raw = _MAP_DELTA.read_bytes()
    if sha256(raw).hexdigest() != _MAP_DELTA_SHA256:
        raise RuntimeError('ERR equipment map delta checksum mismatch')
    data = json.loads(gzip.decompress(raw))
    if (data['schema'] != 'questlog.err.map-delta.v2'
            or data['new_version'] != err_combat_release.VERSION):
        raise RuntimeError('ERR equipment map delta release mismatch')
    entities = {(row['map_id'], row['entity_path']): row for row in data['entities']}
    disabled = entities[_DISABLED[0], 'Part/Enemy/cDebug_9000.xml']['changed_fields']
    if disabled['GameEditionDisable']['new'] != 'DisableInRelease' or int(disabled['NPCParamID']['old']) != _DISABLED[2]:
        raise RuntimeError('ERR disabled enemy placement mismatch')
    changes = {}
    for identity, path in _MOVED.items():
        row = entities[identity[0], path]
        projection = row['world_projection']
        if projection['layer'] != 'lands_between' or projection['method'] != 'elden_ring_world_grid_v1':
            raise RuntimeError('ERR equipment placement projection mismatch')
        xyz = [float(row['changed_fields'][f'Position/{axis}']['new']) for axis in 'XYZ']
        changes[identity] = xyz, projection['x'], projection['y']
    return changes


def _apply_world_grid(record):
    """Reproject invalid parent-tile placements in both open-world layers."""
    for location in record['exact_locations']:
        projection = location.get('site_projection') or {}
        xy = projected_coordinate(location)
        if not xy or all(0 <= xy[k] < 10496 for k in ('x', 'y')):
            continue
        tile = re.fullmatch(r'm(60|61)_(\d{2})_(\d{2})_(0[12])', location.get('map_id') or '')
        local = location.get('local_xyz') or []
        expected_tiles = {'60': 'M00', '61': 'M10'}
        if (not tile or len(local) != 3 or location.get('site_xy')
                or projection.get('formula') != 'map_coordinate_calibration.v1'
                or projection['tile_set'] != expected_tiles[tile[1]]):
            # Keep the raw source position and acquisition identity without
            # publishing an out-of-bounds interactive destination.
            location.pop('site_projection', None)
            location.pop('site_xy', None)
            continue
        scale = 2 ** int(tile[4])
        center = (scale - 1) / 2
        x = (int(tile[2]) * scale + center) * 256 - 7040 + local[0]
        y = 16512 - (int(tile[3]) * scale + center) * 256 - local[2]
        if not (0 <= x < 10496 and 0 <= y < 10496):
            location.pop('site_projection', None)
            continue
        location['site_projection'] = {
            **projection, 'x_l0': x - SITE_OFFSET['x'], 'y_l0': y - SITE_OFFSET['y'],
        }
        if (record['stable_id'], location.get('lot_id'), location.get('map_id')) == (
                'err:weapon:4000000', 1047400920, 'm60_11_10_02'):
            location['location_name'] = 'Caelid · Caelem Ruins'
            location['how_to_get'] = (
                'Open the chest in the wagon northwest of the Caelem Ruins Site of Grace in Caelid.'
            )


def _apply_enemy_placements(record, changes):
    locations = record.get('exact_locations') or []
    revised = []
    for loc in locations:
        if loc.get('location_type') == 'enemy_drop':
            identity = loc.get('map_id'), loc.get('part_name'), loc.get('npc_param_id')
            if identity == _DISABLED:
                continue
            if identity in changes:
                xyz, x, y = changes[identity]
                loc = {**loc, 'local_xyz': list(xyz), 'site_projection': {
                    **loc['site_projection'], 'x_l0': x - SITE_OFFSET['x'], 'y_l0': y - SITE_OFFSET['y'],
                }}
                if 'site_xy' in loc:
                    loc['site_xy'] = [x, y]
        revised.append(loc)
    if revised != locations:
        record['exact_locations'] = revised
        if len(revised) != len(locations):
            record['location_coverage'] = {
                **record.get('location_coverage', {}),
                'exact_location_count': len(revised),
                'has_exact_location': bool(revised),
            }


@lru_cache(maxsize=1)
def _treasure_evidence():
    raw = _TREASURE_EVIDENCE.read_bytes()
    if sha256(raw).hexdigest() != _TREASURE_EVIDENCE_SHA256:
        raise RuntimeError('ERR treasure evidence checksum mismatch')
    result = json.loads(raw)
    if result['version'] != err_combat_release.VERSION:
        raise RuntimeError('ERR treasure evidence release mismatch')
    return (frozenset(result['audited_lots']), result['equipment'],
            {int(lot): claim for lot, claim in result['enemy_drops'].items()})


def _apply_current_loot(record, category, audited, equipment, enemy_drops):
    old_locations = record['exact_locations']
    markers = {id(row): f"err:{category}:{record['id']}:exact:"
               f"{row.get('lot_id') or row.get('shop_row_id') or row.get('event_id') or row.get('source_marker_id') or 0}:{i}"
               for i, row in enumerate(player_map_locations(record))}
    claims = {int(lot): item for lot, item in equipment.get(record['stable_id'], {}).items()}
    rejected = {'map_lot': set(), 'enemy_lot': set()}
    locations = []
    existing = set()
    for row in old_locations:
        lot = row.get('lot_id')
        if row.get('location_type') == 'treasure' and lot in audited and lot not in claims:
            rejected['map_lot'].add(lot)
            continue
        enemy = enemy_drops.get(lot) if row.get('location_type') == 'enemy_drop' else None
        if enemy is not None and record['stable_id'] not in enemy['drops']:
            rejected['enemy_lot'].add(lot)
            continue
        item = dict(row)
        if enemy and enemy['total']:
            item['base_drop_chance_percent'] = round(enemy['drops'][record['stable_id']] / enemy['total'] * 100, 4)
        if marker := markers.get(id(row)):
            item['marker_id'] = marker
        if row.get('location_type') == 'treasure' and lot in claims:
            claim = claims[lot]
            item.update({key: value for key, value in claim.items() if key != 'placements'})
            for match in claim['placements']:
                if row.get('map_id') == match['map_id'] and row.get('local_xyz') == match['local_xyz']:
                    item['in_chest'] = match['in_chest']
                    if (record['stable_id'], lot, match['map_id']) == (
                        'err:armor:701000', 18000290, 'm18_00_00_00',
                    ):
                        item.update(
                            site_xy=match['site_xy'], layer=match['layer'],
                            marker_id='err:armor:701000:treasure:18000290',
                            location_name='Stranded Graveyard',
                            how_to_get='Loot the corpse in front of the lift in the Stranded Graveyard.',
                        )
                    break
            existing.add((lot, row.get('map_id'), tuple(row.get('local_xyz') or ())))
        if record['stable_id'] == 'err:weapon:33200000' and lot == 113601:
            item.update(
                location_name='Church of Irith, Liurnia',
                how_to_get='Thops drops the staff if he dies at the Church of Irith.',
            )
        locations.append(item)
    for lot, claim in claims.items():
        for placement in claim['placements']:
            identity = (lot, placement['map_id'], tuple(placement['local_xyz']))
            if identity in existing:
                continue
            # The original marker identities remain addressable after removals.
            suffix = sha256(repr(identity).encode()).hexdigest()[:12]
            locations.append({
                **placement, **{key: value for key, value in claim.items() if key != 'placements'},
                'marker_id': f"err:{category}:{record['id']}:treasure:{lot}:{suffix}",
            })
            existing.add(identity)
    if record['stable_id'] == 'err:weapon:33200000':
        locations.append({
            'location_type': 'talk_reward', 'map_id': 'm14_00_00_00', 'lot_id': 103601,
            'location_name': 'Schoolhouse Classroom, Academy of Raya Lucaria',
            'enemy_display_name': 'Thops',
            'how_to_get': 'Give Thops the spare Academy Glintstone Key at the Church of Irith. '
                          'Then visit his desk by the water wheel outside the Schoolhouse Classroom '
                          'Site of Grace and collect the staff.',
        })
    record['exact_locations'] = locations
    record['location_coverage'] = {
        **record.get('location_coverage', {}), 'exact_location_count': len(locations),
        'has_exact_location': bool(locations),
    }
    for field in ('acquisitions', 'non_map_acquisitions'):
        if field in record:
            record[field] = [row for row in record[field]
                             if row.get('lot_id') not in rejected.get(row.get('source_type'), ())]


# The current Vyke evergaol event awards lot 30515. Its armor rows
# 30517–30520 share the root acquisition flag 530515.
_FINGERPRINT_SET = {
    950000: (30517, "Fingerprint Helm"),
    950100: (30518, "Fingerprint Armor"),
    950200: (30519, "Fingerprint Gauntlets"),
    950300: (30520, "Fingerprint Greaves"),
}
_ROUNDTABLE_VARIANTS = {
    955000: 950000, 955100: 950100, 955200: 950200,
    955300: 950300, 956100: 950100,
}
_VYKE_GUIDE = (
    "/soulslike/database/bosses/Roundtable%20Knight%20Vyke%20"
    "%28Lord%20Contender%27s%20Evergaol%29/?game=err"
)
_VYKE_REWARD = (
    "Defeat Roundtable Knight Vyke at Lord Contender’s Evergaol in the "
    "Mountaintops of the Giants. The nearest Site of Grace is Whiteridge Road."
)


def _apply_vyke_acquisition(record):
    ident = record["id"]
    if ident in _FINGERPRINT_SET:
        lot, _ = _FINGERPRINT_SET[ident]
        route = {
            "source_type": "boss_reward", "source_label": "Boss reward",
            "label": "Lord Contender’s Evergaol", "description": _VYKE_REWARD,
            "lot_id": lot, "source_ids": [lot],
            "placements": [{"label": "Open Vyke’s boss guide", "url": _VYKE_GUIDE}],
        }
    elif ident in _ROUNDTABLE_VARIANTS:
        alt = _ROUNDTABLE_VARIANTS[ident]
        _, name = _FINGERPRINT_SET[alt]
        slug = name.lower().replace(" ", "-")
        route = {
            "source_type": "availability", "source_label": "Availability",
            "label": "Vyke’s Fingerprint set",
            "description": "There is no verified pickup for this variant in Reforged 2.3.9.1. "
                           + _VYKE_REWARD + " He awards the Fingerprint set.",
            "placements": [{"label": name, "url":
                           f"/soulslike/database/elden-ring-reforged/armor/armor-{alt}-{slug}/"}],
        }
    else:
        return
    record["acquisitions"] = [route, *record.get("acquisitions", ())]


def _apply_reviewed_event_routes(record, category):
    key = category, record["id"]
    reviewed = REVIEWED_EQUIPMENT.get(key)
    final = REMAINING_EVENT_ROUTES.get(key)
    if not reviewed and not final:
        return
    old_lots, updates = reviewed or ((), ())
    final_lots, final_types, final_routes = final or ((), (), ())
    selectors = {
        **{typ: set(final_lots) for typ in final_types},
        "event_reward": set(old_lots) | set(final_lots),
    }
    updates = final_routes or updates
    old_lots = set(old_lots) | set(final_lots)
    retained, replaced = [], []
    for location in record["exact_locations"]:
        if location.get("lot_id") in selectors.get(location.get("location_type"), ()):
            replaced.append(location)
        else:
            retained.append(location)

    for raw in updates:
        update = dict(raw)
        if anchor := update.pop("preserve_anchor", None):
            match = next((row for row in replaced if row.get("map_id") == update["map_id"]
                          and row.get("lot_id") == update["lot_id"] and row.get("part_name") == anchor), None)
            if match:
                update = {**match, **update}
        if projected_coordinate(update) and not update.get("marker_id"):
            update["marker_id"] = (
                f"err:{category}:{record['id']}:event:{update['lot_id']}:{update['map_id']}"
            )
        retained.append(update)

    record["exact_locations"] = retained
    record["location_coverage"] = {
        **record.get("location_coverage", {}),
        "exact_location_count": len(retained),
        "has_exact_location": bool(retained),
    }
    for field in ("acquisitions", "non_map_acquisitions", "encounter_reward_placements"):
        if field in record:
            record[field] = [row for row in record[field]
                             if row.get("lot_id") not in old_lots and row.get("source_id") not in old_lots]


def _apply_exact_interior_acquisition(record):
    """Move the acquisition marker to the verified actor, including its interior map."""
    for location in record["exact_locations"]:
        map_id = location.get("map_id")
        entity = location.get("entity_id")
        key = (record["id"], map_id, location.get("lot_id"), entity,
               location.get("event_id"), location.get("part_name"))
        verified = INTERIOR_ACQUISITION.get(key)
        if not verified:
            continue
        xyz, coordinate = verified
        if record["id"] == 3070000:
            entity = 32110300
            location["entity_id"] = entity
            label = "Alabaster Lord"
        else:
            label = ("Forge altar" if location["location_type"] == "event_reward"
                     else "Imp (Lion Head)")
        location.update(
            local_xyz=list(xyz), site_xy=[coordinate["x"], coordinate["y"]],
            layer=coordinate["layer"], interior_acquisition_label=label,
            marker_id=f"err:weapon:{record['id']}:interior:{map_id}:{entity}",
        )
        location.pop("dungeon_anchor_id", None)
        # Use the confirmed base-game imp as the one public item pin. Keep
        # the positions of the other eligible enemies as acquisition data.
        if record["id"] == 3520000:
            location["hide_acquisition_pin"] = (map_id, entity) != ("m30_08_00_00", 30080313)


@lru_cache(maxsize=1)
def _equipment():
    raw = (_ROOT/'equipment.json').read_bytes()
    if sha256(raw).hexdigest() != _SHA256:
        raise RuntimeError('ERR equipment projection checksum mismatch')
    value = json.loads(raw)
    if value['version'] != err_combat_release.VERSION:
        raise RuntimeError('ERR equipment projection release mismatch')
    return value


def apply_equipment_projection(payload, category):
    equipment = _equipment()
    source = equipment['categories'][category]
    records = payload['records']
    if (source['source_sha256'] != err_combat_release.receipt()['artifacts'][category + '.json.gz']
            or source['acquisition_source_version'] != payload['version']
            or set(source['records']) != {row['stable_id'] for row in records}):
        raise RuntimeError('ERR equipment acquisition or regulation source mismatch')
    payload['regulation_version'] = equipment['version']
    payload['regulation_source_sha256'] = source['source_sha256']
    placement_changes = _enemy_placement_changes()
    audited, treasure_by_item, enemy_drops = _treasure_evidence()
    for record in records:
        _apply_enemy_placements(record, placement_changes)
        _apply_world_grid(record)
        _apply_current_loot(record, category, audited, treasure_by_item, enemy_drops)
        _apply_reviewed_event_routes(record, category)
        if category == "weapon" and record["id"] in {3070000, 3520000, 4500000, 12510000}:
            _apply_exact_interior_acquisition(record)
        fields = source['records'][record['stable_id']]
        record['weight'] = fields['weight']
        record['regulation'] = {'version': equipment['version'], 'fields': dict(fields)}
        if category == 'armor':
            _apply_vyke_acquisition(record)
            record['calculated'] = {**record['calculated'], **armor_calculation(fields)}
            record['poise'] = round(float(fields['toughnessCorrectRate']) * 1000, 3)
    return payload

def armor_calculation(fields):
    damage = {
        'physical': 'neutralDamageCutRate', 'slash': 'slashDamageCutRate',
        'strike': 'blowDamageCutRate', 'pierce': 'thrustDamageCutRate',
        'magic': 'magicDamageCutRate', 'fire': 'fireDamageCutRate',
        'lightning': 'thunderDamageCutRate', 'holy': 'darkDamageCutRate',
    }
    resistance = {
        'immunity': 'resistPoison', 'robustness': 'resistBlood', 'focus': 'resistSleep',
        'vitality': 'resistCurse', 'frost': 'resistFreeze', 'disease': 'resistDisease',
        'madness': 'resistMadness',
    }
    return {
        'damage_negation_percent': {key: round((1-float(fields[name]))*100, 3) for key, name in damage.items()},
        'resistances': {key: int(fields[name]) for key, name in resistance.items()},
    }
