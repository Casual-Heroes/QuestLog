"""Immutable ER/ERR build snapshots and retention helpers."""

import json

from sqlalchemy import bindparam, text


HISTORY_TABLE = 'sl_er_build_history'
ARCHIVE_RETENTION_SECONDS = 6 * 30 * 24 * 60 * 60
PROTECTED_VERSION_COUNT = 5  # Current + Old + three newest Archived.
SUPPORTED_GAMES = {'elden_ring', 'err'}
WEAPON_SLOTS = ('rh1', 'rh2', 'rh3', 'lh1', 'lh2', 'lh3')
STAT_FIELDS = (
    'vigor', 'mind', 'endurance', 'strength', 'dexterity',
    'intelligence', 'faith', 'arcane',
)


def _json_value(value, default):
    if isinstance(value, type(default)):
        return value
    try:
        parsed = json.loads(value or '')
    except (TypeError, ValueError, json.JSONDecodeError):
        return default
    return parsed if isinstance(parsed, type(default)) else default


def snapshot_from_row(row, game):
    """Return the save-API payload represented by one stored build row."""
    if game not in SUPPORTED_GAMES:
        raise ValueError('Unsupported build history game')
    snapshot = {
        'name': row.get('name') or 'Untitled Build',
        'description': row.get('description') or '',
        'class_id': row.get('class_id'),
        'total_level': row.get('total_level') or 1,
        'level_override_enabled': bool(row.get('level_override_enabled')),
        'playstyle_tag': row.get('playstyle_tag') or 'pve',
        'is_public': bool(row.get('is_public')),
        'spells': _json_value(row.get('spells'), []),
        'spirit_ash_name': row.get('spirit_ash_name'),
        'spirit_ash_upgrade': row.get('spirit_ash_upgrade') or 0,
        'tear_1_name': row.get('tear_1_name'),
        'tear_2_name': row.get('tear_2_name'),
        'scadutree_level': row.get('scadutree_level') or 0,
        'weapon_upgrade_levels': _json_value(
            row.get('weapon_upgrade_levels'), {}
        ),
    }
    for stat in STAT_FIELDS:
        snapshot[stat] = row.get(stat) or 1
    for slot in WEAPON_SLOTS:
        snapshot[f'{slot}_weapon_id'] = row.get(f'{slot}_weapon_id')
        snapshot[f'{slot}_aow_name'] = row.get(f'{slot}_aow_name')
        snapshot[f'{slot}_affinity'] = row.get(f'{slot}_affinity')
        if game == 'err':
            snapshot[f'{slot}_enkindle_affix'] = row.get(
                f'{slot}_enkindle_affix'
            )
            snapshot[f'{slot}_enkindle_rarity'] = row.get(
                f'{slot}_enkindle_rarity'
            )
    for field in ('helm_id', 'chest_id', 'gauntlet_id', 'leg_id'):
        snapshot[field] = row.get(field)
    for index in range(1, 5):
        snapshot[f'talisman_{index}_id'] = row.get(f'talisman_{index}_id')
    if game == 'err':
        snapshot.update({
            'fortune_name': row.get('fortune_name'),
            'minor_fortune_name': row.get('minor_fortune_name'),
            'curio_selections': _json_value(row.get('curio_selections'), {}),
            'rune_inventory': _json_value(row.get('rune_inventory'), []),
        })
    return snapshot


def canonical_snapshot(snapshot):
    return json.dumps(
        snapshot, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
    )


def _item_name(db, table, item_id, game=None):
    if item_id is None:
        return 'Empty'
    if game in SUPPORTED_GAMES and table in ('sl_armor', 'sl_talismans'):
        from .soulslike_saved_equipment import saved_equipment
        category = 'armor' if table == 'sl_armor' else 'talismans'
        record = saved_equipment(db, game, category, item_id)
        return record['name'] if record else f'Item #{item_id}'
    row = db.execute(
        text(f'SELECT name FROM {table} WHERE id=:id LIMIT 1'),
        {'id': item_id},
    ).first()
    return str(row[0]) if row else f'Item #{item_id}'


def _spell_names(db, spell_ids):
    names = []
    for spell_id in spell_ids or []:
        if not isinstance(spell_id, int):
            continue
        table = 'sl_err_spells' if spell_id >= 10000 else 'sl_spells'
        real_id = spell_id - 10000 if spell_id >= 10000 else spell_id
        names.append(_item_name(db, table, real_id))
    return ', '.join(names) if names else 'Empty'


def _friendly_snapshot_values(value):
    """Flatten named ERR selections without exposing storage-shaped JSON."""
    values = []
    if isinstance(value, dict):
        preferred = value.get('name') or value.get('label') or value.get('rune_name')
        if preferred:
            values.append(str(preferred))
        else:
            for nested in value.values():
                values.extend(_friendly_snapshot_values(nested))
    elif isinstance(value, list):
        for nested in value:
            values.extend(_friendly_snapshot_values(nested))
    elif isinstance(value, str) and value.strip():
        values.append(value.strip())
    return list(dict.fromkeys(values))


def _curio_label(value):
    if not isinstance(value, dict):
        return 'Empty' if value is None else str(value)
    index = value.get('effectIndex')
    effect = f'Effect {index + 1}' if type(index) is int else 'Effect not recorded'
    return effect + (' · Active' if value.get('active') else ' · Inactive')


def _rune_labels(value):
    return [
        str(entry['name']) + (f" ×{entry['copies']}" if 'copies' in entry else '')
        for entry in value or [] if isinstance(entry, dict) and entry.get('name')
    ] or _friendly_snapshot_values(value)


def snapshot_detail(db, snapshot, game='elden_ring'):
    """Resolve a complete player-facing setup from one immutable snapshot."""
    summary = snapshot_summary(db, snapshot)
    weapons = []
    for slot in WEAPON_SLOTS:
        weapon_id = snapshot.get(f'{slot}_weapon_id')
        weapons.append({
            'slot': slot.upper(),
            'name': _item_name(db, 'sl_weapons', weapon_id),
            'skill': snapshot.get(f'{slot}_aow_name') or '',
            'affinity': snapshot.get(f'{slot}_affinity') or '',
            'upgrade_level': (
                snapshot.get('weapon_upgrade_levels') or {}
            ).get(slot),
            'enkindle_affix': (
                snapshot.get(f'{slot}_enkindle_affix') or ''
                if game == 'err' else ''
            ),
            'enkindle_rarity': (
                snapshot.get(f'{slot}_enkindle_rarity') or ''
                if game == 'err' else ''
            ),
        })
    armor = []
    for field, label in (
        ('helm_id', 'Helm'), ('chest_id', 'Chest'),
        ('gauntlet_id', 'Gauntlets'), ('leg_id', 'Legs'),
    ):
        armor.append({
            'slot': label,
            'name': _item_name(db, 'sl_armor', snapshot.get(field), game),
        })
    talismans = [{
        'slot': f'Slot {index}',
        'name': _item_name(
            db, 'sl_talismans', snapshot.get(f'talisman_{index}_id'), game,
        ),
    } for index in range(1, 5)]
    spell_names = _spell_names(db, snapshot.get('spells'))
    support = [
        {'label': 'Spirit Ash', 'value': snapshot.get('spirit_ash_name') or 'Empty'},
        {'label': 'Spirit Ash upgrade', 'value': snapshot.get('spirit_ash_upgrade') or 0},
        {'label': 'Crystal Tear 1', 'value': snapshot.get('tear_1_name') or 'Empty'},
        {'label': 'Crystal Tear 2', 'value': snapshot.get('tear_2_name') or 'Empty'},
        {'label': 'Scadutree level', 'value': snapshot.get('scadutree_level') or 0},
    ]
    if game == 'err':
        support.extend([
            {'label': 'Major Fortune', 'value': snapshot.get('fortune_name') or 'Empty'},
            {'label': 'Minor Fortune', 'value': snapshot.get('minor_fortune_name') or 'Empty'},
        ])
    return {
        **summary,
        'playstyle': snapshot.get('playstyle_tag') or 'pve',
        'stats': [{
            'key': stat,
            'label': stat.title(),
            'value': int(snapshot.get(stat) or 0),
        } for stat in STAT_FIELDS],
        'weapons': weapons,
        'armor': armor,
        'talismans': talismans,
        'spells': spell_names,
        'support': support,
        'curios': [f'{name}: {_curio_label(value)}' for name, value in
                   (snapshot.get('curio_selections') or {}).items()],
        'runes': _rune_labels(snapshot.get('rune_inventory')),
    }


def compare_snapshots(db, game, before, after):
    """Build a compact, player-readable list of meaningful changes."""
    changes = []

    def add(category, label, old, new):
        if old == new:
            return
        changes.append({
            'category': category,
            'label': label,
            'before': 'Empty' if old in (None, '') else str(old)[:160],
            'after': 'Empty' if new in (None, '') else str(new)[:160],
        })

    add('Build', 'Name', before.get('name'), after.get('name'))
    add('Build', 'Description', before.get('description'), after.get('description'))
    add('Build', 'Rune level', before.get('total_level'), after.get('total_level'))
    add('Build', 'Playstyle', before.get('playstyle_tag'), after.get('playstyle_tag'))
    add('Build', 'Visibility', 'Public' if before.get('is_public') else 'Private',
        'Public' if after.get('is_public') else 'Private')
    if before.get('class_id') != after.get('class_id'):
        add(
            'Character', 'Class',
            _item_name(db, 'sl_classes', before.get('class_id')),
            _item_name(db, 'sl_classes', after.get('class_id')),
        )
    for stat in STAT_FIELDS:
        add('Stats', stat.title(), before.get(stat), after.get(stat))

    for slot in WEAPON_SLOTS:
        label = slot.upper()
        old_id = before.get(f'{slot}_weapon_id')
        new_id = after.get(f'{slot}_weapon_id')
        if old_id != new_id:
            add(
                'Weapons', label,
                _item_name(db, 'sl_weapons', old_id),
                _item_name(db, 'sl_weapons', new_id),
            )
        add('Weapons', f'{label} skill', before.get(f'{slot}_aow_name'),
            after.get(f'{slot}_aow_name'))
        add('Weapons', f'{label} affinity', before.get(f'{slot}_affinity'),
            after.get(f'{slot}_affinity'))
        add(
            'Weapons', f'{label} upgrade',
            (before.get('weapon_upgrade_levels') or {}).get(slot),
            (after.get('weapon_upgrade_levels') or {}).get(slot),
        )
        if game == 'err':
            add('Enkindling', f'{label} affix',
                before.get(f'{slot}_enkindle_affix'),
                after.get(f'{slot}_enkindle_affix'))
            add('Enkindling', f'{label} rarity',
                before.get(f'{slot}_enkindle_rarity'),
                after.get(f'{slot}_enkindle_rarity'))

    armor_labels = {
        'helm_id': 'Helm', 'chest_id': 'Chest',
        'gauntlet_id': 'Gauntlets', 'leg_id': 'Legs',
    }
    for field, label in armor_labels.items():
        if before.get(field) != after.get(field):
            add('Armor', label,
                _item_name(db, 'sl_armor', before.get(field), game),
                _item_name(db, 'sl_armor', after.get(field), game))
    for index in range(1, 5):
        field = f'talisman_{index}_id'
        if before.get(field) != after.get(field):
            add('Talismans', f'Talisman {index}',
                _item_name(db, 'sl_talismans', before.get(field), game),
                _item_name(db, 'sl_talismans', after.get(field), game))

    if before.get('spells') != after.get('spells'):
        add('Spells', 'Equipped spells',
            _spell_names(db, before.get('spells')),
            _spell_names(db, after.get('spells')))
    for field, label in (
        ('spirit_ash_name', 'Spirit Ash'),
        ('spirit_ash_upgrade', 'Spirit Ash upgrade'),
        ('tear_1_name', 'Crystal Tear 1'),
        ('tear_2_name', 'Crystal Tear 2'),
        ('scadutree_level', 'Scadutree level'),
    ):
        add('Support', label, before.get(field), after.get(field))
    if game == 'err':
        add('Fortunes', 'Major Fortune', before.get('fortune_name'),
            after.get('fortune_name'))
        add('Fortunes', 'Minor Fortune', before.get('minor_fortune_name'),
            after.get('minor_fortune_name'))
        old_curios = before.get('curio_selections') or {}
        new_curios = after.get('curio_selections') or {}
        for name in sorted(set(old_curios) | set(new_curios)):
            add('Curios', name, _curio_label(old_curios.get(name)), _curio_label(new_curios.get(name)))
        if before.get('rune_inventory') != after.get('rune_inventory'):
            def rune_label(value):
                return ', '.join(_rune_labels(value)) or 'Empty'
            add('Runes', 'Rune inventory', rune_label(before.get('rune_inventory')),
                rune_label(after.get('rune_inventory')))
    return changes


def refresh_history_changes(db, game, rows, entries):
    """Render old ledgers with current identity resolution; never rewrite them.

    Recompute only consecutive versions. Retention/deletion gaps must not be
    presented as though the remaining neighbor was the original predecessor.
    """
    for index, entry in enumerate(entries):
        needs_refresh = any(
            isinstance(change, dict) and (
                (change.get('category') in ('Armor', 'Talismans') and any(
                    str(change.get(side) or '').startswith('Item #') for side in ('before', 'after')))
                or (change.get('category') in ('Curios', 'Runes') and
                    str(change.get('before') or '').startswith('Previous '))
            ) for change in entry.get('changes', [])
        )
        if not needs_refresh:
            continue
        if index + 1 >= len(rows):
            continue
        older = rows[index + 1]
        if int(rows[index]['version_number']) != int(older['version_number']) + 1:
            continue
        current = _json_value(rows[index].get('payload_json'), {})
        previous = _json_value(older.get('payload_json'), {})
        if current and previous:
            entry['changes'] = compare_snapshots(db, game, previous, current)


def snapshot_summary(db, snapshot):
    """Return the compact identity shown on a build-history card."""
    return {
        'name': str(snapshot.get('name') or 'Untitled Build')[:200],
        'description': str(snapshot.get('description') or '')[:240],
        'level': int(snapshot.get('total_level') or 1),
        'class_name': _item_name(db, 'sl_classes', snapshot.get('class_id')),
        'rh1_name': _item_name(
            db, 'sl_weapons', snapshot.get('rh1_weapon_id'),
        ),
        'lh1_name': _item_name(
            db, 'sl_weapons', snapshot.get('lh1_weapon_id'),
        ),
    }


def snapshot_summaries(db, snapshots):
    """Build history-card summaries with batched catalog lookups."""
    class_ids = {
        snapshot.get('class_id') for snapshot in snapshots
        if snapshot.get('class_id')
    }
    weapon_ids = {
        snapshot.get(field) for snapshot in snapshots
        for field in ('rh1_weapon_id', 'lh1_weapon_id')
        if snapshot.get(field)
    }

    def names(table, ids):
        if not ids:
            return {}
        statement = text(
            f'SELECT id, name FROM {table} WHERE id IN :ids'
        ).bindparams(bindparam('ids', expanding=True))
        return {
            int(row[0]): str(row[1])
            for row in db.execute(statement, {'ids': sorted(ids)}).fetchall()
        }

    class_names = names('sl_classes', class_ids)
    weapon_names = names('sl_weapons', weapon_ids)
    summaries = []
    for snapshot in snapshots:
        class_id = snapshot.get('class_id')
        rh1_id = snapshot.get('rh1_weapon_id')
        lh1_id = snapshot.get('lh1_weapon_id')
        summaries.append({
            'name': str(snapshot.get('name') or 'Untitled Build')[:200],
            'description': str(snapshot.get('description') or '')[:240],
            'level': int(snapshot.get('total_level') or 1),
            'class_name': class_names.get(class_id, 'Empty'),
            'rh1_name': weapon_names.get(rh1_id, 'Empty'),
            'lh1_name': weapon_names.get(lh1_id, 'Empty'),
        })
    return summaries


def history_ids_to_prune(rows, now):
    """Return expired IDs while protecting Current, Old, and 3 Archived."""
    cutoff = now - ARCHIVE_RETENTION_SECONDS
    return [
        row['id'] for index, row in enumerate(rows)
        if index >= PROTECTED_VERSION_COUNT and row['created_at'] < cutoff
    ]


def prune_history(db, game, build_id, now):
    rows = db.execute(text(f"""
        SELECT id, created_at FROM {HISTORY_TABLE}
        WHERE game_key=:game AND build_id=:build_id
        ORDER BY version_number DESC
    """), {'game': game, 'build_id': build_id}).mappings().all()
    stale_ids = history_ids_to_prune(rows, now)
    for history_id in stale_ids:
        db.execute(
            text(f'DELETE FROM {HISTORY_TABLE} WHERE id=:id'),
            {'id': history_id},
        )
    return len(stale_ids)


def record_snapshot(db, game, build_id, snapshot, created_at, reason='save'):
    """Insert one immutable snapshot unless it matches the current version."""
    payload_json = canonical_snapshot(snapshot)
    latest = db.execute(text(f"""
        SELECT version_number, payload_json FROM {HISTORY_TABLE}
        WHERE game_key=:game AND build_id=:build_id
        ORDER BY version_number DESC LIMIT 1
    """), {'game': game, 'build_id': build_id}).mappings().first()
    if latest and latest['payload_json'] == payload_json:
        return int(latest['version_number']), False
    before = _json_value(latest['payload_json'], {}) if latest else {}
    changes = compare_snapshots(db, game, before, snapshot) if latest else []
    version = int(latest['version_number'] or 0) + 1 if latest else 1
    db.execute(text(f"""
        INSERT INTO {HISTORY_TABLE}
            (game_key, build_id, version_number, payload_json,
             changes_json, change_reason, created_at)
        VALUES
            (:game, :build_id, :version, :payload, :changes, :reason, :created_at)
    """), {
        'game': game,
        'build_id': build_id,
        'version': version,
        'payload': payload_json,
        'changes': json.dumps(changes, ensure_ascii=False, separators=(',', ':')),
        'reason': str(reason or 'save')[:32],
        'created_at': created_at,
    })
    prune_history(db, game, build_id, created_at)
    return version, True


def present_history(rows, now):
    """Apply Current/Old/Archived lifecycle labels to newest-first rows."""
    entries = []
    for index, source in enumerate(rows):
        row = dict(source)
        if index == 0:
            status = 'current'
        elif index == 1:
            status = 'old'
        else:
            status = 'archived'
        entries.append({
            'version': int(row['version_number']),
            'status': status,
            'status_label': status.title(),
            'reason': row.get('change_reason') or 'save',
            'created_at': int(row['created_at']),
            'changes': _json_value(row.get('changes_json'), []),
            'retention_protected': index < PROTECTED_VERSION_COUNT,
            'expires_at': (
                None if index < PROTECTED_VERSION_COUNT
                else int(row['created_at']) + ARCHIVE_RETENTION_SECONDS
            ),
        })
    return entries
