"""Public FFXIV link metadata, kept separate from browser permissions."""
from urllib.parse import parse_qs, urlsplit

from django import template
from django.urls import reverse
from django.utils.html import strip_tags
from django.utils.text import Truncator

register = template.Library()
ORIGIN = 'https://questlog.casual-heroes.com'
COAST = 'loading-2.webp'
VALLEY = 'loading-10.webp'
GROVE = 'loading-13.webp'
IMAGE_HOSTS = frozenset({
    'xivapi.com', 'v2.xivapi.com', 'ffxivcollect.com', 'lds-img.finalfantasyxiv.com',
    'img2.finalfantasyxiv.com', 'questlog.casual-heroes.com',
})
TOOLS = {
    'ffxiv': ('Final Fantasy XIV', 'Explore FFXIV tools and join the Casual Heroes Free Company.', VALLEY),
    'ffxiv_tools': ('FFXIV Tools', 'Plan your FFXIV Journeys, track collections and resets, and find gathering timers, housing and job guides.', COAST),
    'ffxiv_apply': ('Join the Casual Heroes Free Company', 'Apply to the Casual Heroes Free Company on Halicarnassus.', GROVE),
    'ffxiv_characters': ('FFXIV Character Directory', 'Find public Lodestone profiles and browse their jobs and collections.', GROVE),
    'ffxiv_items': ('FFXIV Item Database', 'Look up gear, crafting materials, and where to acquire items in Final Fantasy XIV.', COAST),
    'ffxiv_journeys': ('FFXIV Journeys', 'Track your FFXIV sessions, duties, objectives and achievements.', GROVE),
    'ffxiv_collection': ('FFXIV Collection Tracker', 'Track your character’s mounts, minions, achievements and other collections.', 'journey-mounts.webp'),
    'ffxiv_deep_dungeon': ('FFXIV Deep Dungeon Tracker', 'Log runs, floors and personal bests for FFXIV Deep Dungeons.', 'journey-deep-dungeons.webp'),
    'ffxiv_fc': ('FFXIV Free Company Progress', 'View Free Company raid clears and see what your group is working toward.', GROVE),
    'ffxiv_field_ops': ('FFXIV Field Operations', 'Track progress through Eureka, Bozja and Occult Crescent.', 'journey-field-operations.webp'),
    'ffxiv_gathering': ('FFXIV Gathering Timers', 'Check Eorzea time and find unspoiled, legendary and ephemeral gathering nodes.', GROVE),
    'ffxiv_housing': ('FFXIV Housing Tracker', 'Find open housing plots by world, district and plot size.', 'empyreum.webp'),
    'ffxiv_hunt_board': ('FFXIV Hunt Board', 'Track community sightings and defeat times for hunts and world bosses.', VALLEY),
    'ffxiv_job_guides': ('FFXIV Job Guides', 'Browse player guides for FFXIV jobs, with gear, openers and rotations.', VALLEY),
    'ffxiv_market_board': ('FFXIV Market Board', 'Compare current listings and recent sales across FFXIV worlds.', COAST),
    'ffxiv_ocean_fishing': ('FFXIV Ocean Fishing', 'Check upcoming departures, routes, and achievement fishing windows.', COAST),
    'ffxiv_relics': ('FFXIV Relic Tracker', 'Track relic weapons and armor by series and job.', VALLEY),
    'ffxiv_resets': ('FFXIV Reset Checklist', 'Plan daily and weekly duties, roulettes and other recurring tasks.', GROVE),
    'ffxiv_triple_triad': ('FFXIV Triple Triad Tracker', 'Browse Triple Triad cards, check acquisition sources and build decks.', 'journey-triple-triad.webp'),
}
# Only public labels from exact paths may appear on the login page.
LOGIN_TOOLS = {
    '/ffxiv/tools/journeys/': 'ffxiv_journeys',
    '/ffxiv/tools/collection/': 'ffxiv_collection',
    '/ffxiv/tools/job-guides/': 'ffxiv_job_guides',
}
PARTY_FINDER = ('FFXIV Party Finder', 'Find or post a group for FFXIV duties and community events.', VALLEY)


def safe_image(value):
    if not isinstance(value, str) or not value:
        return ''
    if value.startswith('/media/uploads/') and not any(char in value for char in ('\\', '?', '#')):
        if not any(segment in ('.', '..') for segment in value.split('/')):
            return ORIGIN + value
    try:
        parsed = urlsplit(value)
    except ValueError:
        return ''
    if parsed.scheme == 'https' and parsed.netloc in IMAGE_HOSTS and parsed.path and not parsed.fragment:
        return value
    return ''


def card(path, title, description, artwork, image=''):
    image = safe_image(image)
    return {
        'url': ORIGIN + path, 'title': Truncator(strip_tags(title)).chars(100) + ' | QuestLog',
        'description': Truncator(' '.join(strip_tags(description).split())).chars(200),
        'image': image or f'{ORIGIN}/static/ffxiv/art/{artwork}',
        'alt': title if image else 'Final Fantasy XIV artwork for ' + title,
        'format': 'summary' if image or artwork.startswith('journey-') else 'summary_large_image',
    }


def record(context, route, path):
    if route == 'ffxiv_item' and (item := context.get('item')):
        return card(path, item['name'], item.get('description') or
                    f"View {item['name']} and its acquisition sources in the FFXIV Item Database.",
                    COAST, item.get('icon_url'))
    if route == 'ffxiv_quest' and (quest := context.get('quest')):
        return card(path, quest['name'], quest.get('summary') or
                    f"View the start, objectives and rewards for {quest['name']}.", GROVE, quest.get('icon_url'))
    if route in ('ffxiv_collection_catalog', 'ffxiv_collection_category'):
        heading = context.get('heading') or 'FFXIV Collections'
        return card(path, heading, f'Browse {heading} and find how to obtain entries in Final Fantasy XIV.', GROVE)
    if route == 'ffxiv_collection_entry' and (entry := context.get('entry')):
        return card(path, entry['name'], entry.get('description') or
                    f"See how to obtain {entry['name']} in FFXIV Collections.",
                    GROVE, entry.get('image') or entry.get('icon'))
    if route == 'ffxiv_public_character' and (character := context.get('character')):
        return card(path, character['character_name'], 'View this character’s public FFXIV jobs and collections.',
                    GROVE, character.get('portrait_url') or character.get('avatar_url'))
    if route == 'ffxiv_job_hub' and (job := context.get('job')):
        title = f"FFXIV {job['name']} Guides"
        return card(path, title, f"Browse FFXIV {job['name']} gear, opener and rotation guides.",
                    VALLEY, context.get('job_icon_url'))
    if route == 'ffxiv_guide_detail' and (guide := context.get('guide')) and guide.get('is_hidden') is False:
        image = next((block.get('content') for block in guide.get('blocks', [])
                      if isinstance(block, dict) and block.get('type') == 'image' and safe_image(block.get('content'))),
                     context.get('job_icon_url'))
        return card(path, guide['title'], guide.get('summary') or f"Read {guide['title']}, a community FFXIV guide.",
                    VALLEY, image)
    return None


@register.simple_tag(takes_context=True)
def ffxiv_preview(context):
    request = context.get('request')
    match = getattr(request, 'resolver_match', None)
    route = match.url_name if match else None
    if route in TOOLS:
        return card(reverse(route), *TOOLS[route])
    if route == 'questlog_web_login':
        try:
            target = urlsplit(request.GET.get('next', ''))
        except ValueError:
            return None
        if target.netloc or target.scheme or '\\' in target.path:
            return None
        tool = LOGIN_TOOLS.get(target.path)
        if target.path.startswith(('/ffxiv/tools/journeys/', '/ffxiv/journey-share/')):
            tool = 'ffxiv_journeys'
        if target.path == '/lfg/create/' and parse_qs(target.query).get('game') == ['ffxiv']:
            return card('/lfg/create/?game=ffxiv', PARTY_FINDER[0], 'Sign in to use the FFXIV Party Finder.', PARTY_FINDER[2])
        if tool:
            title, _, artwork = TOOLS[tool]
            return card(reverse(tool), title, f'Sign in to use {title} on QuestLog.', artwork)
    if route == 'questlog_web_lfg_create' and request.GET.getlist('game') == ['ffxiv']:
        return card('/lfg/create/?game=ffxiv', *PARTY_FINDER)
    if route in ('ffxiv_journey', 'ffxiv_journey_invite'):
        if route == 'ffxiv_journey' and context.get('preview_public_journey') is True:
            title = context.get('journey_name') or 'FFXIV Journey'
            return card(reverse(route, kwargs=match.kwargs), title, 'View this published Final Fantasy XIV Journey.', GROVE)
        return card(reverse('ffxiv_journeys'), *TOOLS['ffxiv_journeys'])
    if route in ('ffxiv_guide_create', 'ffxiv_guide_edit'):
        return card(reverse('ffxiv_job_guides'), *TOOLS['ffxiv_job_guides'])
    if route in ('ffxiv_item', 'ffxiv_quest', 'ffxiv_collection_catalog', 'ffxiv_collection_category',
                 'ffxiv_collection_entry', 'ffxiv_public_character', 'ffxiv_job_hub', 'ffxiv_guide_detail'):
        return record(context, route, reverse(route, kwargs=match.kwargs))
    return None
