"""Shared category grouping for QuestLog game databases and wikis."""


CATEGORY_GROUP_DEFINITIONS = (
    ('start', 'Start Here', 'fa-compass', {
        'realm', 'overview', 'map', 'search', 'builder',
    }),
    ('build', 'Build & Gear', 'fa-shield-halved', {
        'weapon', 'weapons', 'armor', 'accessories', 'ring', 'rings',
        'amulets', 'quivers',
        'talismans', 'affinities', 'spells', 'ashes', 'classes', 'spirits',
        'tears', 'shells', 'tarstones', 'vocation', 'skill', 'archetypes',
        'skills', 'perks', 'traits', 'mods_mutators', 'relics',
        'relic_fragments', 'engrams', 'companions', 'mounts', 'pawn_inclination',
        'pawn_specialization',
    }),
    ('world', 'World & Progress', 'fa-map-location-dot', {
        'location', 'locations', 'world', 'goods', 'item', 'items',
        'materials', 'consumables', 'quest_item', 'quest_items', 'npc', 'npcs',
        'quest', 'quests', 'enemy', 'enemies', 'boss', 'bosses', 'merchant',
        'tutorial', 'aberrations', 'boss_rush',
    }),
    ('systems', 'Game Systems', 'fa-gears', {
        'difficulty', 'difficulties', 'enkindling', 'fortunes', 'curios',
        'runeforging', 'runes', 'gems', 'affixes', 'prisms', 'recipes',
    }),
    ('updates', 'Updates', 'fa-clock-rotate-left', {'patches'}),
)


def database_category_groups(categories, active_category):
    """Return every supplied category exactly once in a stable group order."""
    categories = tuple(categories)
    remaining = {row['key']: row for row in categories}
    groups = []
    for key, label, icon, category_keys in CATEGORY_GROUP_DEFINITIONS:
        rows = tuple(row for row in categories if row['key'] in category_keys)
        if not rows:
            continue
        for row in rows:
            remaining.pop(row['key'], None)
        active_row = next(
            (row for row in rows if row['key'] == active_category), None
        )
        groups.append({
            'key': key,
            'label': label,
            'icon': icon,
            'categories': rows,
            'active': active_row is not None,
            'active_label': active_row['label'] if active_row else '',
        })
    if remaining:
        rows = tuple(row for row in categories if row['key'] in remaining)
        active_row = next(
            (row for row in rows if row['key'] == active_category), None
        )
        insert_at = -1 if groups and groups[-1]['key'] == 'updates' else len(groups)
        groups.insert(insert_at, {
            'key': 'catalog',
            'label': 'More',
            'icon': 'fa-ellipsis',
            'categories': rows,
            'active': active_row is not None,
            'active_label': active_row['label'] if active_row else '',
        })
    return tuple(groups)
