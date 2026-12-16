"""Private Companion display model, separate from the existing v1 state."""
from contextlib import ExitStack
from hashlib import sha256
import json
import re
import time
from urllib.parse import parse_qs, urlsplit

from django.core.cache import cache
from django.http import HttpResponse, HttpResponseNotFound, JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_safe
from django_ratelimit.decorators import ratelimit
import requests
from sqlalchemy import select

from app.alfador_tracker.protocol import SCOPES
from app.alfador_tracker.views import endpoint
from app.ffxiv import collection_catalog, item_catalog
from . import companion_tracking as tracking, milestones, service
from .labels import label

TAG = 'questlog.ffxiv-companion-presentation.v1'
PAGE_SIZE = 24
COLLECTIONS = {'cards': ('cards', 'triple_triad_cards'), 'orchestrion': ('orchestrions', 'orchestrion_rolls')}
SLOT_LABELS = ('Main hand', 'Off hand', 'Head', 'Body', 'Hands', 'Legs', 'Feet', 'Earrings',
               'Necklace', 'Bracelets', 'Right ring', 'Left ring', 'Soul crystal')
TEX = re.compile(r'ui/icon/[0-9]{6}/[0-9]{6}(?:_hr1)?\.tex')
VERSION = re.compile(r'[a-zA-Z0-9._-]{1,80}')
MAX_IMAGE_BYTES = 256 * 1024


def open_catalog(stack, module):
    try:
        return stack.enter_context(module.open_catalog())
    except item_catalog.CatalogUnavailable:
        return None


def descriptor(kind, identity, catalog):
    if catalog is None:
        return None
    if kind == 'item':
        row = catalog.execute('SELECT icon FROM items WHERE id=?', (identity,)).fetchone()
        path = row['icon'] if row else None
        version = item_catalog.catalog_source(catalog)['version']
    else:
        row = catalog.execute("SELECT payload FROM collectibles WHERE category='cards' AND id=?", (identity,)).fetchone()
        if row is None:
            return None
        asset = urlsplit(json.loads(row['payload']).get('icon') or '')
        if (asset.scheme, asset.netloc, asset.path) != ('https', 'v2.xivapi.com', '/api/asset'):
            return None
        path = parse_qs(asset.query).get('path', [None])[0]
        version = 'a72e645591e5bf8b'
    if isinstance(path, str) and TEX.fullmatch(path) and VERSION.fullmatch(version):
        return path, version


def asset_href(kind, identity, catalog):
    try:
        return reverse('ffxiv_companion_presentation_asset', args=(kind, identity)) if descriptor(kind, identity, catalog) else None
    except item_catalog.CatalogUnavailable:
        return None


@require_safe
@ratelimit(key='ip', rate='180/m', block=True)
def asset(request, kind, identity):
    if kind not in ('item', 'card') or not 0 < identity <= 2**31-1:
        return HttpResponseNotFound()
    module = item_catalog if kind == 'item' else collection_catalog
    try:
        with module.open_catalog() as catalog:
            source = descriptor(kind, identity, catalog)
    except item_catalog.CatalogUnavailable:
        source = None
    if source is None:
        return HttpResponseNotFound()
    url = item_catalog.icon_url(*source)
    key = 'xiv-companion-art:' + sha256(url.encode()).hexdigest()
    try:
        image = cache.get(key)
    except OSError:
        image = None
    if not isinstance(image, bytes):
        try:
            with requests.get(url, stream=True, timeout=(2, 3), allow_redirects=False) as response:
                if response.status_code != 200 or response.headers.get('Content-Type', '').partition(';')[0] != 'image/png':
                    return HttpResponseNotFound()
                data = bytearray()
                for chunk in response.iter_content(16384):
                    data.extend(chunk)
                    if len(data) > MAX_IMAGE_BYTES:
                        return HttpResponseNotFound()
                image = bytes(data)
        except requests.RequestException:
            return HttpResponseNotFound()
        if not image.startswith(b'\x89PNG\r\n\x1a\n'):
            return HttpResponseNotFound()
        try:
            cache.set(key, image, 86400)
        except OSError:
            pass
    return HttpResponse(image, content_type='image/png', headers={
        'Cache-Control':'public, max-age=86400', 'X-Content-Type-Options':'nosniff'})


def item(identity, items):
    record = item_catalog.get_item(items, identity) if items else None
    return {'id':identity, 'name':record.get('name') if record else None,
            'detail_href':reverse('ffxiv_item', args=(identity,)) if record else None,
            'icon_href':asset_href('item', identity, items) if record else None}


def gear_slots(slots: dict, *, browser: bool = False) -> list[dict]:
    """Build both owner views from the same ordered equipment contract."""
    def render(items):
        result = []
        for slot, name in zip(tracking.SLOTS, SLOT_LABELS, strict=True):
            identity = slots[slot]
            record = item(identity, items) if identity is not None else None
            if browser and record:
                record.pop('id')
            result.append({'slot': slot, 'label': name, 'item': record})
        return result

    try:
        with ExitStack() as stack:
            return render(open_catalog(stack, item_catalog))
    except item_catalog.CatalogUnavailable:
        # A catalog read can fail after opening. Keep the Journey usable.
        if not browser:
            raise
        return render(None)


def character(db, row, now):
    value = json.loads(row['state'])
    current = value['context'] if milestones.current(value, now) else None
    job = None
    if current:
        job = {'job_id':current['job_id'], 'name':label('ClassJob', current['job_id']), 'level':current['level'],
               'synced_level':current['synced_level'], 'observed_at':value['source_observed_at'],
               'valid_until':value['lease_until']}
    snapshot = tracking.project_gear(db, row, now)
    gear = None
    if snapshot and snapshot['slots'] is not None:
        gear = {name:snapshot[name] for name in ('job_id', 'job_epoch', 'observed_at', 'valid_until')}
        gear['source'] = 'native_equipped'
        gear['slots'] = gear_slots(snapshot['slots'])
    # The native character proof has no independently bound Lodestone ID.
    return {'character':{'label':row['character_label']}, 'profile':None, 'live_job':job, 'gear':gear}


def parse(values):
    keys = set(values)
    service.require(all(len(values.getlist(key)) == 1 for key in keys))
    view = values.get('view', 'character')
    service.require(view in ('character', *COLLECTIONS, 'relics'))
    allowed = {'view'} if view == 'character' else {'view', 'page', 'q'}
    if view == 'relics':
        allowed.update(('family', 'job'))
    service.require(keys <= allowed)
    page = values.get('page', '1')
    q = values.get('q', '')
    service.require(bool(re.fullmatch(r'[1-9][0-9]{0,3}', page)) and int(page) <= 1000 and len(q) <= 80)
    family, job = values.get('family', ''), values.get('job', '')
    if view == 'relics':
        catalog = milestones.contract()[0]['relic_milestones'].values()
        service.require((not family or any(entry['family'] == family for entry in catalog))
                        and (not job or any(entry['job'] == job for entry in catalog)))
    return view, int(page), q, family, job


def relic_rows(db, row, now, needle, family, job):
    from .relic_milestones import group
    result = []
    for series in group(milestones.project(db, row, now)['relic_milestones']):
        for track in series['jobs']:
            if (family and series['family'] != family) or (job and track['job'] != job):
                continue
            for step in track['steps']:
                if needle in step['name'].casefold():
                    result.append({'achievement_id':step['record_id'], 'family':series['family'], 'job':track['job'],
                        'step':step['step'], 'name':step['name'], 'state':'earned', 'source':'native_achievement',
                        'observed_at':step['observed_at'], 'items':step['items']})
    return result


def collections(db, row, now, view, page=1, q='', family='', job='', *, require_catalog=False):
    start = (page-1)*PAGE_SIZE
    with ExitStack() as stack:
        items = open_catalog(stack, item_catalog)
        if view == 'relics':
            evidence = relic_rows(db, row, now, q.casefold(), family, job)
            total = len(evidence)
            rows = [{**step, 'items':[item(value['id'], items) for value in step['items']]}
                    for step in evidence[start:start+PAGE_SIZE]]
            revision = milestones.CATALOG_PIN
        else:
            category, domain = COLLECTIONS[view]
            observed = {record_id: observed_at for _, record_id, observed_at
                        in tracking.registration_observations(db, row, domain)}
            catalog = open_catalog(stack, collection_catalog)
            if require_catalog:
                service.require(catalog is not None, 'service_unavailable', 503)
            named = []
            if catalog is not None and observed:
                candidates = catalog.execute('SELECT id,name FROM collectibles WHERE category=? ORDER BY search_name,id', (category,))
                named = [(entry['id'],entry['name']) for entry in candidates
                         if entry['id'] in observed and q.casefold() in entry['name'].casefold()]
            if require_catalog:
                service.require(len(named) == len(observed), 'service_unavailable', 503)
            total = len(named)
            rows = [registration(category, identity, name, observed[identity], catalog, items)
                    for identity,name in named[start:start+PAGE_SIZE]]
            revision = tracking.approved_ids(domain)[1]
    return {'page':page,'has_next':start+PAGE_SIZE<total,'total_verified':total,'catalog_revision':revision,'rows':rows}


def registration(category, identity, name, observed_at, catalog, items):
    if category == 'cards':
        art = asset_href('card', identity, catalog)
    else:
        unlocks = catalog.execute("SELECT DISTINCT item_id FROM collection_items WHERE category=? "
                                  "AND id=? AND relation='unlock' LIMIT 2", (category,identity)).fetchall()
        art = asset_href('item', unlocks[0]['item_id'], items) if len(unlocks) == 1 else None
    return {'id':identity,'name':name,'icon_href':art,
            'detail_href':reverse('ffxiv_collection_entry', args=(category,identity)),
            'state':'registered','source':'native_registration','observed_at':observed_at}


@endpoint(['GET'], scope=SCOPES[2], query=('view','page','q','family','job'))
def read(request, db, principal, journey_id):
    now = int(time.time())
    row = tracking.secure_row(db, principal, journey_id, now)
    view, page, q, family, job = parse(request.GET)
    data = character(db, row, now) if view == 'character' else collections(db, row, now, view,page,q,family,job)
    return {'schema':TAG,'journey_id':journey_id,'server_now':now,'view':view,'data':data}


def owner(request, db, row, now):
    from . import workspace
    source = workspace.extension(db, row)
    if not source or not tracking.available(db):
        return workspace.private(JsonResponse({'error':'unavailable'},status=404))
    source = milestones.authorized(db, row['user_id'], source['id'], now)
    return workspace.private(JsonResponse({'schema':TAG,'journey_id':source['id'],'server_now':now,
                                           'view':'character','data':character(db,source,now)}))
