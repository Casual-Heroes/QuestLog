"""Read-only resolution of saved ER/ERR gear across catalog ID generations."""
from functools import lru_cache

from sqlalchemy import text


@lru_cache(maxsize=4)
def _catalog(game, category):
    from .views_er_err_catalog import catalog_rows
    rows = catalog_rows(game, category)
    return ({int(r['regulation_id']): r for r in rows if r.get('regulation_id') is not None},
            {r['name'].casefold(): r for r in rows})


def saved_equipment(db, game, category, selection):
    """Return current player gear, never mutate a save or cross game catalogs.

    Old armor SQL rows are shared ER identities, not vanilla combat values.
    Resolve their names against the requested game's current release. Ambiguous
    SQL/regulation collisions are not silently assigned to either identity.
    """
    if game not in ('elden_ring', 'err') or category not in ('armor', 'talismans'):
        raise ValueError('Unsupported saved equipment catalog')
    if selection is None or type(selection) is bool:
        return None
    try:
        selection = int(selection)
    except (TypeError, ValueError):
        return None
    by_id, by_name = _catalog(game, category)
    current = by_id.get(selection)
    table = {'armor': 'sl_armor', 'talismans': 'sl_talismans'}[category]
    legacy_game = 'elden_ring' if category == 'armor' else game
    name = db.execute(text(f'SELECT name FROM {table} WHERE game=:game AND id=:id'),
                      {'game': legacy_game, 'id': selection}).scalar_one_or_none()
    legacy = by_name.get(name.casefold()) if name else None
    if current and legacy and current['regulation_id'] != legacy['regulation_id']:
        return None
    record = current or legacy
    if not record:
        return None
    result = {'id': record['regulation_id'], 'name': record['name'],
              'weight': float(record.get('weight') or 0)}
    if category == 'armor':
        result.update(type=record.get('type'), poise=float(record.get('poise') or 0))
    else:
        result['effect'] = record.get('effect') or ''
    return result


def unresolved_equipment_fields(row, payload):
    """Do not expose a partially hydrated save as an empty editable loadout."""
    missing = [slot + '_id' for slot in ('helm', 'chest', 'gauntlet', 'leg')
               if row.get(slot + '_id') is not None and not payload['armor'].get(slot)]
    missing.extend(f'talisman_{i}_id' for i in range(1, 5)
                   if row.get(f'talisman_{i}_id') is not None and not payload['talismans'][i - 1])
    return missing
