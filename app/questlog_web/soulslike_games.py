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
        status='Catalog + build planner live',
        status_tone='preview',
        summary='Find equipment, plan a loadout, and trace verified store and refinement sources from build 1.0.0.2760.',
        accent='brass',
        capabilities=('Equipment', 'Items', 'Game icons', 'Build 1.0.0.2760'),
        steam_app_id=None,
        discovery_aliases=('crimson desert',),
        tools=(
            SoulslikeTool('Game home', 'questlog_web_soulslike_crimson_desert', icon='fa-compass'),
            SoulslikeTool('Game database', 'questlog_web_database_crimson_desert', icon='fa-table-list'),
            SoulslikeTool('Build planner', 'questlog_web_soulslike_builder', '?game=crimson_desert', 'fa-shield-halved'),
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
)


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
    """Return every SoulsLike profile associated with one discovery card.

    Elden Ring intentionally returns both the vanilla and Reforged profiles.
    Registry membership is therefore the only place Discover needs updating
    when another supported SoulsLike game is added.
    """
    normalized = _discovery_name(name)
    try:
        normalized_steam_app_id = int(steam_app_id) if steam_app_id else None
    except (TypeError, ValueError):
        normalized_steam_app_id = None
    matches = []
    for game in SOULSLIKE_GAMES:
        steam_match = bool(
            normalized_steam_app_id and game.steam_app_id
            and normalized_steam_app_id == game.steam_app_id
        )
        name_match = normalized in {
            _discovery_name(alias) for alias in game.discovery_aliases
        }
        if steam_match or name_match:
            matches.append(game)
    return tuple(matches)
