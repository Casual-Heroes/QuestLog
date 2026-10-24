"""Small code-backed additions to the database boss registry.

The database remains the canonical catalog.  Entries live here only when the
desktop tracker has learned about a boss before the deployed registry data has
been updated.  Every caller de-duplicates these entries by boss key, so a later
database catalog update can safely take over without creating duplicates.
"""


_SUPPLEMENTAL_BOSSES = {
    ('elden_ring', 'err'): (
        {
            'key': 'Alabaster Lord (East of the Church of the Plague)',
            'name': 'Alabaster Lord',
            'location': 'East of the Church of the Plague',
            'region': 'Caelid',
            'tier': 'great_enemy',
        },
        {
            'key': 'Leonine Misbegotten (War-Dead Catacombs)',
            'name': 'Leonine Misbegotten',
            'location': 'War-Dead Catacombs',
            'region': 'Caelid',
            'tier': 'great_enemy',
        },
        {
            'key': 'Gaping Jaw (Yelough Anix Tunnel)',
            'name': 'Gaping Jaw',
            'location': 'Yelough Anix Tunnel',
            'region': 'Consecrated Snowfield',
            'tier': 'legend',
        },
        {
            'key': 'Asimi, the Sovereign Eternal (Eternal City of the Black Cradle)',
            'name': 'Asimi, the Sovereign Eternal',
            'title': 'Asimi, Nascent Lord → The Sovereign Eternal',
            'location': 'Eternal City of the Black Cradle',
            'region': 'The Black Cradle',
            'tier': 'legend',
            'search_aliases': (
                'Asimi, the Sovereign Eternal',
                'Asimi, Sovereign Eternal',
                'The Sovereign Eternal',
                'Nascent Lord',
                'Asimi remembrance boss',
                'Eternal City of the Black Cradle',
            ),
            'remembrance': 'Remembrance of the Sovereign Eternal',
        },
    ),
}


_BOSS_KEY_ALIASES = {
    # The first Asimi handoff accidentally identified the quest/hug NPC as the
    # remembrance encounter. Preserve old shared links while routing all new
    # records to the event-verified two-phase boss identity.
    'asimi, nascent lord (the black cradle)':
        'Asimi, the Sovereign Eternal (Eternal City of the Black Cradle)',
    # Canonical encounter identities from the ER/ERR catalog handoff.  Keep
    # accepting the earlier area-based keys because desktop clients and shared
    # journey links can outlive a catalog release.
    'cemetery shade (weeping peninsula)':
        'Cemetery Shade (Tombsward Catacombs)',
    'cemetery shade (liurnia of the lakes)':
        'Cemetery Shade (Black Knife Catacombs)',
    'cemetery shade (caelid)':
        'Cemetery Shade (Caelid Catacombs)',
    'alecto, black knife ringleader (black knife catacombs)':
        "Alecto, Black Knife Ringleader (Ringleader's Evergaol)",
    'roundtable knight vyke (mountaintops of the giants)':
        "Roundtable Knight Vyke (Lord Contender's Evergaol)",
    'black knight edreed (scadu altus)':
        'Black Knight Edredd (Scadu Altus)',
    'demi-human swordsmaster onze (gravesite plain)':
        'Demi-Human Swordmaster Onze (Gravesite Plain)',
}

# The location/tier catalog can correct an encounter identity without forcing
# a multi-megabyte combat export rewrite.  These aliases retain the verified
# combat row until the next source export naturally adopts the canonical key.
_BOSS_PROFILE_KEY_ALIASES = {
    'Cemetery Shade (Black Knife Catacombs)':
        'Cemetery Shade (Liurnia of the Lakes)',
    "Alecto, Black Knife Ringleader (Ringleader's Evergaol)":
        'Alecto, Black Knife Ringleader (Black Knife Catacombs)',
    "Roundtable Knight Vyke (Lord Contender's Evergaol)":
        'Roundtable Knight Vyke (Mountaintops of the Giants)',
}


def canonical_boss_key(value):
    key = str(value or '').strip()
    return _BOSS_KEY_ALIASES.get(key.casefold(), key)


def boss_profile_key_candidates(value):
    """Return canonical then compatible combat-export keys for an encounter."""
    canonical = canonical_boss_key(value)
    legacy = _BOSS_PROFILE_KEY_ALIASES.get(canonical)
    return (canonical, legacy) if legacy else (canonical,)


# Descriptive corrections are keyed by the registry's immutable boss key.  The
# key must not be rewritten because existing runs and death events use it as
# their encounter identity.  Only the player-facing name/location/tier are
# corrected here.
_BOSS_DISPLAY_CORRECTIONS = {
    'Aging Untethered Ancient Dragon (Shadow of the Erdtree)': {
        'name': 'Ancient Dragon Senessax',
        'location': 'Jagged Peak',
        'region': 'Shadow of the Erdtree',
        'tier': 'legend',
    },
}

# Legacy registry identities that stop being actionable once their canonical
# progression successor is cleared. Keep the old key for historical death
# attribution, but do not surface it as a second active wall.
_BOSS_SUPERSEDED_BY = {
    'margit, the fell omen (leyndell, royal capital)':
        'morgott, the omen king (leyndell, royal capital)',
}

_BOSS_TIER_LABELS = {
    # ``enemy`` is the tracker's lowest boss-score tier.  It is not the
    # encounter's identity and should never be presented as though this were
    # an ordinary enemy row in the boss database.
    'enemy': 'Boss encounter',
    'great_enemy': 'Great Enemy',
    'legend': 'Legend',
    'demigod': 'Demigod',
    'god': 'God',
}


def humanize_boss_tier(value):
    """Return a player-facing encounter tier without leaking internal tokens."""
    token = str(value or '').strip().casefold().replace('-', '_').replace(' ', '_')
    while token.startswith('name_'):
        token = token[5:]
    if not token:
        return 'Boss'
    return _BOSS_TIER_LABELS.get(
        token,
        ' '.join(part.capitalize() for part in token.split('_') if part),
    ) or 'Boss'


def player_facing_boss(boss):
    """Return corrected descriptive fields while retaining the stable key."""
    result = dict(boss)
    result.update(_BOSS_DISPLAY_CORRECTIONS.get(str(result.get('key') or ''), {}))
    # The legacy registry placed Margit's optional Capital Outskirts rematch in
    # Leyndell itself. Morgott is the Leyndell boss; retain Margit's immutable
    # tracking key but present his actual encounter area so the two are not
    # mistaken for duplicate identities.
    if (
        str(result.get('name') or '').casefold() == 'margit, the fell omen'
        and str(result.get('location') or '').casefold()
        == 'leyndell, royal capital'
    ):
        result.update({
            'location': 'Capital Outskirts',
            'region': 'Altus Plateau',
        })
    result['tier_label'] = humanize_boss_tier(result.get('tier'))
    return result


def boss_was_defeated(is_defeated, defeated_at):
    """Return the encounter's current authoritative clear state.

    ``defeated_at`` preserves the original clear order if listener
    reconciliation later confirms the encounter again. It must not override an
    explicit false ``is_defeated`` value, because that creates ghost clears.
    Only legacy rows with no current-state value fall back to the timestamp.
    """
    if is_defeated is not None:
        return bool(is_defeated)
    return bool(defeated_at)


def boss_is_superseded(boss_key, defeated_boss_keys):
    """Return whether a legacy encounter was retired by a later clear."""
    key = str(boss_key or '').strip().casefold()
    successor = _BOSS_SUPERSEDED_BY.get(key)
    if not successor:
        return False
    defeated = {
        str(value or '').strip().casefold() for value in defeated_boss_keys
    }
    return successor in defeated


def _normalized_game_mode(game, game_mode):
    """Return the registry's canonical game/mode pair for older ERR runs."""
    if game == 'err':
        return 'elden_ring', 'err'
    return game or 'elden_ring', game_mode or 'vanilla'


def supplemental_bosses(game, game_mode):
    """Return defensive copies of supplemental bosses for a game and mode."""
    key = _normalized_game_mode(game, game_mode)
    return [dict(boss) for boss in _SUPPLEMENTAL_BOSSES.get(key, ())]


def find_supplemental_boss(game, game_mode, boss_key):
    """Find a supplemental boss by the same unique key used by EldenTracker."""
    boss_key = canonical_boss_key(boss_key)
    for boss in supplemental_bosses(game, game_mode):
        if boss['key'] == boss_key:
            return boss
    return None
