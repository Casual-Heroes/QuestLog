"""Public Lodestone profiles and the QuestLog character directory."""
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

from django.core.cache import cache
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from django_ratelimit.decorators import ratelimit

from app.db import get_db_session
from app.ffxiv import collection_catalog, item_catalog, lodestone_profile, views_ffxiv
from app.ffxiv.character_directory import directory_page
from app.questlog_web.helpers import get_web_user

_LODESTONE_ID = re.compile(r'[0-9]{1,20}')
_PROFILE_TABS = {
    'profile': 'Profile', 'jobs': 'Jobs', 'mounts': 'Mounts',
    'minions': 'Minions', 'achievements': 'Achievements',
}


@require_safe
@never_cache
@ratelimit(key='ip', rate='30/m', method=['GET', 'HEAD'], block=True)
def characters_page(request):
    viewer = get_web_user(request)
    name = ' '.join(request.GET.get('name', '').split())
    world = request.GET.get('world', '').strip()
    directory_world = request.GET.get('directory_world', '').strip()[:50]
    company = request.GET.get('company', '').strip()[:200]
    raw_page = request.GET.get('page', '')
    page = max(1, int(raw_page)) if re.fullmatch(r'[0-9]{1,9}', raw_page) else 1
    results, error = [], ''
    if len(name) > 100 or len(world) > 80:
        name, world = name[:100], world[:80]
        error = 'Enter a shorter character name or Home World.'
    elif name:
        try:
            results = views_ffxiv._lodestone_search_characters(name, world)
        except views_ffxiv.UnknownLodestoneWorld:
            error = 'Check the Home World name or leave it blank to search all worlds.'
        except views_ffxiv.LodestoneSearchUnavailable:
            error = 'Lodestone search is temporarily unavailable. Try again shortly.'

    with get_db_session() as db:
        entries, page, pages = directory_page(
            db, viewer, world=directory_world, free_company=company, page=page,
        )
    filters = urlencode(dict(directory_world=directory_world, company=company))

    return render(request, 'questlog_web/ffxiv_characters.html', {
        'web_user': viewer, 'active_page': 'ffxiv_characters',
        'name': name, 'world': world, 'results': results, 'search_error': error,
        'entries': entries,
        'directory_world': directory_world, 'company': company, 'page': page,
        'previous': f'?{filters}&page={page - 1}#browse' if page > 1 else '',
        'next': f'?{filters}&page={page + 1}#browse' if page < pages else '',
    })


def public_character_data(lodestone_id, section='profile'):
    character = views_ffxiv._lodestone_fetch_character(lodestone_id)
    if not character or not character.get('character_name'):
        return None
    profile = character.get('public_profile')
    if not profile or profile.get('private'):
        return None
    if section == 'profile':
        cache_key = f'ffxiv:public-profile:gear:v1:{lodestone_id}'
        gear = cache.get(cache_key)
        job_icon = profile.get('job_icon')
        find_job = job_icon and not character.get('active_job')
        job_key = f'ffxiv:public-job-name:v1:{job_icon}'
        job_name = cache.get(job_key) if find_job else None
        with ThreadPoolExecutor(max_workers=1) as worker:
            jobs = worker.submit(views_ffxiv._lodestone_fetch_class_jobs, lodestone_id) if find_job and not job_name else None
            if gear is None:
                lodestone_profile.add_equipped_item_details(profile, views_ffxiv._LODESTONE_HEADERS)
                gear = profile.get('gear', [])
                cache.set(cache_key, gear, 60)
            if jobs:
                job_name = next((
                    job['name'] for job in (jobs.result() or [])
                    if job.get('icon_url') == job_icon and job.get('level')
                ), None)
                if job_name:
                    cache.set(job_key, job_name, 3600)
        if job_name:
            character['active_job'] = job_name
        character['gear'] = item_catalog.link_equipped_items(gear)
        character['attribute_groups'] = lodestone_profile.group_attributes(profile.get('attributes', []))
    elif section == 'jobs':
        character['jobs'] = views_ffxiv._lodestone_fetch_class_jobs(lodestone_id)
    return character


@require_safe
@never_cache
@ratelimit(key='ip', rate='20/m', method=['GET', 'HEAD'], block=True)
def character_page(request, lodestone_id):
    if not _LODESTONE_ID.fullmatch(lodestone_id):
        raise Http404
    section = request.GET.get('section', 'profile')
    if section not in _PROFILE_TABS:
        section = 'profile'
    raw_page = request.GET.get('page', '')
    number = max(1, int(raw_page)) if re.fullmatch(r'[0-9]{1,4}', raw_page) else 1
    character = public_character_data(lodestone_id, section)
    collection = None
    if character and section in {'mounts', 'minions'}:
        collection = lodestone_profile.public_collectibles(
            lodestone_id, section[:-1], number, views_ffxiv._LODESTONE_HEADERS,
        )
    elif character and section == 'achievements':
        collection = lodestone_profile.public_achievements(lodestone_id, number, views_ffxiv._LODESTONE_HEADERS)
    if collection:
        collection_catalog.add_public_profile_links(section, collection['items'])
    return render(request, 'questlog_web/ffxiv_public_character.html', {
        'web_user': get_web_user(request), 'active_page': 'ffxiv_characters',
        'character': character, 'lodestone_id': lodestone_id,
        'section': section, 'tabs': _PROFILE_TABS.items(), 'collection': collection,
        'section_title': _PROFILE_TABS[section],
        'previous_page': collection['page'] - 1 if collection and collection['page'] > 1 else None,
        'next_page': collection['page'] + 1 if collection and collection['has_next'] else None,
        'lodestone_url': f'{views_ffxiv._LODESTONE_BASE}/character/{lodestone_id}/',
        'lodestone_section': {
            'jobs': 'class_job/', 'mounts': 'mount/', 'minions': 'minion/',
            'achievements': 'achievement/',
        }.get(section, ''),
    }, status=200 if character else 404)
