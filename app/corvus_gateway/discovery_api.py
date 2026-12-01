"""Authenticated discovery ingress. No browser identity or arbitrary proxy."""
from django.http import JsonResponse
from django_ratelimit.core import is_ratelimited
from django.views.decorators.csrf import csrf_exempt

from .auth import corvus_read_required,CORVUS_READ_SCOPE,CORVUS_ALLOWED_SCOPES
from .build_analysis import BuildAnalysisError
from . import game_services as s


def descriptor(base):
    return {'schema':'questlog.discovery-capabilities.v1',
        'steamquest':{'method':'POST','url':base+'me/steamquest/pick/','owner_only':True,
            'accepts_account_selectors':False,'requires_linked_steam':True,
            'filters':['unplayed_only','exclude_app_ids','min_playtime_minutes','max_playtime_minutes'],
            'maximum_cache_seconds':60,'private_library_returned':False,'starts_game':False},
        'igdb':{'search_url':base+'discovery/games/','upcoming_url':base+'discovery/upcoming/',
            'detail_url_template':base+'discovery/games/{igdb_id}/',
            'references_url_template':base+'discovery/references/{kind}/',
            'source':'igdb','local_catalog_fallback':False,'maximum_page_size':50,
            'maximum_offset':100000,'maximum_cache_seconds':300,
            'reference_kinds':['genres','platforms','themes','game-modes','game-types','game-statuses','companies'],
            'filters':['q','match','platforms','genres','themes','game_modes','game_types','companies','release','sort','from','to'],
            'release_values':['all','upcoming','released','undated'],
            'match_values':['name','text'],'date_units':'Unix seconds UTC',
            'sort_values':['relevance','name','release_asc','release_desc','rating','hype'],
            'sorted_search':'Use match=text for explicit sorting; name search uses relevance.',
            'catalog_scope':'All IGDB game types/editions, not restricted to QuestLog featured games.'},
        'writes':False,'opens_browser_on_server':False,'maximum_requests_per_owner_per_minute':6}


def dispatch(request,operation,owner,*,identity=None,reference=None):
    if operation=='manifest':
        if request.GET:s.fail('unsupported_input_fields')
        return descriptor('/api/v1/corvus/')
    if operation=='pick':
        if request.GET:s.fail('unsupported_input_fields')
        if len(request.body)>8192:s.fail('request_too_large',413)
        from .steamquest import pick
        return pick(owner,s.parse_body(request))
    if any(len(request.GET.getlist(k))!=1 for k in request.GET):s.fail('duplicate_field')
    from .igdb_discovery import catalog
    return catalog(operation,request.GET.dict(),identity=identity,reference=reference)


@corvus_read_required
def endpoint(request,operation,identity=None,reference=None):
    from .auth import resolve_api_principal
    from app.lfg.lfg_api_auth import APIAuthError
    from .game_api import response
    try:
        if is_ratelimited(request=request,group='corvus.discovery',key=lambda _,r:str(r.corvus_principal.actor.id),
                rate='6/m',method=('GET','HEAD','POST'),increment=True):s.fail('rate_limited',429)
        result=dispatch(request,operation,request.corvus_principal.actor.id,identity=identity,reference=reference)
        if operation=='manifest':
            result['steamquest']['required_scope']=CORVUS_READ_SCOPE
            result['igdb']['required_scope']=CORVUS_READ_SCOPE
        final=resolve_api_principal(request,required_scope=CORVUS_READ_SCOPE)
        initial=request.corvus_principal
        if not final.is_token or not final.actor or final.actor.id!=initial.actor.id or final.client_key!=initial.client_key or not final.scopes<=CORVUS_ALLOWED_SCOPES:
            s.fail('authorization_changed',401)
        return response(result)
    except (BuildAnalysisError,APIAuthError) as exc:
        value=JsonResponse({'error':{'code':exc.code,'message':exc.message}},status=exc.status)
        if exc.status in (429,503):value['Retry-After']='60'
        return value
    except Exception:
        return JsonResponse({'error':{'code':'discovery_unavailable'}},status=503)


# Random selection is non-persistent POST, but uses read authority, never a
# calculate/write capability. Keep the existing GET-only read decorator intact.
from .auth import _corvus_required
@csrf_exempt
@_corvus_required(required_scope=CORVUS_READ_SCOPE,methods={'POST'})
def steam_pick(request):
    # Enter the same handler without invoking its independent GET-only ingress.
    return endpoint.__wrapped__(request,'pick')
