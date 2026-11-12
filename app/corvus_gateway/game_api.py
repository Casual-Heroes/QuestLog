"""Fixed per-game Corvus routes; no expansion of the existing token scopes."""
import json
import logging

from django.http import JsonResponse
from django_ratelimit.core import is_ratelimited

from .auth import corvus_read_required, corvus_calculate_required, CORVUS_READ_SCOPE, CORVUS_CALCULATE_SCOPE
from .build_analysis import BuildAnalysisError
from app.lfg.lfg_api_auth import APIAuthError
from . import game_services as services

logger = logging.getLogger(__name__)


def response(result):
    value = JsonResponse(services.portable(result), json_dumps_params={'allow_nan': False})
    if len(value.content) > services.MAX_RESPONSE_BYTES:
        services.fail('response_too_large_reduce_page', 413)
    value['Cache-Control'] = 'private, no-store'
    value['Vary'] = 'Authorization'
    return value


def dispatch(request, game, operation, *, user, owner, base, category='', record_id='', identity=None):
    canonical = services.canonical_game(game)
    services.authorize_game(canonical, user)
    if operation.startswith('intelligence:'):
        from app.questlog_web.hub_access import effective_access_mode, hub_user_allowed
        if not hub_user_allowed(user, effective_access_mode('soulslike', 'intelligence')):
            services.fail('intelligence_access_denied', 403)
    if operation == 'manifest':
        if request.GET:
            services.fail('unsupported_input_fields')
        return services.manifest(canonical, base)
    if operation.startswith('contract:'):
        from .game_contracts import contract
        if request.GET:services.fail('unsupported_input_fields')
        return contract(canonical,operation.partition(':')[2])
    if operation.startswith('progress:'):
        from .owned_games import progress
        from app.db import get_db_session
        if set(request.GET)-{'limit','offset','field'} or any(len(request.GET.getlist(k))!=1 for k in request.GET):services.fail('unsupported_input_fields')
        try:limit,offset=int(request.GET.get('limit','25')),int(request.GET.get('offset','0'))
        except ValueError:services.fail('invalid_pagination')
        services.integer(limit,1,50);services.integer(offset,0,1000000)
        with get_db_session() as db:return progress(db,owner,canonical,identity,operation.partition(':')[2],limit=limit,offset=offset,field=request.GET.get('field',''))
    if operation.startswith('saved-calculate:'):
        from .owned_games import calculation_snapshot
        from app.db import get_db_session
        target=operation.partition(':')[2]
        if target not in services.CALCULATIONS[canonical] or target in {'compare','boss-compare','audit-compare','weapon','item','ocean-fishing'}:
            services.fail('unsupported_saved_calculation',422)
        payload=services.parse_body(request)
        services.exact(payload,{'options','projection'})
        with get_db_session() as db:snapshot,reference=calculation_snapshot(db,owner,canonical,identity)
        result=services.calculate(canonical,operation.partition(':')[2],{'snapshot':snapshot,**payload},owner)
        result['build_reference']=reference
        return result
    if operation.startswith('utility:'):
        from .game_utilities import read
        if any(len(request.GET.getlist(k))!=1 for k in request.GET):services.fail('duplicate_field')
        return read(canonical,operation.partition(':')[2],request.GET.dict())
    if operation.startswith(('owned:','owned-data:')):
        from .owned_games import page
        from app.db import get_db_session
        data_only=operation.startswith('owned-data:')
        if set(request.GET)-({'limit','offset','field'} if data_only else {'limit','offset'}) or any(len(request.GET.getlist(k))!=1 for k in request.GET):
            services.fail('unsupported_input_fields')
        try:limit,offset=int(request.GET.get('limit','25')),int(request.GET.get('offset','0'))
        except ValueError:services.fail('invalid_pagination')
        services.integer(limit,1,50);services.integer(offset,0,1000000)
        with get_db_session() as db:
            result=page(db,owner,canonical,operation.partition(':')[2],
                limit=1 if data_only else limit,offset=0 if data_only else offset,identity=identity)
        if data_only:
            record=result['results'][0]
            return {'schema':'questlog.owned-game-data.v1','game':canonical,'id':record['id'],
                'read_revision':record['read_revision'],**services.slice_data(record['data'],
                    field=request.GET.get('field',''),limit=limit,offset=offset)}
        return result
    if operation in {'records', 'search', 'domain', 'record', 'record-data'}:
        allowed = {'field', 'limit', 'offset'} if operation == 'record-data' else (
            {'q', 'category', 'limit', 'offset'} if not record_id else set())
        if set(request.GET) - allowed or any(len(request.GET.getlist(k)) != 1 for k in request.GET):
            services.fail('unsupported_input_fields')
        if category and request.GET.get('category'):
            services.fail('duplicate_category')
        query = request.GET.get('q', '')
        if len(query) > 100 or (operation == 'search' and len(query.strip()) < 2):
            services.fail('invalid_query')
        try:
            limit = int(request.GET.get('limit', '25'))
            offset = int(request.GET.get('offset', '0'))
        except ValueError:
            services.fail('invalid_pagination')
        if operation == 'record-data':
            return services.record_data(canonical, record_id,
                field=request.GET.get('field', ''), limit=services.integer(limit, 1, 50),
                offset=services.integer(offset, 0, 1000000))
        return services.records(canonical, category=category or request.GET.get('category', ''),
            query=query, limit=services.integer(limit, 1, 50),
            offset=services.integer(offset, 0, 1000000), record_id=record_id)
    if operation.startswith('calculate:'):
        return services.calculate(canonical, operation.partition(':')[2], services.parse_body(request), owner)
    if operation.startswith('intelligence:'):
        from .game_intelligence import analyze
        return analyze(canonical, operation.partition(':')[2], services.parse_body(request), owner)
    services.fail('unsupported_operation', 404)


def _handle(request, game, operation, **kwargs):
    try:
        expensive = operation.startswith(('calculate:', 'intelligence:','saved-calculate:'))
        network_utility=game=='ffxiv' and operation in {'utility:world-status','utility:news','utility:market-search','utility:market-prices','utility:triad-cards'}
        limited=expensive or network_utility
        if is_ratelimited(request=request, group='corvus.native-game.' + ('calculate' if expensive else 'utility' if network_utility else 'read'),
                key=lambda group, req: str(req.corvus_principal.actor.id) + ':' + str(req.corvus_principal.client_key),
                rate='12/m' if limited else '60/m', method=('POST',) if expensive else ('GET', 'HEAD'), increment=True):
            value = JsonResponse({'error': {'code': 'rate_limited'}}, status=429)
            value['Retry-After'] = '60'
            return value
        result = dispatch(request, game, operation,
            user=request.corvus_principal.actor, owner=request.corvus_principal.actor.id,
            base=f'/api/v1/corvus/games/{services.canonical_game(game)}/', **kwargs)
        # Recheck the real credential after bounded work, before returning any
        # data. Revocation or reassignment during a calculation must win.
        from .auth import resolve_api_principal,CORVUS_ALLOWED_SCOPES
        final=resolve_api_principal(request,required_scope=CORVUS_CALCULATE_SCOPE if expensive else CORVUS_READ_SCOPE)
        if not final.is_token or not final.actor or final.actor.id!=request.corvus_principal.actor.id or final.client_key!=request.corvus_principal.client_key or not final.scopes<=CORVUS_ALLOWED_SCOPES:
            services.fail('authorization_changed',401)
        if operation.startswith('saved-calculate:') and CORVUS_READ_SCOPE not in final.scopes:
            services.fail('authorization_changed',401)
        if operation == 'manifest':
            result['authentication'] = {'read_scope': CORVUS_READ_SCOPE, 'calculate_scope': CORVUS_CALCULATE_SCOPE,
                                        'credential_kind': 'owner_bound_corvus', 'actor_override': False}
            for descriptor in result['calculations']:
                descriptor['required_scope'] = CORVUS_CALCULATE_SCOPE
            result['intelligence']['required_scope'] = CORVUS_CALCULATE_SCOPE
        return response(result)
    except APIAuthError as exc:
        return JsonResponse({'error':{'code':exc.code,'message':exc.message}},status=exc.status)
    except BuildAnalysisError as exc:
        value=JsonResponse({'error': {'code': exc.code, 'message': exc.message}}, status=exc.status)
        if exc.status==429:value['Retry-After']='60'
        return value
    except (ValueError, TypeError):
        return JsonResponse({'error': {'code': 'invalid_calculation_input'}}, status=400)
    except Exception as exc:
        logger.warning('Game adapter unavailable game=%s type=%s', str(game)[:40], type(exc).__name__)
        return JsonResponse({'error': {'code': 'game_adapter_unavailable'}}, status=503)


@corvus_read_required
def manifest(request, game):
    return _handle(request, game, 'manifest')


@corvus_read_required
def domain(request, game, category):
    return _handle(request, game, 'domain', category=category)


@corvus_calculate_required
def calculate(request, game, operation):
    return _handle(request, game, 'calculate:' + operation)


@corvus_read_required
def record_data(request, game, record_id):
    return _handle(request, game, 'record-data', record_id=record_id)


@corvus_calculate_required
def intelligence(request, game, operation):
    # POST is a bounded read/analysis, not a save or mutation.
    return _handle(request, game, 'intelligence:' + operation)


@corvus_read_required
def owned(request, game, kind, identity=None, data_only=False):
    return _handle(request,game,('owned-data:' if data_only else 'owned:')+kind,identity=identity)


@corvus_read_required
def utility(request,game,operation):
    return _handle(request,game,'utility:'+operation)


@corvus_read_required
def openapi(request):
    from .openapi_game_data import document
    return response(document())


@corvus_read_required
def contract(request,game,operation):
    return _handle(request,game,'contract:'+operation)


@corvus_read_required
def progress(request,game,identity,section):
    return _handle(request,game,'progress:'+section,identity=identity)


@corvus_calculate_required
def saved_calculate(request,game,identity,operation):
    if CORVUS_READ_SCOPE not in request.corvus_principal.scopes:
        return JsonResponse({'error':{'code':'insufficient_scope'}},status=403)
    return _handle(request,game,'saved-calculate:'+operation,identity=identity)
