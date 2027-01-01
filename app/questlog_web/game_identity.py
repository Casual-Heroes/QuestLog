"""One lookup from any game title to its QuestLog accent, cover and hub."""

import re

_ALIASES = {
    'eldenring': 'elden_ring', 'er': 'elden_ring', 'vanilla': 'elden_ring',
    'eldenringreforged': 'elden_ring_reforged', 'err': 'elden_ring_reforged',
    'eldenringvins': 'elden_ring_vins', 'vins': 'elden_ring_vins',
    'erv': 'elden_ring_vins',
    'eldenringconvergence': 'elden_ring_convergence',
    'eldenringtheconvergence': 'elden_ring_convergence',
    'theconvergence': 'elden_ring_convergence',
    'convergence': 'elden_ring_convergence',
    'remnantii': 'remnant_2', 'remnant2': 'remnant_2', 'r2': 'remnant_2',
    'norestforthewicked': 'nrftw', 'nrftw': 'nrftw',
    'mortalshellii': 'mortal_shell_2', 'mortalshell2': 'mortal_shell_2',
    'ms2': 'mortal_shell_2',
    'crimsondesert': 'crimson_desert',
    'dragonsdogma2': 'dragons_dogma_2', 'dragonsdogmaii': 'dragons_dogma_2',
    'enshrouded': 'enshrouded',
    'finalfantasyxiv': 'ffxiv', 'finalfantasyxivonline': 'ffxiv',
    'finalfantasy14': 'ffxiv', 'ffxiv': 'ffxiv',
    'wowforever': 'wow_forever', 'worldofwarcraftforever': 'wow_forever',
    'worldofwarcraft': 'wow_forever', 'wow': 'wow_forever',
    'helldivers2': 'helldivers_2', 'helldiversii': 'helldivers_2',
    'soulframe': 'soulframe',
}


def game_hub_key(value):
    """Return the registry key for a game title or stored key, or ''."""
    normalized = re.sub(r'[^a-z0-9]', '', str(value or '').lower())
    return _ALIASES.get(normalized, '')


def game_cover(value):
    """Return the approved local cover for a game with a QuestLog hub."""
    # Retail World of Warcraft shares the hub, but is not WoW Forever.
    if re.sub(r'[^a-z0-9]', '', str(value or '').lower()) == 'worldofwarcraft':
        return ''
    from .landing_context import build_landing_game_capabilities

    capability = build_landing_game_capabilities().get(game_hub_key(value))
    return (capability or {}).get('cover_url', '')
