"""Fixed public utility sources with bounded I/O, cache and stale semantics.

No caller URL, credential, account selector, sync action or private-page proxy.
Live sources are not regulation evidence; response metadata says so explicitly.
"""
import hashlib
import json
import time
from urllib.parse import quote,urlsplit

import requests
from django.core.cache import cache
from sqlalchemy import text

from . import game_services as s

OPERATIONS={
    'elden_ring':('regulation',), 'err':('regulation',),
    'remnant_2':('systems','prisms'),
    'ffxiv':('world-status','news','market-worlds','market-search','market-prices',
             'housing-worlds','housing-plots','triad-cards','reference','job-guides','guide','hunt-reports'),
    'helldivers_2':('command-center','planets'),
}
INPUTS={
    'regulation':('domain',), 'systems':(), 'prisms':(),
    'job-guides':('job','page'), 'guide':('guide_id',), 'hunt-reports':('world','page'),
    'world-status':(), 'news':(), 'market-worlds':(),
    'market-search':('q',), 'market-prices':('world','item_id'),
    'housing-worlds':(), 'housing-plots':('world_id',),
    'triad-cards':('page',), 'reference':(), 'command-center':(), 'planets':(),
}


def _fetch(url,params=None,*,json_data=True):
    # All callers below construct URLs from fixed literals + validated IDs or
    # registered world names; never accept a URL from an input or upstream body.
    parsed=urlsplit(url)
    if parsed.scheme!='https' or parsed.hostname not in {'na.finalfantasyxiv.com','api.ffxivteamcraft.com','universalis.app','xivapi.com'} or parsed.port not in {None,443} or parsed.username or parsed.password or parsed.query or parsed.fragment:
        s.fail('upstream_destination_forbidden',503)
    with requests.get(url,params=params,timeout=(2,5),allow_redirects=False,
            stream=True,headers={'User-Agent':'QuestLog-game-data/1.0'}) as response:
        if response.status_code!=200:s.fail('upstream_unavailable',503)
        size=0;chunks=[];deadline=time.monotonic()+8
        for chunk in response.iter_content(32768):
            size+=len(chunk)
            if size>2*1024*1024 or time.monotonic()>deadline:s.fail('upstream_limit',503)
            chunks.append(chunk)
        data=b''.join(chunks)
    return json.loads(data) if json_data else data


def _cached(key,loader):
    key='game-utility:'+hashlib.sha256(key.encode()).hexdigest()
    previous=cache.get(key)
    now=int(time.time())
    if previous and now-previous['observed_at']<60:return {**previous,'stale':False}
    lock=key+':lock'
    if not cache.add(lock,True,timeout=20):
        if previous:return {**previous,'stale':True}
        s.fail('utility_busy',429)
    try:
        data=loader()
        value={'data':data,'observed_at':now}
        cache.set(key,value,timeout=3600)
        return {**value,'stale':False}
    except Exception:
        if previous:return {**previous,'stale':True}
        s.fail('upstream_unavailable',503)
    finally:cache.delete(lock)


def _ffxiv(operation,params):
    from app.ffxiv.views_ffxiv_marketboard import DATA_CENTERS,ALL_WORLDS,ALL_DCS
    if operation=='market-worlds':return {'data':DATA_CENTERS,'stale':False,'source':'QuestLog world registry'}
    if operation in {'job-guides','guide','hunt-reports'}:
        from app.db import get_db_session
        page=_int_query(params,'page',1,40000,default='1')
        bindings={'limit':26,'offset':(page-1)*25}
        if operation in {'job-guides','guide'}:
            where='g.is_published=1 AND g.is_hidden=0'
            job=params.get('job','')
            if job:
                from app.ffxiv.views_ffxiv_guides import _job_is_available
                if not _job_is_available(job):s.fail('unknown_job',404)
                where+=' AND g.job_key=:job';bindings['job']=job
            columns='g.id,g.job_key,g.title,g.slug,g.summary,g.tags,g.patch_version,g.updated_at'
            if operation=='guide':
                where+=' AND g.id=:id';bindings['id']=_int_query(params,'guide_id',1,2**31-1)
                columns+=',g.blocks'
            sql=f'SELECT {columns} FROM web_ffxiv_guides g JOIN web_users u ON u.id=g.author_id '
            sql+=f'WHERE {where} AND COALESCE(u.is_banned,0)=0 AND COALESCE(u.is_disabled,0)=0 ORDER BY g.id DESC LIMIT :limit OFFSET :offset'
        else:
            world=params.get('world','')
            if world and world not in ALL_WORLDS:s.fail('invalid_world')
            sql='SELECT hunt_key,world,dc,event_type,reported_at,notes FROM web_ffxiv_hunt_reports'
            if world:sql+=' WHERE world=:world';bindings['world']=world
            sql+=' ORDER BY reported_at DESC,id DESC LIMIT :limit OFFSET :offset'
        with get_db_session() as db:rows=db.execute(text(sql),bindings).mappings().all()
        values=[dict(row) for row in rows[:25]]
        for row in values:
            for field in ('tags','blocks'):
                raw=row.get(field)
                if isinstance(raw,str):
                    if len(raw.encode())>2*1024*1024:s.fail('source_record_too_large',413)
                    try:row[field]=json.loads(raw)
                    except ValueError:row[field]={'status':'invalid_legacy_content'}
            if 'slug' in row:row['database_url']='https://questlog.casual-heroes.com/ffxiv/tools/job-guides/guide/'+quote(row['slug'],safe='')+'/'
        if operation=='guide':
            if not values:s.fail('record_not_found',404)
            data=values[0]
        else:data={'results':values,'page':page,'next_page':page+1 if len(rows)>25 else None}
        return {'data':data,'stale':False,'source':'QuestLog published community content',
                'status':'reported_not_confirmed_spawn' if operation=='hunt-reports' else 'community_guide_not_regulation'}
    if operation.startswith('housing-'):
        from app.db import get_db_session
        if operation=='housing-worlds':
            sql='SELECT payload_json,cached_at FROM web_ffxiv_housing_worlds_cache WHERE id=1'
            bindings={}
        else:
            identity=_int_query(params,'world_id',1,1000000)
            sql='SELECT payload_json,cached_at FROM web_ffxiv_housing_cache WHERE world_id=:id'
            bindings={'id':identity}
        with get_db_session() as db:row=db.execute(text(sql),bindings).mappings().first()
        if not row:return {'data':None,'stale':True,'status':'never_synced','source':'QuestLog housing cache'}
        return {'data':json.loads(row['payload_json']),'observed_at':row['cached_at'],
                'stale':not row['cached_at'] or time.time()-row['cached_at']>3600,'source':'QuestLog housing cache'}
    if operation=='reference':
        from app.ffxiv.views_ffxiv_hunts import HUNT_MARKS,EVENT_KEY_MAP
        from app.ffxiv.views_ffxiv_deepdungeon import DUNGEONS,JOBS
        from app.ffxiv.views_ffxiv_fieldops import ZONES
        from app.ffxiv.views_ffxiv_triad import CARD_SOURCES
        from app.ffxiv.views_ffxiv_guides import JOBS as JOB_GUIDES
        return {'data':{'hunt_marks':HUNT_MARKS,'hunt_events':EVENT_KEY_MAP,
            'deep_dungeons':DUNGEONS,'jobs':JOBS,'field_operations':ZONES,
            'triad_sources':CARD_SOURCES,'job_guides':JOB_GUIDES},'stale':False,'source':'QuestLog reference definitions'}
    if operation=='world-status':
        def load():
            from bs4 import BeautifulSoup
            from app.ffxiv.views_landing import _WORLD_TO_DC,_DC_REGIONS
            soup=BeautifulSoup(_fetch('https://na.finalfantasyxiv.com/lodestone/worldstatus/',json_data=False),'html.parser')
            worlds=[]
            for item in soup.select('.world-list__item'):
                name=item.select_one('.world-list__world_name p')
                if not name:continue
                name=name.get_text(strip=True)
                category=item.select_one('.world-list__world_category p')
                icon=item.select_one('.world-list__status_icon i')
                tooltip=(icon.get('data-tooltip','') if icon else '').strip().lower()
                dc=_WORLD_TO_DC.get(name)
                worlds.append({'name':name,'category':category.get_text(strip=True) if category else None,
                    'datacenter':dc,'region':_DC_REGIONS.get(dc),
                    'activity':'online' if 'online' in tooltip else 'offline' if 'offline' in tooltip else 'unknown'})
            if not worlds:s.fail('upstream_unavailable',503)
            return worlds
    elif operation=='news':
        def load():
            import feedparser
            result=feedparser.parse(_fetch('https://na.finalfantasyxiv.com/lodestone/news/news.xml',json_data=False))
            if not result.entries:s.fail('upstream_unavailable',503)
            return [{'title':r.get('title',''),'url':r.get('link',''),
                     'date':r.get('published',r.get('updated',''))} for r in result.entries[:20]]
    elif operation=='market-search':
        query=params.get('q','').strip()
        if not 2<=len(query)<=100:s.fail('invalid_query')
        def load():return _fetch('https://api.ffxivteamcraft.com/search',{'query':query,'type':'Item','language':'en'})
    elif operation=='market-prices':
        world=params.get('world','')
        if world not in ALL_WORLDS|ALL_DCS:s.fail('invalid_world')
        item=_int_query(params,'item_id',1,10000000)
        def load():return _fetch('https://universalis.app/api/v2/'+quote(world,safe='')+'/'+str(item),{'listings':20,'entries':10})
    elif operation=='triad-cards':
        page=_int_query(params,'page',1,20,default='1')
        def load():return _fetch('https://xivapi.com/TripleTriadCard',{'limit':50,'page':page,'columns':'ID,Name,TripleTriadCardRarity.Stars'})
    else:s.fail('unsupported_utility',422)
    return {**_cached(operation+json.dumps(params,sort_keys=True),load),'source':'fixed public game-service upstream'}


def _int_query(params,key,low,high,default=''):
    raw=params.get(key,default)
    if not isinstance(raw,str) or not raw.isascii() or not raw.isdecimal() or len(raw)>10:s.fail('invalid_integer')
    return s.integer(int(raw),low,high)


def read(game,operation,query):
    if operation not in OPERATIONS.get(game,()):s.fail('unsupported_utility',422)
    if set(query)-set(INPUTS[operation])-{'field','limit','offset'}:s.fail('unsupported_input_fields')
    field=query.get('field','')
    s.field_parts(field)
    limit=_int_query(query,'limit',1,50,default='25')
    offset=_int_query(query,'offset',0,1000000,default='0')
    params={key:query[key] for key in INPUTS[operation] if key in query}
    if any(not isinstance(v,str) or len(v)>100 for v in params.values()):s.fail('invalid_query')
    if game in {'elden_ring','err'}:
        from .err_deep import ERR_REGULATION_DOMAINS,err_release_identity
        from app.questlog_web.soulslike_database_release import _err_builder_regulation,_vanilla_builder_regulation
        domain=params.get('domain','')
        if domain not in ERR_REGULATION_DOMAINS:s.fail('unsupported_regulation_domain',404)
        regulation=(_err_builder_regulation if game=='err' else _vanilla_builder_regulation)()
        key=ERR_REGULATION_DOMAINS[domain]
        if key not in regulation:s.fail('regulation_domain_unavailable',422)
        value={'data':regulation[key],'stale':False,'source':'isolated active '+game+' decoded builder release',
               'release':err_release_identity(regulation) if game=='err' else {
                   key:regulation.get(key) for key in ('game','regulation_version','regulation_sha256')}}
    elif game=='remnant_2':
        from app.remnant_2.views import api_r2_systems,api_r2_prisms
        from django.http import HttpRequest
        # Both fixed handlers expose only installed reference files. Never a
        # caller route, cookie, account selector or saved-build lookup.
        request=HttpRequest();request.method='GET'
        if operation=='systems':request.GET['include']='affix-pools'
        value={'data':json.loads((api_r2_systems if operation=='systems' else api_r2_prisms)(request).content),
               'stale':False,'source':'QuestLog pinned Remnant II systems'}
    elif game=='ffxiv':value=_ffxiv(operation,params)
    else:
        from app.helldivers_2.service import command_center_status,planetary_database_status
        data,stale=(command_center_status if operation=='command-center' else planetary_database_status)()
        value={'data':data,'stale':bool(stale),'source':'QuestLog shared Galactic snapshot',
               'status':'stale_or_unavailable' if stale else 'available'}
    data=value.pop('data')
    # Page even nested utility collections. No hidden truncation and no giant
    # all-world/feed response handed to the model by default.
    projected=s.slice_data(data,field=field,limit=limit,offset=offset)
    return {'schema':'questlog.game-utility.v1','game':game,'operation':operation,
            'evidence_kind':'decoded_regulation' if operation=='regulation' else 'public_live_or_reference',
            'minimum_poll_seconds':60,**value,**projected}
