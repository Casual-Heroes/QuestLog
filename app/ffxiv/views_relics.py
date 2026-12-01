"""FFXIV relic guides and owner-confirmed progress."""

import json
from pathlib import Path
from urllib.parse import urlencode

from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from sqlalchemy.exc import ProgrammingError

from app.db import get_db_session
from app.ffxiv import item_catalog
from app.ffxiv.models import WebFfxivCharacter, WebFfxivRelicProgress
from app.questlog_web.helpers import add_web_user_context


SERIES = 'manderville'
JOBS = {
    'PLD': 'Paladin', 'MNK': 'Monk', 'WAR': 'Warrior', 'DRG': 'Dragoon',
    'BRD': 'Bard', 'NIN': 'Ninja', 'DRK': 'Dark Knight', 'MCH': 'Machinist',
    'WHM': 'White Mage', 'BLM': 'Black Mage', 'SMN': 'Summoner', 'SCH': 'Scholar',
    'AST': 'Astrologian', 'SAM': 'Samurai', 'RDM': 'Red Mage', 'GNB': 'Gunbreaker',
    'DNC': 'Dancer', 'SGE': 'Sage', 'RPR': 'Reaper', 'VPR': 'Viper', 'PCT': 'Pictomancer',
}
MANDERVILLE_STEPS = (
    ('Manderville', 'Make It a Manderville', 'The Imperfect Gentleman', 'Make Another Manderville', 38420, 'Manderium Meteorite'),
    ('Amazing', 'Well-oiled', 'Generational Bonding', 'The Next Mander-level', 38940, 'Complementary Chondrite'),
    ('Majestic', 'A Spirited Reforging', 'Not from Around Here', 'In Need of Adjustment', 40322, 'Amplifying Achondrite'),
    ('Mandervillous', 'Resonating with Perfection', 'Gentlemen at Heart', 'Positively Mandervillous', 41032, 'Cosmic Crystallite'),
)
EXPANSIONS = {
    2: 'A Realm Reborn', 3: 'Heavensward', 4: 'Stormblood',
    5: 'Shadowbringers', 6: 'Endwalker', 7: 'Dawntrail',
}
CATEGORIES = {'weapons': 'Weapons', 'armor': 'Armor'}
GUIDES = {
    'zodiac': ('Zodiac Weapons', 'https://ffxivcollect.com/relics/weapons'),
    'anima': ('Soul without Life', 'https://na.finalfantasyxiv.com/lodestone/playguide/db/quest/0136a6df60a/'),
    'eureka': ('Unlock Eureka', 'https://na.finalfantasyxiv.com/lodestone/playguide/db/quest/ffcee4a9225/'),
    'resistance': ('Fire in the Forge', 'https://na.finalfantasyxiv.com/lodestone/playguide/db/quest/b8f5286c6eb/'),
    'manderville': ('Manderville quest notes', 'https://na.finalfantasyxiv.com/lodestone/topics/detail/012d8e96b662a92eb4405c25b9958184db248348/'),
    'phantom': ('Phantom weapon unlock and first steps', 'https://na.finalfantasyxiv.com/lodestone/topics/detail/6e4b5a23048ddb2569b12f8567baf7e8a2f370d9'),
}
STARTING_STEPS = {
    'zodiac': 'Start A Relic Reborn for your job with Gerolt in North Shroud.',
    'anima': 'Take Soul without Life at Azys Lla (X:7.4, Y:11.5) on the job you are tracking.',
    'eureka': 'Obtain your job’s Antiquated weapon and complete And We Shall Call It Eureka to enter Anemos.',
    'resistance': 'Take Fire in the Forge in Gangos (X:6.3, Y:5.0) on the job you are tracking.',
    'phantom': 'Progress One Last Hurrah, then complete Arcane Artistry and Forging the Phantasmal in Phantom Village.',
}
INDEX = json.loads(Path(__file__).with_name('relic_series.json').read_text(encoding='utf-8'))
RELIC_SERIES = INDEX['series']
ITEM_SERIES = {
    item_id: series for series, group in RELIC_SERIES.items() for item_id in group.get('items', [])
}
REWARD_STAGES = {
    item_id: (series, job, number, len(stages))
    for series, group in RELIC_SERIES.items()
    for job, stages in group.get('jobs', {}).items()
    for number, rewards in enumerate(stages, 1)
    for item_id in rewards
}


def _expansion_name(expansion):
    return EXPANSIONS.get(expansion, f'Expansion {expansion}' if expansion else 'Multiple expansions')


def _stage_instructions(series, number):
    if series == SERIES and number <= len(MANDERVILLE_STEPS):
        title, quest, prerequisite, repeatable, material_id, material = MANDERVILLE_STEPS[number - 1]
        return dict(title=title, quest=quest, prerequisite=prerequisite, repeatable=repeatable,
                    material=material, material_id=material_id)
    if number == 1 and series in STARTING_STEPS:
        return {'starting_step': STARTING_STEPS[series]}
    return {}


def relic_item_reference(db, item_id):
    """Resolve a catalog item to the exact supported relic series and stage."""
    params = {}
    instructions = {}
    if item_id in REWARD_STAGES:
        series, job, number, total = REWARD_STAGES[item_id]
        params.update(job=job)
        fragment = f'relic-stage-{number}'
        instructions = _stage_instructions(series, number)
        material_id = instructions.get('material_id')
        if material_id and not item_catalog.get_item(db, material_id):
            instructions['material_id'] = None
        stage = {'number': number, 'total': total, 'job': JOBS.get(job, job)}
    elif item_id in ITEM_SERIES:
        series = ITEM_SERIES[item_id]
        params.update(item=item_id)
        fragment = 'relic-next'
        stage = None
    else:
        return None
    group = RELIC_SERIES[series]
    guide = GUIDES.get(series)
    tracker_path = reverse('ffxiv_relics')
    query = urlencode({'series': series, **params})
    return {
        'series': group['name'], 'expansion': _expansion_name(group['expansion']),
        'category': CATEGORIES[group['category']], 'stage': stage,
        'instructions': instructions,
        'guide': {'title': guide[0], 'url': guide[1]} if guide else None,
        'tracker_url': f'{tracker_path}?{query}#{fragment}',
    }


def _item_details(item_ids):
    if not item_ids:
        return {}
    ids = tuple(dict.fromkeys(item_ids))
    try:
        with item_catalog.open_catalog() as db:
            version = item_catalog.catalog_source(db)['version']
            placeholders = ','.join('?' for _ in ids)
            rows = db.execute(
                f'SELECT id, name, category, icon, item_level FROM items WHERE id IN ({placeholders})', ids,
            )
            return {row['id']: {**row, 'icon_url': item_catalog.icon_url(row['icon'], version)} for row in rows}
    except item_catalog.CatalogUnavailable:
        return {}


def _stage_details(job, series=SERIES):
    rewards = RELIC_SERIES[series]['jobs'][job]
    ids = [item_id for stage in rewards for item_id in stage]
    if series == SERIES:
        ids.extend(step[4] for step in MANDERVILLE_STEPS)
    catalog = _item_details(ids)
    stages = []
    for number, reward_ids in enumerate(rewards, 1):
        stage = {
            'number': number,
            'title': catalog.get(reward_ids[0], {}).get('name', f'Stage {number}'),
            'rewards': [catalog[item_id] for item_id in reward_ids if item_id in catalog],
        }
        stage.update(_stage_instructions(series, number))
        if stage.get('material_id') not in catalog:
            stage.pop('material_id', None)
        stages.append(stage)
    return stages


def _tracked_relics(progress):
    owned_ids = [
        int(key.removeprefix('item-')) for (key, job), step in progress.items()
        if job == 'ITEM' and step == 1 and key.removeprefix('item-').isascii()
        and key.removeprefix('item-').isdigit()
    ]
    stage_items = {}
    for (series, job), step in progress.items():
        stages = RELIC_SERIES.get(series, {}).get('jobs', {}).get(job)
        if stages and step > 0 and stages[min(step, len(stages)) - 1]:
            stage_items[series, job] = stages[min(step, len(stages)) - 1][0]
    items = _item_details([*owned_ids, *stage_items.values()])
    tracked = []
    for (series, job), step in progress.items():
        stages = RELIC_SERIES.get(series, {}).get('jobs', {}).get(job)
        if stages:
            tracked.append({
                'name': f"{RELIC_SERIES[series]['name']} · {JOBS.get(job, job)}",
                'url': '?' + urlencode({'series': series, 'job': job}),
                'status': 'Complete' if step >= len(stages) else f'{step}/{len(stages)} stages',
                'icon': items.get(stage_items.get((series, job)), {}).get('icon_url'),
            })
    for item_id in owned_ids:
        if item_id in items and item_id in ITEM_SERIES:
            tracked.append({
                'name': items[item_id]['name'], 'status': 'Collected',
                'icon': items[item_id].get('icon_url'),
                'url': '?' + urlencode({'series': ITEM_SERIES[item_id], 'item': item_id}),
            })
    return sorted(tracked, key=lambda row: row['name'].casefold())


def read_relic_progress(db, character_id):
    return {
        (series, job): count for series, job, count in db.query(
            WebFfxivRelicProgress.series, WebFfxivRelicProgress.job,
            WebFfxivRelicProgress.completed_stages,
        ).filter_by(character_id=character_id)
    }


def relic_collection(character_id):
    """Project the same owner-bound progress used by Relic Tracker onto Collections."""
    try:
        with get_db_session() as db:
            progress = read_relic_progress(db, character_id)
    except ProgrammingError:
        progress = None
    return build_relic_collection(progress)


def build_relic_collection(progress, *, series=None):
    """Project saved relic stages onto the catalog, optionally for one series."""
    saved = progress or {}
    collected = {
        item_id for item_id, (series, job, stage, _) in REWARD_STAGES.items()
        if saved.get((series, job), 0) >= stage
    }
    collected.update(
        item_id for item_id in ITEM_SERIES if saved.get((f'item-{item_id}', 'ITEM')) == 1
    )
    groups = []
    series_groups = ([(series, RELIC_SERIES[series])] if series else
                     sorted(RELIC_SERIES.items(), key=lambda entry: (entry[1]['expansion'] or 99, entry[1]['name'])))
    for key, group in series_groups:
        ids = group.get('items')
        if ids is None:
            ids = [item for stages in group['jobs'].values() for stage in stages for item in stage]
        groups.append({
            'name': group['name'], 'expansion': _expansion_name(group['expansion']),
            'id': key, 'total': len(ids), 'collected': sum(item in collected for item in ids),
            'ids': ids,
        })
    details = _item_details([item for group in groups for item in group['ids']])
    for group in groups:
        group['items'] = [{**details[item], 'collected': item in collected}
                          for item in group.pop('ids') if item in details]
    return {
        'groups': groups, 'collected': len(collected), 'total': len(REWARD_STAGES) + len(ITEM_SERIES),
        'progress_available': progress is not None, 'items_available': bool(details),
    }


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
@add_web_user_context
def ffxiv_relics(request):
    viewer = request.web_user
    character = None
    progress = {}
    storage_unavailable = False
    path = reverse('ffxiv_relics')
    params = request.POST if request.method == 'POST' else request.GET
    series = params.get('series', SERIES)
    if series not in RELIC_SERIES:
        if request.method == 'POST':
            return HttpResponseBadRequest('Choose a valid relic series.')
        series = SERIES
    group = RELIC_SERIES[series]
    jobs = group.get('jobs', {})
    job = params.get('job', '')
    raw_item = params.get('item', '')
    item_id = int(raw_item) if raw_item.isascii() and raw_item.isdigit() and len(raw_item) <= 9 else None
    if request.method == 'POST' and not viewer:
        return redirect(f"{reverse('questlog_web_login')}?{urlencode({'next': path})}")

    if viewer:
        try:
            with get_db_session() as db:
                query = db.query(
                    WebFfxivCharacter.id, WebFfxivCharacter.character_name, WebFfxivCharacter.active_job,
                ).filter_by(user_id=viewer.id, is_primary=True).order_by(WebFfxivCharacter.id)
                if request.method == 'POST':
                    query = query.with_for_update()
                character = query.first()
                if request.method == 'POST':
                    if not character or params.get('character') != str(character.id):
                        return HttpResponseBadRequest('Choose a relic for your linked character.')
                    stage = params.get('stage', '')
                    if jobs:
                        if job not in jobs or stage not in {str(n) for n in range(len(jobs[job]) + 1)}:
                            return HttpResponseBadRequest('Choose a valid relic stage.')
                        storage_key = (series, job)
                        selection = {'job': job}
                    else:
                        if item_id not in group['items'] or stage not in {'0', '1'}:
                            return HttpResponseBadRequest('Choose a valid relic item.')
                        storage_key = (f'item-{item_id}', 'ITEM')
                        selection = {'item': item_id}
                    row = db.get(WebFfxivRelicProgress, (character.id, *storage_key))
                    if row is None:
                        row = WebFfxivRelicProgress(character_id=character.id, series=storage_key[0], job=storage_key[1])
                        db.add(row)
                    row.completed_stages = int(stage)
                    return redirect(f"{path}?{urlencode({'series': series, **selection, 'saved': '1'})}")
                if character:
                    progress = read_relic_progress(db, character.id)
        except ProgrammingError:
            storage_unavailable = True

    items = {}
    stages = []
    if jobs:
        if job not in jobs:
            job = next((code for code in jobs if (series, code) in progress), '')
            if character and not job:
                job = next((code for code in jobs if character.active_job == JOBS.get(code)), '')
            job = job or next(iter(jobs))
        stages = _stage_details(job, series)
        progress_key = (series, job)
    else:
        items = _item_details(group['items'])
        if item_id not in items:
            item_id = next((item for item in group['items'] if item in items), None)
        progress_key = (f'item-{item_id}', 'ITEM')

    completed = progress.get(progress_key, 0)
    series_groups = {}
    for key, entry in sorted(RELIC_SERIES.items(), key=lambda pair: (pair[1]['expansion'] or 99, pair[1]['name'])):
        expansion = _expansion_name(entry['expansion'])
        series_groups.setdefault(expansion, []).append((key, entry['name'], CATEGORIES[entry['category']]))
    return render(request, 'questlog_web/ffxiv_relics.html', {
        'active_page': 'ffxiv_tools', 'web_user': viewer, 'character': character,
        'series': series, 'group': group, 'series_groups': series_groups,
        'expansion': _expansion_name(group['expansion']), 'category': CATEGORIES[group['category']],
        'jobs': sorted(((code, JOBS.get(code, code)) for code in jobs), key=lambda entry: entry[1]),
        'job': job, 'job_name': JOBS.get(job, job),
        'item': items.get(item_id),
        'items': [{**items[item], 'collected': progress.get((f'item-{item}', 'ITEM')) == 1}
                  for item in group.get('items', []) if item in items],
        'stages': stages, 'completed': completed,
        'next_stage': stages[completed] if 0 <= completed < len(stages) else None,
        'tracked': _tracked_relics(progress), 'guide': GUIDES.get(series),
        'catalog_patch': INDEX['patch'],
        'saved': request.GET.get('saved') == '1' and progress_key in progress,
        'storage_unavailable': storage_unavailable,
    }, status=503 if storage_unavailable and request.method == 'POST' else 200)
