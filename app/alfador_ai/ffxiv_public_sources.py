"""Bounded public XIV sources. No game process, linking, sync or user credentials.

Fixed destinations only. Public profiles are published snapshots, not observations
of a logged-in character. Provider/markup failures are never empty success.
"""
import hashlib,json,re,time,unicodedata
from urllib.parse import quote
import requests
from bs4 import BeautifulSoup
from django.core.cache import cache
from .protocol import Denied

LODESTONE='https://na.finalfantasyxiv.com/lodestone'
XIVAPI='https://v2.xivapi.com/api'
KINDS={'item':'Item','action':'Action','quest':'Quest','job':'ClassJob',
       'recipe':'Recipe','npc':'ENpcResident','area':'TerritoryType','gathering':'GatheringItem'}
NAME_FIELDS={'npc':'Singular','area':'PlaceName.Name','recipe':'ItemResult.Name','gathering':'Item.Name'}
MAX_BODY=384*1024

def _text(value,maximum=80,minimum=2):
    if (type(value) is not str or not minimum<=len(value.strip())<=maximum
            or any(unicodedata.category(c).startswith('C') or c in '<>' for c in value)):
        raise Denied('invalid_public_query')
    return unicodedata.normalize('NFC',value.strip())

def _identifier(value):
    if type(value) is not str or not re.fullmatch(r'[1-9][0-9]{0,11}',value):
        raise Denied('invalid_public_record_id')
    return value

def _fetch(url,params=None,*,html=False):
    # url is constructed only below, never accepted as an operation argument.
    with requests.Session() as session:
        session.trust_env=False
        try:
            with session.get(url,params=params,headers={'Accept':'text/html' if html else 'application/json',
                    'User-Agent':'QuestLog-public-reference/1.0'},timeout=(2,6),stream=True,allow_redirects=False) as response:
                if response.status_code==404:raise Denied('public_record_not_found',404)
                if response.status_code==429:raise Denied('public_source_rate_limited',429)
                if response.status_code in (401,403):raise Denied('public_source_access_unavailable',503)
                if response.status_code!=200:raise Denied('public_source_unavailable',503)
                content_type=response.headers.get('Content-Type','').split(';')[0].lower()
                if html and content_type!='text/html' or not html and content_type!='application/json':
                    raise Denied('public_source_contract_mismatch',503)
                chunks=[];size=0;deadline=time.monotonic()+7
                for chunk in response.iter_content(16384):
                    size+=len(chunk)
                    if size>MAX_BODY or time.monotonic()>deadline:raise Denied('public_source_response_limit',503)
                    chunks.append(chunk)
                raw=b''.join(chunks)
        except requests.RequestException:raise Denied('public_source_unavailable',503) from None
    if html:return BeautifulSoup(raw,'html.parser')
    try:value=json.loads(raw)
    except (ValueError,UnicodeError):raise Denied('public_source_contract_mismatch',503) from None
    if type(value) is not dict:raise Denied('public_source_contract_mismatch',503)
    return value

def _cached(key,load,*,ttl=60):
    key='ffxiv-public:'+hashlib.sha256(key.encode()).hexdigest()
    value=cache.get(key)
    if value is not None:return {**value,'cache_hit':True}
    lock=key+':lock'
    if not cache.add(lock,True,timeout=12):raise Denied('public_source_busy',429)
    try:
        value=load();value={**value,'fetched_at':int(time.time()),'cache_ttl_seconds':ttl,'cache_hit':False}
        cache.set(key,value,timeout=ttl);return value
    finally:cache.delete(lock)
    # No stale success fallback after a profile becomes private/unavailable.

def _label(node,selector,maximum=180):
    item=node.select_one(selector)
    if item is None:return None
    text=' '.join(item.get_text(' ',strip=True).split())
    return text[:maximum] or None

def character_search(name,world=None):
    name=_text(name,64)
    if world is not None:
        world=_text(world,64)
        from app.ffxiv.views_ffxiv_marketboard import ALL_WORLDS
        if world not in ALL_WORLDS:raise Denied('unknown_public_world')
    def load():
        params={'q':name}
        if world:params['worldname']=world
        soup=_fetch(LODESTONE+'/character/',params,html=True)
        # Require the actual search document, not a challenge/error page with HTTP 200.
        if not (soup.select_one('form[action*="/lodestone/character"]')
                or soup.select_one('.ldst__window .entry')
                or soup.select_one('.entry__name')):
            raise Denied('public_source_contract_mismatch',503)
        rows=[]
        for entry in soup.select('.entry')[:10]:
            link=entry.select_one('a.entry__link');label=_label(entry,'.entry__name')
            match=re.fullmatch(r'(?:https://na\.finalfantasyxiv\.com)?/lodestone/character/([1-9][0-9]{0,11})/',link.get('href','')) if link else None
            if label and match:rows.append({'lodestone_id':match.group(1),'name':label,'world':_label(entry,'.entry__world')})
        return {'source':'The Lodestone public character search','results':rows,
                'complete':False,'coverage':'first_public_search_page_at_most_10_matches',
                'observed_live':False,'private_data_accessed':False}
    return _cached('character-search:'+json.dumps([name,world]),load)

def character_profile(lodestone_id,section='profile'):
    lodestone_id=_identifier(lodestone_id)
    if section not in {'profile','jobs'}:raise Denied('invalid_public_profile_section')
    def load():
        path='/character/'+lodestone_id+('/class_job/' if section=='jobs' else '/')
        soup=_fetch(LODESTONE+path,html=True)
        name=_label(soup,'.frame__chara__name')
        if not name:raise Denied('public_profile_unavailable',503)
        result={'source':'The Lodestone public character '+section,'lodestone_id':lodestone_id,
                'name':name,'world':_label(soup,'.frame__chara__world'),
                'observed_live':False,'private_data_accessed':False,'complete':False,
                'source_updated_at':None,'freshness':'published_profile_snapshot_not_live_game_state'}
        if section=='profile':
            icon=soup.select_one('.character__class__data .character__class_icon img')
            result.update(title=_label(soup,'.frame__chara__title'),
                free_company=_label(soup,'.character__freecompany__name h4'),
                published_job=icon.get('alt')[:100] if icon and icon.get('alt') else None,
                published_level=_label(soup,'.character__class__data p',20),
                coverage='public_profile_identity_title_world_free_company_and_published_job_when_supplied')
        else:
            rows=[]
            for row in soup.select('.character__job li')[:60]:
                job=_label(row,'.character__job__name',100)
                level=_label(row,'.character__job__level',12)
                if job and level and level.isdecimal():rows.append({'job':str(job)[:100],'level':int(level)})
            if not rows:raise Denied('public_profile_jobs_unavailable',503)
            result.update(jobs=rows,coverage='published_class_job_levels_only')
        return result
    return _cached('character:'+lodestone_id+':'+section,load)

def game_search(kind,query,limit=5):
    if kind not in KINDS:raise Denied('unsupported_public_kind')
    query=_text(query)
    if type(limit) is not int or not 1<=limit<=10:raise Denied('invalid_public_limit')
    literal=query.replace('\\','\\\\').replace('"','\\"')
    def load():
        field=NAME_FIELDS.get(kind,'Name')
        data=_fetch(XIVAPI+'/search',{'sheets':KINDS[kind],'query':field+'~"'+literal+'"','fields':field,'limit':str(limit),'language':'en'})
        if type(data.get('results')) is not list:raise Denied('public_source_contract_mismatch',503)
        rows=[]
        for row in data['results'][:limit]:
            if type(row) is not dict or type(row.get('row_id')) is not int or type(row.get('fields')) is not dict:raise Denied('public_source_contract_mismatch',503)
            if row.get('sheet')!=KINDS[kind]:raise Denied('public_source_contract_mismatch',503)
            fields=row['fields']; parts=field.split('.')
            for part in parts[:-1]:
                reference=fields.get(part)
                if type(reference) is not dict or type(reference.get('fields')) is not dict:raise Denied('public_source_contract_mismatch',503)
                fields=reference['fields']
            name=fields.get(parts[-1])
            if type(name) is not str or not name.strip():raise Denied('public_source_contract_mismatch',503)
            rows.append({'kind':kind,'row_id':row['row_id'],'name':name[:180]})
        return {'source':'XIVAPI v2 public game sheets','kind':kind,'results':rows,
                'complete':False,'coverage':'bounded_name_search','observed_live':False,
                'version':data.get('version'),'schema_version':data.get('schema'),'language':'en'}
    return _cached('game-search:'+json.dumps([kind,query,limit]),load,ttl=300)

def game_record(kind,row_id,fields=None):
    if kind not in KINDS or type(row_id) is not int or not 1<=row_id<=4294967295:raise Denied('invalid_public_record_id')
    if fields is not None:
        if (type(fields) is not list or not 1<=len(fields)<=8 or len(set(str(f) for f in fields))!=len(fields)
                or any(type(f) is not str or len(f)>120 or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\[\])?(?:\.[A-Za-z][A-Za-z0-9_]*(?:\[\])?){0,4}',f) for f in fields)):
            raise Denied('invalid_public_fields')
    # Quest relationships form a large graph. Start with a small useful identity
    # projection; the caller may request up to eight exact provider field paths.
    projection=fields if fields is not None else (['Name','JournalGenre.Name'] if kind=='quest' else None)
    def load():
        params={'language':'en'}
        if projection is not None:params['fields']=','.join(projection)
        data=_fetch(XIVAPI+'/sheet/'+KINDS[kind]+'/'+str(row_id),params)
        if data.get('row_id')!=row_id or type(data.get('fields')) is not dict:raise Denied('public_source_contract_mismatch',503)
        return {'source':'XIVAPI v2 public game sheet','kind':kind,'row_id':row_id,
                'fields':data['fields'],'transient':data.get('transient'),
                'version':data.get('version'),'schema_version':data.get('schema'),'language':'en',
                'complete':False,'coverage':'explicit_field_projection' if projection is not None else 'one_provider_row_with_provider_reference_expansion_limits',
                'requested_fields':projection,'omissions':'Unreturned fields and relationships are not verified.',
                'observed_live':False,'personal_progress':None}
    return _cached('game-record:'+kind+':'+str(row_id)+':'+json.dumps(projection),load,ttl=300)
