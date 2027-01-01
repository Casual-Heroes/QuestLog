"""Public SoulsLike game profiles and capability declarations.

This registry is intentionally free of database table names and dynamic SQL.
It describes product availability only. Game-specific persistence stays behind
the views and services that own it.
"""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class SoulslikeTool:
    label: str
    route_name: str
    query: str = ''
    icon: str = 'fa-compass'


@dataclass(frozen=True)
class SoulslikeGameProfile:
    key: str
    name: str
    short_name: str
    route_name: str
    status: str
    status_tone: str
    summary: str
    accent: str
    capabilities: tuple[str, ...]
    steam_app_id: int | None
    discovery_aliases: tuple[str, ...]
    tools: tuple[SoulslikeTool, ...]
    is_available: bool = True
    cover_url: str = ''


SOULSLIKE_GAMES = (
    SoulslikeGameProfile(
        key='elden_ring',
        name='Elden Ring',
        short_name='Elden Ring',
        route_name='questlog_web_database_elden_ring',
        status='Live',
        status_tone='live',
        summary='Plan builds, track runs, count every death, and follow boss and collection progress.',
        accent='amber',
        capabilities=('Builds', 'Runs', 'Bosses', 'Collections', 'Overlays'),
        steam_app_id=1245620,
        discovery_aliases=('elden ring',),
        tools=(
            SoulslikeTool('Game hub', 'questlog_web_soulslike_elden_ring', icon='fa-ring'),
            SoulslikeTool('Game database', 'questlog_web_database_elden_ring', icon='fa-table-list'),
            SoulslikeTool('Build planner', 'questlog_web_soulslike_builder', '?game=elden_ring', 'fa-hammer'),
            SoulslikeTool('Run tracker', 'questlog_web_soulslike_tracker', '?game=elden_ring', 'fa-stopwatch'),
        ),
    ),
    SoulslikeGameProfile(
        key='err',
        name='Elden Ring Reforged',
        short_name='Reforged',
        route_name='questlog_web_database_err',
        status='Live',
        status_tone='live',
        summary='Track a Reforged journey with builds, affinities, fortunes, bosses, Hollow, and live overlays.',
        accent='violet',
        capabilities=('Builds', 'Runs', 'Bosses', 'Hollow', 'Overlays'),
        steam_app_id=1245620,
        discovery_aliases=('elden ring reforged', 'reforged'),
        tools=(
            SoulslikeTool('Reforged hub', 'questlog_web_soulslike_err', icon='fa-wand-sparkles'),
            SoulslikeTool('Game database', 'questlog_web_database_err', icon='fa-table-list'),
            SoulslikeTool('Reforged builder', 'questlog_web_soulslike_builder', '?game=err', 'fa-hammer'),
            SoulslikeTool('Run tracker', 'questlog_web_soulslike_tracker', '?game=err', 'fa-stopwatch'),
        ),
    ),
    SoulslikeGameProfile(
        key='erv', name='Elden Ring Vins', short_name='Vins',
        cover_url='/static/questlog_web/hub-covers/elden-ring-vins-portrait.c1caf9475ec7.webp',
        route_name='questlog_web_soulslike_erv', status='Private preview',
        status_tone='preview', accent='teal',
        summary='Explore the isolated Vins 1.9.1 equipment, bosses, NPC dialogue and verified placements.',
        capabilities=('Journey + Build', 'Weapons', 'Boss phases', 'Acquisition'),
        steam_app_id=None, discovery_aliases=('elden ring vins', 'vins'),
        tools=(SoulslikeTool('Vins hub', 'questlog_web_soulslike_erv'),
               SoulslikeTool('Game database', 'questlog_web_database_erv', icon='fa-table-list'),
               SoulslikeTool('Build planner', 'questlog_web_erv_builder', icon='fa-shield-halved')),
    ),
    SoulslikeGameProfile(
        key='convergence', name='Elden Ring The Convergence', short_name='The Convergence',
        route_name='questlog_web_soulslike_convergence', status='Reference preview',
        status_tone='preview', accent='violet',
        summary='Browse weapon, spell, armor, talisman, and shop rows from The Convergence regulation.',
        capabilities=('Equipment reference', 'Spells', 'Shops'),
        steam_app_id=None, discovery_aliases=('elden ring convergence', 'elden ring the convergence', 'the convergence'),
        tools=(SoulslikeTool('Convergence hub', 'questlog_web_soulslike_convergence'),
               SoulslikeTool('Game database', 'questlog_web_database_convergence', icon='fa-table-list')),
        cover_url=(
            '/static/questlog_web/hub-covers/'
            'elden-ring-convergence-portrait.8283c80db9fe.webp'
        ),
    ),
    SoulslikeGameProfile(
        key='no_rest_for_the_wicked',
        name='No Rest for the Wicked',
        short_name='No Rest for the Wicked',
        route_name='questlog_web_database_nrftw',
        status='Early Access data',
        status_tone='preview',
        summary='Explore a version-pinned Early Access snapshot while the October 2026 1.0 catalog is prepared.',
        accent='rose',
        capabilities=('Builder', 'Items', 'Weapons', 'Data', 'Co-op'),
        steam_app_id=1371980,
        discovery_aliases=('no rest for the wicked', 'nrftw'),
        tools=(
            SoulslikeTool('Game database', 'questlog_web_database_nrftw', icon='fa-table-list'),
            SoulslikeTool('Build planner', 'questlog_web_soulslike_builder', '?game=nrftw', 'fa-hammer'),
            SoulslikeTool('Item catalog', 'questlog_web_database_nrftw', '?category=items', 'fa-diamond'),
        ),
    ),
    SoulslikeGameProfile(
        key='mortal_shell_2',
        name='Mortal Shell II',
        short_name='Mortal Shell II',
        route_name='questlog_web_database_ms2',
        status='Run tracking live',
        status_tone='preview',
        summary='Track a run now while weapons, shells, bosses, builds, and deeper progression tools are being finished.',
        accent='red',
        capabilities=('Runs', 'Sessions', 'Weapons', 'Shells', 'Bosses'),
        steam_app_id=2584270,
        discovery_aliases=('mortal shell ii', 'mortal shell 2'),
        tools=(
            SoulslikeTool('Game database', 'questlog_web_database_ms2', icon='fa-table-list'),
            SoulslikeTool('Build planner', 'questlog_web_soulslike_builder', '?game=mortal_shell_2', 'fa-hammer'),
        ),
    ),
    SoulslikeGameProfile(
        key='remnant_2',
        name='Remnant 2',
        short_name='Remnant 2',
        route_name='questlog_web_database_remnant_2',
        status='Database and builder live',
        status_tone='live',
        summary='Version-pinned Remnant 2 catalog, loadout planning, and saved builds.',
        accent='crimson',
        capabilities=('Builds', 'Archetypes', 'Gear', 'Traits'),
        steam_app_id=1282100,
        discovery_aliases=('remnant 2', 'remnant ii'),
        tools=(
            SoulslikeTool('Game database', 'questlog_web_database_remnant_2', icon='fa-table-list'),
            SoulslikeTool('Build planner', 'questlog_web_soulslike_builder', '?game=remnant_2', 'fa-shield-halved'),
        ),
        is_available=True,
    ),
    SoulslikeGameProfile(
        key='crimson_desert',
        name='Crimson Desert',
        short_name='Crimson Desert',
        route_name='questlog_web_soulslike_crimson_desert',
        status='Catalog, builds, and journeys live',
        status_tone='live',
        summary='Plan and save verified build 1.0.0.2976 loadouts, then track them as QuestLog journeys.',
        accent='brass',
        capabilities=('Equipment', 'Saved builds', 'Journeys', 'Build 1.0.0.2976'),
        steam_app_id=3321460,
        discovery_aliases=('crimson desert',),
        tools=(
            SoulslikeTool('Game home', 'questlog_web_soulslike_crimson_desert', icon='fa-compass'),
            SoulslikeTool('Game database', 'questlog_web_database_crimson_desert', icon='fa-table-list'),
            SoulslikeTool('Build planner', 'questlog_web_soulslike_builder', '?game=crimson_desert', 'fa-shield-halved'),
            SoulslikeTool('My builds', 'questlog_web_crimson_desert_builds', icon='fa-bookmark'),
            SoulslikeTool('My journeys', 'questlog_web_sl_runs', icon='fa-route'),
        ),
        is_available=True,
    ),
    SoulslikeGameProfile(
        key='dragons_dogma_2',
        name="Dragon's Dogma 2",
        short_name='Dragon\'s Dogma 2',
        route_name='questlog_web_soulslike_dragons_dogma_2',
        status='Journey-connected hub',
        status_tone='live',
        summary='Choose an objective, plan an Arisen or Pawn loadout, track what you need, and return to the same Journey.',
        accent='bronze',
        capabilities=('Journeys', 'Wiki', 'Arisen Builds', 'Pawn Builds', 'Equipment', 'Enemies'),
        steam_app_id=2054970,
        discovery_aliases=("dragon's dogma 2", 'dragons dogma 2', 'dd2'),
        tools=(
            SoulslikeTool('Game hub', 'questlog_web_soulslike_dragons_dogma_2', icon='fa-dragon'),
            SoulslikeTool('Game database', 'questlog_web_database_dragons_dogma_2', icon='fa-table-list'),
            SoulslikeTool('Build planner', 'questlog_web_soulslike_builder', '?game=dragons_dogma_2', 'fa-shield-halved'),
            SoulslikeTool('Journeys', 'questlog_web_sl_runs', '?game=dragons_dogma_2', 'fa-route'),
        ),
        is_available=True,
    ),
)


SOULSLIKE_COMMUNITY_GAMES = (
    {'key': 'elden_ring', 'name': 'Elden Ring', 'short_name': 'ER', 'accent': 'amber', 'available': True},
    {'key': 'err', 'name': 'Elden Ring Reforged', 'short_name': 'ERR', 'accent': 'violet', 'available': True},
    {'key': 'nrftw', 'name': 'No Rest for the Wicked', 'short_name': 'NRFTW', 'accent': 'rose', 'available': True},
    {'key': 'mortal_shell_2', 'name': 'Mortal Shell II', 'short_name': 'MS2', 'accent': 'red', 'available': True},
    {'key': 'remnant_2', 'name': 'Remnant 2', 'short_name': 'REM2', 'accent': 'crimson', 'available': True},
    {'key': 'crimson_desert', 'name': 'Crimson Desert', 'short_name': 'CD', 'accent': 'brass', 'available': True},
    {'key': 'dragons_dogma_2', 'name': "Dragon's Dogma 2", 'short_name': 'DD2', 'accent': 'bronze', 'available': True},
)

JOURNEY_GAME_LABELS = {
    'ffxiv': 'Final Fantasy XIV',
    'enshrouded': 'Enshrouded',
    'elden_ring': 'Elden Ring',
    'err': 'Elden Ring Reforged',
    'nrftw': 'No Rest for the Wicked',
    'no_rest_for_the_wicked': 'No Rest for the Wicked',
    'mortal_shell_2': 'Mortal Shell II',
    'remnant_2': 'Remnant II',
    'crimson_desert': 'Crimson Desert',
    'dragons_dogma_2': "Dragon's Dogma 2",
}


def public_game_label(value):
    """Return a public label for a known internal game key.

    Unknown values are preserved because creator profiles and community posts
    may refer to games outside QuestLog's built-in catalog.
    """
    original = " ".join(str(value or "").strip().split())
    normalized = original.casefold()
    labels = {
        row["key"].casefold(): row["name"]
        for row in SOULSLIKE_COMMUNITY_GAMES
    }
    labels.update({
        "dragons-dogma-2": "Dragon's Dogma 2",
        "dragonsdogma2": "Dragon's Dogma 2",
        "dd2": "Dragon's Dogma 2",
    })
    return labels.get(normalized, original)


def journey_game_label(game, game_mode='vanilla'):
    """Return a player-facing label without exposing an internal game key."""
    normalized_game = str(game or '').strip().casefold()
    normalized_mode = str(game_mode or '').strip().casefold()
    if normalized_game == 'elden_ring' and normalized_mode == 'err':
        return JOURNEY_GAME_LABELS['err']
    return JOURNEY_GAME_LABELS.get(normalized_game, 'Supported game')


def journey_builder_key(game, game_mode='vanilla'):
    """Return the canonical builder query key for a Journey source."""
    normalized_game = str(game or '').strip().casefold()
    if normalized_game == 'elden_ring' and str(game_mode or '').casefold() == 'err':
        return 'err'
    return normalized_game


def get_soulslike_games():
    """Return the immutable public game profile collection."""
    return SOULSLIKE_GAMES


def get_soulslike_community_games():
    """Return the one canonical filter order used by community surfaces."""
    return SOULSLIKE_COMMUNITY_GAMES


def get_soulslike_game(key):
    """Return one profile by stable game key, or None for unknown games."""
    return next((game for game in SOULSLIKE_GAMES if game.key == key), None)


def _discovery_name(value):
    return re.sub(r'[^a-z0-9]+', ' ', str(value or '').casefold()).strip()


def get_discovery_soulslike_games(steam_app_id=None, name=''):
    """Return only the product profile represented by a discovery card.

    Exact product names take priority over executable identity. This keeps a
    mod or total conversion separate when it shares the base game's Steam app.
    A shared Steam app without an exact product name resolves to the canonical
    first registry profile, which is the commercial base game.
    """
    normalized = _discovery_name(name)
    try:
        normalized_steam_app_id = int(steam_app_id) if steam_app_id else None
    except (TypeError, ValueError):
        normalized_steam_app_id = None
    name_matches = []
    steam_matches = []
    for game in SOULSLIKE_GAMES:
        steam_match = bool(
            normalized_steam_app_id and game.steam_app_id
            and normalized_steam_app_id == game.steam_app_id
        )
        name_match = normalized in {
            _discovery_name(alias) for alias in game.discovery_aliases
        }
        if name_match:
            name_matches.append(game)
        if steam_match:
            steam_matches.append(game)
    if name_matches:
        return tuple(name_matches)
    return tuple(steam_matches[:1])
