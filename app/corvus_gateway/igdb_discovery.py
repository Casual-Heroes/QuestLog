"""Bounded live IGDB catalog access, never a caller-selected proxy/query."""
import asyncio
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import quote,urlsplit

from django.core.cache import cache
from sqlalchemy import text

from . import game_services as s

FIELDS=('name','slug','summary','storyline','first_release_date','updated_at','version_title',
    'version_parent','game_type.type','game_status.status','cover.image_id','screenshots.image_id',
    'artworks.image_id','platforms.name','genres.name','themes.name','game_modes.name',
    'involved_companies.company.name','involved_companies.developer','involved_companies.publisher',
    'release_dates.date','release_dates.human','release_dates.platform.name',
    'release_dates.release_region.region','rating','rating_count','total_rating','total_rating_count',
    'hypes','external_games.uid','external_games.url')
REFERENCES={'genres':'genres','platforms':'platforms','themes':'themes','game-modes':'game_modes',
    'game-types':'game_types','game-statuses':'game_statuses','companies':'companies'}
FILTERS={'platforms':'platforms','genres':'genres','themes':'themes','game_modes':'game_modes',
    'game_types':'game_type','companies':'involved_companies.company'}
SORTS={'name':'name asc','release_asc':'first_release_date asc','release_desc':'first_release_date desc',
       'rating':'total_rating desc','hype':'hypes desc'}


def number(value,low,high):
    if not isinstance(value,str) or not value.isascii() or not value.isdecimal() or len(value)>10:s.fail('invalid_integer')
    return s.integer(int(value),low,high)


def query_spec(operation,params,*,identity=None,reference=None,now=None):
    from app.utils.igdb import escape_igdb_string,normalize_igdb_search_query
    now=int(time.time()) if now is None else now
    allowed={'q','limit','offset'} if operation=='reference' else set() if operation=='detail' else {
        'q','match','limit','offset','release','sort','from','to',*FILTERS}
    s.exact(params,allowed)
    limit=number(params.get('limit','25'),1,50)
    offset=number(params.get('offset','0'),0,100000)
    q=params.get('q','')
    if not isinstance(q,str) or len(q)>100 or (q and len(normalize_igdb_search_query(q))<2):s.fail('invalid_query')
    q=normalize_igdb_search_query(q)
    where=[];search='';sort=''
    if operation=='detail':
        where=['id='+str(s.integer(identity,1,2**31-1))];limit=1
    elif operation=='reference':
        if reference not in REFERENCES:s.fail('unsupported_reference',404)
        label='type' if reference=='game-types' else 'status' if reference=='game-statuses' else 'name'
        if q:where.append(label+' ~ *"'+escape_igdb_string(q)+'"*')
        sort='sort '+label+' asc;'
    else:
        mode=params.get('match','name')
        if mode not in {'name','text'}:s.fail('invalid_match')
        if q and mode=='name':search='search "'+escape_igdb_string(q)+'";'
        elif q:
            term='*"'+escape_igdb_string(q)+'"*'
            where.append('(name ~ '+term+' | summary ~ '+term+' | storyline ~ '+term+')')
        release=params.get('release','upcoming' if operation=='upcoming' else 'all')
        if release not in {'all','upcoming','released','undated'}:s.fail('invalid_release_filter')
        if operation=='upcoming' and release!='upcoming':s.fail('incompatible_filters')
        if release=='upcoming':where.append('first_release_date >= '+str(now))
        elif release=='released':where.append('first_release_date < '+str(now))
        elif release=='undated':where.append('first_release_date = null')
        for name,operator in [('from','>='),('to','<=')]:
            if name in params:
                if release=='undated':s.fail('incompatible_filters')
                where.append('first_release_date '+operator+' '+str(number(params[name],0,4102444800)))
        if 'from' in params and 'to' in params and int(params['from'])>int(params['to']):s.fail('incompatible_filters')
        for key,field in FILTERS.items():
            if key in params:
                values=params[key].split(',')
                if not 1<=len(values)<=20:s.fail('too_many_filter_ids')
                ids=sorted({number(v,1,2**31-1) for v in values})
                where.append(field+' = ('+','.join(map(str,ids))+')')
        selected=params.get('sort','relevance' if search else 'release_asc' if release=='upcoming' else 'name')
        if selected=='relevance':
            if not search:s.fail('relevance_requires_name_search')
        elif selected in SORTS:
            # IGDB search determines relevance ordering. Use text match for an
            # explicitly sorted search rather than mixing incompatible clauses.
            if search:s.fail('use_text_match_for_sorted_search')
            sort='sort '+SORTS[selected]+';'
        else:s.fail('invalid_sort')
    endpoint=REFERENCES[reference] if operation=='reference' else 'games'
    fields='name,slug' if operation=='reference' and reference in {'platforms','companies'} else label if operation=='reference' else ','.join(FIELDS)
    body=search+'fields '+fields+';'+('where '+' & '.join(where)+';' if where else '')+sort
    body+=f'limit {limit if operation=="detail" else limit+1}; offset {offset};'
    return endpoint,body,limit,offset


async def _fetch(endpoint,body):
    from app.utils.igdb import _client
    if endpoint not in {'games',*REFERENCES.values()} or len(body)>16000:s.fail('invalid_igdb_request')
    if not _client.client_id or not _client.client_secret:s.fail('igdb_not_configured',503)
    payload=json.dumps({'endpoint':endpoint,'query':body,
        'client_id':_client.client_id,'client_secret':_client.client_secret}).encode()
    if len(payload)>32768:s.fail('invalid_igdb_request')
    # A requests/aiohttp socket timeout alone cannot bound OS DNS resolution.
    # A fixed, isolated child gives this request an actual wall-clock limit.
    try:
        result=subprocess.run([sys.executable,'-I',str(Path(__file__).with_name('igdb_worker.py'))],
            input=payload,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=10,
            env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},check=False)
        if result.returncode or len(result.stdout)>3*1024*1024:s.fail('igdb_unavailable',503)
        value=json.loads(result.stdout)
    except (OSError,subprocess.TimeoutExpired,ValueError):s.fail('igdb_unavailable',503)
    if not isinstance(value,dict):s.fail('igdb_invalid_response',503)
    if value.get('error'):
        code=value['error'] if value['error'] in {'igdb_auth_unavailable','igdb_rate_limited','igdb_invalid_response'} else 'igdb_unavailable'
        s.fail(code,503)
    rows=value.get('rows')
    if not isinstance(rows,list) or len(rows)>51 or any(not isinstance(row,dict) for row in rows):s.fail('igdb_invalid_response',503)
    return rows


@contextmanager
def _catalog_lock():
    from app.db import get_engine
    with get_engine().connect() as db:
        name='ql:igdb:discovery'
        if db.execute(text('SELECT GET_LOCK(:name,0)'),{'name':name}).scalar()!=1:s.fail('igdb_busy',429)
        try:
            if cache.get('igdb-discovery-cooldown'):s.fail('igdb_busy',429)
            cache.set('igdb-discovery-cooldown',True,timeout=1)
            yield
        finally:
            try:
                if db.execute(text('SELECT RELEASE_LOCK(:name)'),{'name':name}).scalar()!=1:db.invalidate()
            except Exception:
                db.invalidate()
                raise


def _record(row):
    roots={field.split('.')[0] for field in FIELDS}|{'id'}
    value={k:v for k,v in row.items() if k in roots}
    identity=value.get('id');name=value.get('name')
    if type(identity) is not int or not isinstance(name,str):s.fail('igdb_invalid_response',503)
    slug=value.get('slug') or ''
    url='https://www.igdb.com/games/'+slug if isinstance(slug,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,200}',slug) else None
    image=(value.get('cover') or {}).get('image_id')
    image_url='https://images.igdb.com/igdb/image/upload/t_cover_big/'+image+'.jpg' if isinstance(image,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}',image) else None
    steam=[]
    for entry in value.get('external_games') or []:
        if not isinstance(entry,dict):continue
        parsed=urlsplit(str(entry.get('url') or ''))
        match=re.fullmatch(r'/app/([0-9]{1,10})(?:/.*)?',parsed.path)
        if parsed.scheme=='https' and parsed.hostname=='store.steampowered.com' and not parsed.username and match:
            appid=int(match.group(1))
            if str(entry.get('uid'))==str(appid) and 0<appid<=2**32-1:steam.append(appid)
    return {**value,'igdb_id':identity,'igdb_url':url,'cover_url':image_url,
        'steam_app_ids':sorted(set(steam)),
        'questlog_discovery_url':'https://questlog.casual-heroes.com/discover/games/?q='+quote(name,safe='')}


def catalog(operation,params,*,identity=None,reference=None):
    if operation not in {'games','upcoming','detail','reference'}:s.fail('unsupported_discovery_operation',404)
    endpoint,body,limit,offset=query_spec(operation,params,identity=identity,reference=reference)
    cache_identity=json.dumps({'operation':operation,'params':params,'id':identity,'reference':reference,
        'day':int(time.time())//86400},sort_keys=True)
    key='igdb-discovery:'+hashlib.sha256(cache_identity.encode()).hexdigest()
    cached=cache.get(key)
    if cached is None:
        try:
            with _catalog_lock():rows=asyncio.run(_fetch(endpoint,body))
        except s.BuildAnalysisError:raise
        except Exception:s.fail('igdb_unavailable',503)
        cached={'rows':rows,'observed_at':int(time.time())}
        cache.set(key,cached,timeout=300)
    rows=cached['rows']
    if operation=='detail' and not rows:s.fail('game_not_found',404)
    results=rows[:limit] if operation=='reference' else [_record(row) for row in rows[:limit]]
    return {'schema':'questlog.game-discovery.v1','source':'igdb','operation':operation,
        'results':results,'has_more':len(rows)>limit,'next_offset':offset+limit if len(rows)>limit else None,
        'observed_at':cached['observed_at'],'maximum_cache_seconds':300,
        'coverage':'live_igdb_catalog_not_a_local_curated_subset',
        'upcoming_definition':'future first release; undated/TBA requires release=undated',
        'ownership_or_play_together_inferred':False,'persistent':False}
