"""Independent AI public-info lane. Never authorizes private-resource access."""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
from uuid import UUID

from jsonschema import Draft202012Validator
from sqlalchemy import text

from app.alfador_tracker.database import session
from app.alfador_ai import research_policy, service
from app.alfador_ai.protocol import Denied
from .public_game_cache import cache
logger=logging.getLogger('questlog.public_game_info')
CURRENT_REQUEST_ID=ContextVar('public_info_request_id',default='none')

ROOT='/api/v1/alfador-ai/game-info/'
CONFIG=Path('/etc/questlog-public-game-info.json')
CONTRACT=Path(__file__).with_name('public_game_info.openapi.json')
SEMANTIC_CONTRACT=Path(__file__).with_name('public_game_semantic.openapi.json')
AWARDS=Path(__file__).with_name('public_game_awards.json')
OPERATIONS=('catalog_search','catalog_details','release_calendar','catalog_references','steam_news','steam_reviews','game_awards')
SEMANTIC_OPERATION='catalog_semantic_search'
MAX_INPUT=16384;MAX_OUTPUT=131072
DEFAULT_TTLS={'catalog_search':21600,'catalog_details':21600,'release_calendar':21600,
    'catalog_references':21600,'steam_news':1800,'steam_reviews':21600,'game_awards':21600}
PROVIDERS={'igdb_mcp','igdb','steam_store','steam_api'}
REASONS={'upstream_timeout','upstream_connection','upstream_http','upstream_rate_limit',
    'invalid_response','mapping_unavailable','worker_failure','local_capacity','worker_timeout','provider_cooldown'}


def failure(code,status,*,provider=None,reason='invalid_response',retry=30,upstream_status=None):
    error=Denied(code,status)
    error.provider=provider if provider in PROVIDERS else 'unknown'
    error.reason=reason if reason in REASONS else 'invalid_response'
    error.retry_after=max(1,min(3600,retry)) if type(retry) is int else 30
    error.upstream_status=upstream_status if type(upstream_status) is int and 100<=upstream_status<=599 else None
    return error


def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def configuration():
    """Operator-controlled gate; ordinary environment variables cannot enable it."""
    if not CONFIG.exists():return {'enabled':False,'owner_ids':[],'cache_seconds':dict(DEFAULT_TTLS)}
    for path in (CONFIG,*CONFIG.parents):
        info=path.lstat()
        if path.is_symlink() or info.st_uid!=0 or info.st_mode & 0o022:raise Denied('not_enabled',403)
    if not stat.S_ISREG(CONFIG.stat().st_mode) or CONFIG.stat().st_size>8192:raise Denied('not_enabled',403)
    value=json.loads(CONFIG.read_bytes())
    required={'enabled','owner_ids','consent_purpose_approved','shared_budget_verified','cache_seconds','refresh_enabled','watchlist'}
    if not isinstance(value,dict) or set(value)-{'semantic_search_enabled'}!=required:raise Denied('not_enabled',403)
    if type(value.get('semantic_search_enabled',False)) is not bool:raise Denied('not_enabled',403)
    if (type(value['enabled']) is not bool or not isinstance(value['owner_ids'],list) or not 1<=len(value['owner_ids'])<=100
        or any(type(x) is not int or x<=0 for x in value['owner_ids'])
        or any(type(value[k]) is not bool for k in ('consent_purpose_approved','shared_budget_verified','refresh_enabled'))
        or not isinstance(value['cache_seconds'],dict) or set(value['cache_seconds'])!=set(OPERATIONS)
        or any(type(x) is not int or not 60<=x<=21600 for x in value['cache_seconds'].values())):raise Denied('not_enabled',403)
    value['enabled']=value['enabled'] and value['consent_purpose_approved'] and value['shared_budget_verified']
    if not isinstance(value['watchlist'],list) or len(value['watchlist'])>20:raise Denied('not_enabled',403)
    for item in value['watchlist']:
        validate_request(item)
        if item['operation']==SEMANTIC_OPERATION:raise Denied('not_enabled',403)
    value['cache_seconds'][SEMANTIC_OPERATION]=1800
    return value


def specification(*, include_semantic=False):
    document=json.loads(CONTRACT.read_bytes())
    if include_semantic:
        schemas=document['components']['schemas']
        extension=json.loads(SEMANTIC_CONTRACT.read_bytes())
        for name in ('PublicGameRequest','PublicGameResult'):
            schemas[name]['oneOf'].append(extension[name])
    return document


def validate_request(request):
    semantic=isinstance(request,dict) and request.get('operation')==SEMANTIC_OPERATION
    schemas=specification(include_semantic=semantic)['components']['schemas']
    validator=Draft202012Validator({**schemas['PublicGameRequest'],'components':{'schemas':schemas}})
    if not validator.is_valid(request) or len(canonical(request))>MAX_INPUT:raise Denied('invalid_request',400)
    try:
        if str(UUID(request['request_key']))!=request['request_key']:raise ValueError()
    except (ValueError,TypeError):raise Denied('invalid_request',400) from None
    args=request['arguments']
    if args.get('release_from',-2208988800)>args.get('release_to',4102444800):raise Denied('invalid_request',400)
    if 'query' in args and (len(args['query'].strip())<2 or re.search(r'[\x00-\x1f\x7f]',args['query'])):raise Denied('invalid_request',400)
    for name in ('genre_ids','platform_ids','region_ids'):
        if name in args and (len(args[name])!=len(set(args[name])) or any(type(v) is not int for v in args[name])):raise Denied('invalid_request',400)
    for name,value in args.items():
        if name not in ('refresh','official_only') and isinstance(value,(float,bool)):raise Denied('invalid_request',400)
    return request


def authorize(db,authorization,now):
    owner,receipt=research_policy.authorize(db,authorization,now)
    config=configuration()
    if not config['enabled'] or owner not in config['owner_ids']:raise Denied('not_enabled',403)
    return owner,receipt,config


@contextmanager
def provider_slot():
    """Dedicated capacity; never consumes introspection/activity/native workers."""
    from app.db import get_engine
    with get_engine().connect() as db:
        selected=None
        for n in range(2):
            name='ql:public-game-info:slot:'+str(n)
            if db.execute(text('SELECT GET_LOCK(:name,0)'),{'name':name}).scalar()==1:selected=name;break
        if selected is None:raise failure('rate_limited',429,reason='local_capacity',retry=2)
        try:yield
        finally:
            try:
                if db.execute(text('SELECT RELEASE_LOCK(:name)'),{'name':selected}).scalar()!=1:db.invalidate()
            except Exception:db.invalidate();raise


def fetch(operation,args):
    from app.utils.igdb import _client
    from .provider_budget import admission,Busy
    config={'client_id':_client.client_id,'client_secret':_client.client_secret}
    if operation==SEMANTIC_OPERATION:
        config.update(mcp_client_id=os.getenv('IGDB_MCP_CLIENT_ID'),mcp_client_secret=os.getenv('IGDB_MCP_SECRET'))
    # Calendar uses two IGDB queries; reserve both before bounded child I/O.
    # The file admission already covers website and Corvus IGDB I/O. Nesting
    # Corvus' non-waiting one-second discovery cooldown rejected normal tool bursts.
    with provider_slot():
        try:
            with admission(2 if operation=='release_calendar' else 1):
                result=subprocess.run([sys.executable,'-I','-B',str(Path(__file__).with_name('public_game_provider.py'))],
                    input=canonical({'operation':operation,'arguments':args,'config':config}),stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,timeout=8,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},check=False)
        except Busy:
            raise failure('rate_limited',429,reason='local_capacity',retry=2) from None
        except subprocess.TimeoutExpired:raise failure('provider_unavailable',503,reason='worker_timeout') from None
        except OSError:raise failure('provider_unavailable',503,reason='worker_failure') from None
    if result.returncode or len(result.stdout)>MAX_OUTPUT:raise Denied('provider_unavailable',503)
    try:value=json.loads(result.stdout)
    except (ValueError,UnicodeError):raise Denied('provider_unavailable',503) from None
    if not isinstance(value,dict):raise Denied('provider_unavailable',503)
    warnings=value.pop('warnings',[])
    if not isinstance(warnings,list) or len(warnings)>1:raise Denied('provider_unavailable',503)
    for warning in warnings:
        if not isinstance(warning,dict):raise Denied('provider_unavailable',503)
        safe=failure('provider_unavailable',503,provider=warning.get('provider'),reason=warning.get('reason'),upstream_status=warning.get('upstream_status'))
        logger.warning('public_info_partial request_id=%s operation=%s provider=%s reason=%s upstream_status=%s',
            CURRENT_REQUEST_ID.get(),operation,safe.provider,safe.reason,safe.upstream_status)
    if 'error' in value:
        code=value['error'] if value['error'] in ('provider_unconfigured','provider_unavailable','mapping_unavailable','rate_limited') else 'provider_unavailable'
        delay=value.get('retry_after',30)
        error=failure(code,429 if code=='rate_limited' else 503,provider=value.get('provider'),
            reason=value.get('reason'),retry=delay,upstream_status=value.get('upstream_status'))
        # Only actual provider throttling/server failures cool down that provider.
        # Mapping, configuration, malformed data and local contention are not outages.
        if error.provider in PROVIDERS and (error.upstream_status==429 or
                error.upstream_status is not None and error.upstream_status>=500):
            cache.set('public-game-info:cooldown:'+error.provider,int(time.time())+error.retry_after,timeout=error.retry_after)
        raise error
    if set(value)!={'data','fetched_at','partial'} or type(value['fetched_at']) is not int or type(value['partial']) is not bool:raise Denied('provider_unavailable',503)
    return value


def awards(args,now):
    document=json.loads(AWARDS.read_bytes())
    rows=[r for r in document['records'] if r['igdb_id']==args['igdb_id'] and ('year' not in args or r['year']==args['year'])]
    value={'igdb_id':args['igdb_id'],'organizer':'the_game_awards','status':'verified_records' if rows else 'no_verified_records',
        'awards':[{k:v for k,v in r.items() if k!='igdb_id'} for r in rows[:25]],
        'coverage_years':document['coverage_years'],'index_updated_at':document['updated_at'],
        'coverage_note':'Curated verified records only. Missing records do not prove that a game has never won or been nominated.'}
    return {'data':value,'fetched_at':document['updated_at'],'partial':True}


def provider_read(operation,args,ttls,now):
    query={k:v for k,v in args.items() if k!='refresh'}
    key='public-game-info:v1:'+digest({'operation':operation,'arguments':query})
    cached=cache.get(key)
    if cached and (not args.get('refresh') or now-cached['fetched_at']<30) and now<cached['fetched_at']+ttls[operation]:return cached
    # No per-actor state/request/receipt is stored in this shared public cache.
    dependencies=() if operation=='game_awards' else ('igdb','steam_api') if operation in ('steam_news','steam_reviews') else ('igdb',)
    if operation==SEMANTIC_OPERATION:dependencies=('igdb_mcp','igdb')
    for provider in dependencies:
        cooldown=cache.get('public-game-info:cooldown:'+provider)
        if type(cooldown) is int and cooldown>now:
            if cached and 0<=now-cached['fetched_at']<=86400:return cached
            raise failure('rate_limited',429,provider=provider,reason='provider_cooldown',retry=cooldown-now)
    try:value=awards(query,now) if operation=='game_awards' else fetch(operation,query)
    except Denied:
        if cached and now-cached['fetched_at']<=86400:return cached
        raise
    if value['fetched_at']>now+5:raise Denied('provider_unavailable',503)
    cache.set(key,value,timeout=86400)
    return value


def execute(authorization,request,request_id=None):
    validate_request(request);now=int(time.time())
    operation=request['operation']
    with session() as db:
        owner,initial,config=authorize(db,authorization,now)
        if operation==SEMANTIC_OPERATION and not config.get('semantic_search_enabled'):raise Denied('not_enabled',403)
        service.rate(db,'public-info-owner:'+str(owner),6,now)
        service.rate(db,'public-info-grant:'+initial['grant_id'],6,now)
    started=time.monotonic()
    marker=CURRENT_REQUEST_ID.set(request_id if isinstance(request_id,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}',request_id) else 'none')
    try:value=provider_read(request['operation'],request['arguments'],config['cache_seconds'],now)
    finally:CURRENT_REQUEST_ID.reset(marker)
    if time.monotonic()-started>9:raise Denied('provider_unavailable',503)
    with session() as db:
        now=int(time.time());final_owner,final,current_config=authorize(db,authorization,now)
        if final_owner!=owner or final!=initial:raise Denied('invalid_token',401)
        if operation==SEMANTIC_OPERATION and not current_config.get('semantic_search_enabled'):raise Denied('not_enabled',403)
        service.audit(db,'public_game_info_read',owner=owner,grant=final['grant_id'],now=now,request_id=request_id)
    fetched=value['fetched_at']
    fresh_until=fetched+min(config['cache_seconds'][operation],current_config['cache_seconds'][operation])
    source='steam_news' if operation=='steam_news' else 'steam_reviews' if operation=='steam_reviews' else 'official_awards' if operation=='game_awards' else 'igdb'
    if operation==SEMANTIC_OPERATION:source='igdb_mcp'
    result={'schema':'questlog.alfador-ai.public-game-info.v1','request_key':request['request_key'],'request_digest':digest(request),
        **{k:final[k] for k in ('subject_id','grant_id','device_id','consent_version')},'token_expires_at':final['expires_at'],
        'source':source,'freshness':'fresh' if now<fresh_until else 'stale','fetched_at':fetched,'checked_at':now,
        'fresh_until':fresh_until,'coverage':'partial' if value['partial'] else 'bounded','untrusted_data':True,
        'operation':operation,'data':value['data']}
    if len(canonical(result))>MAX_OUTPUT:raise Denied('response_too_large',413)
    schemas=specification(include_semantic=operation==SEMANTIC_OPERATION)['components']['schemas']
    if not Draft202012Validator({**schemas['PublicGameResult'],'components':{'schemas':schemas}}).is_valid(result):raise Denied('provider_unavailable',503)
    return result


def descriptor():
    config=configuration()
    enabled=config['enabled']
    if enabled:
        try:
            with session() as db:enabled=bool(research_policy.enabled(db))
        except Exception:enabled=False
    return {'schema':'questlog.alfador-ai.public-game-info-manifest.v1','version':'1.0.0-candidate',
        'implemented':True,'enabled':enabled,'execute_url':ROOT+'execute/',
        'manifest_url':ROOT+'manifest/','openapi_url':ROOT+'openapi/','operations':list(OPERATIONS),
        'consent_version':'alfador-ai-connect-v3','required_scopes':['ai:conversation','ai:research'],
        'private_data':False,'selected_resource_required':False,'calculation_game_allowlist_applies':False,
        'maximum_input_bytes':MAX_INPUT,'maximum_output_bytes':MAX_OUTPUT,'owner_requests_per_minute':6,
        'provider_slots':2,'provider_deadline_seconds':8,'existing_grants_elevated':False,
        'diagnostics_revision':'2026-11-13-provider-isolation-v1',
        'live_acceptance':False,'ffxiv_enabled':False,'ffxiv_native_research_enabled':False,
        'public_catalog_scope':'all_provider_games_not_native_game_services'}
