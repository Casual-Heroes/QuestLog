"""Group a game hub's tools into Play, Look up and With others."""

from urllib.parse import quote, urlencode

from .game_identity import game_hub_key

_ICONS = {
    'builder': 'anvil', 'database': 'book', 'runs': 'journal',
    'tracker': 'compass', 'community_runs': 'campfire',
    'community_builds': 'loadout', 'lfg': 'party',
}
_LOOK_UP = {'database'}
_WITH_OTHERS = {'community_runs', 'community_builds', 'lfg'}

ELDEN_VERSIONS = (
    ('elden_ring', 'Elden Ring', '/soulslike/elden-ring/'),
    ('err', 'Elden Ring Reforged', '/soulslike/err/'),
    ('convergence', 'Elden Ring The Convergence', '/soulslike/elden-ring-convergence/'),
    ('erv', 'Elden Ring Vins', '/soulslike/elden-ring-vins/'),
)


def _feature_url(kind, mode, name, builder_url, database_url):
    return {
        'builder': builder_url,
        'database': database_url,
        'runs': f'/soulslike/runs/?game={mode}',
        'tracker': f'/soulslike/tracker/?game={mode}',
        'community_runs': f'/soulslike/community-runs/?game={mode}',
        'community_builds': f'/soulslike/builds/?game={mode}',
        'lfg': f'/lfg/?game={quote(name)}',
    }.get(kind, '')


def build_hub_sections(page, name, builder_url, database_url, urls):
    """Return the hub's sections, keeping every feature the page declares."""
    mode = page['mode']
    play, look_up, together = [], [], []
    seen = set()

    def add(section, title, copy, icon, url):
        if url and title not in seen:
            seen.add(title)
            section.append({'title': title, 'copy': copy, 'icon': icon, 'url': url})

    def add_missing(section, kind, title, copy):
        if kind not in kinds:
            add(section, title, copy, _ICONS[kind], links[kind])

    links = {
        kind: _feature_url(kind, mode, name, builder_url, database_url)
        for kind in _ICONS
    }
    links.update(urls)
    kinds = {feature[3] for feature in page['features']}
    for feature in page['features']:
        title, copy, _icon, kind = feature[:4]
        section = (
            look_up if kind in _LOOK_UP
            else together if kind in _WITH_OTHERS else play
        )
        url = feature[4] if len(feature) > 4 else links.get(kind)
        add(section, title, copy, _ICONS.get(kind, 'scroll'), url)
    add_missing(play, 'runs', 'My Journeys', 'Bosses, deaths and progress for this game.')
    add(play, 'My Builds', 'Your saved setups.', 'shield', links['my_builds'])

    category = '/soulslike/database/?' + urlencode({'game': mode}) + '&category='
    add(look_up, 'Bosses', 'Boss list and details.', 'bosses', links.get('bosses') or category + 'bosses')
    add(look_up, 'Weapons', 'Weapon pages and scaling.', 'sword', links.get('weapons') or category + 'weapons')
    add(look_up, 'Guides', 'Written by players.', 'scroll', links['guides'])

    add_missing(together, 'community_builds', 'Community Builds', 'What other players use.')
    add_missing(together, 'community_runs', 'Community Journeys', 'Runs in progress.')
    add(together, 'Leaderboards', 'Public builds and runs.', 'trophy', links['leaderboards'])
    add_missing(together, 'lfg', 'Find Players', 'Co-op for this game.')
    return (
        {'title': 'Play', 'items_list': play},
        {'title': 'Look up', 'items_list': look_up},
        {'title': 'With others', 'items_list': together},
    )


def other_versions(mode):
    """Return the sibling Elden Ring versions for a hub that has them."""
    if mode not in {key for key, _name, _url in ELDEN_VERSIONS}:
        return []
    return [
        {'name': name, 'url': url}
        for key, name, url in ELDEN_VERSIONS if key != mode
    ]


def hub_journey(user_id, name):
    """Return the member's own active Journey for this game, if there is one."""
    from .home_activity import load_member_journeys

    key = game_hub_key(name)
    journeys = load_member_journeys(user_id, key) if user_id and key else []
    return journeys[0] if journeys else None


def hub_journey_context(web_user, name):
    """Return a hub's Journey card: the member's own, or a way to start one."""
    from .home_activity import journey_start_url

    journey = hub_journey(getattr(web_user, 'id', None), name)
    return {
        'hub_journey': journey,
        'hub_journey_start': (
            '' if journey else journey_start_url(web_user, game_hub_key(name))
        ),
    }
