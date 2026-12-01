"""Fixed authenticated Corvus routes for the Convergence database."""
import logging

from django.http import JsonResponse
from django.urls import path
from django_ratelimit.core import is_ratelimited

from app.alfador_ai.protocol import Denied
from app.corvus_gateway import auth, game_api, game_services as native
from app.corvus_gateway.build_analysis import BuildAnalysisError
from app.lfg.lfg_api_auth import APIAuthError

from . import research

BASE = 'api/v1/corvus/games/elden_ring_convergence/'
logger = logging.getLogger(__name__)


def error(code, status):
    response = JsonResponse({'error': {'code': code}}, status=status)
    response['Cache-Control'] = 'private, no-store'
    if status == 429:
        response['Retry-After'] = '60'
    return response


def parameters(request, names):
    if set(request.GET) - names or any(len(request.GET.getlist(key)) != 1 for key in request.GET):
        raise Denied('unsupported_input_fields')
    result = request.GET.dict()
    for key in ('offset', 'limit'):
        if key in result:
            text = result[key]
            if len(text) > 7 or not text.isascii() or not text.isdecimal():
                raise Denied('invalid_pagination')
            result[key] = native.integer(int(text), 0 if key == 'offset' else 1,
                                         1000000 if key == 'offset' else 25)
    return result


def answer(request, operation, category='', identity='', calculation=''):
    try:
        initial = request.corvus_principal
        user = initial.actor
        expensive = operation == 'calculate'
        scope = auth.CORVUS_CALCULATE_SCOPE if expensive else auth.CORVUS_READ_SCOPE
        if is_ratelimited(request=request, group='corvus.convergence.' + ('calculate' if expensive else 'read'),
                          key=lambda group, req: f'{user.id}:{initial.client_key}',
                          method=('POST',) if expensive else ('GET', 'HEAD'),
                          rate='12/m' if expensive else '60/m', increment=True):
            return error('rate_limited', 429)
        research.authorize(user, research.category_path('overview'))
        if operation in {'manifest', 'categories'}:
            parameters(request, set())
            result = research.manifest(user, '/' + BASE)
            if operation == 'categories':
                result = {key: result[key] for key in ('game', 'version', 'domains')}
        elif operation == 'list':
            args = parameters(request, {'q', 'category', 'limit', 'offset', 'map_id', 'layer'}
                              - ({'category'} if category else set()))
            query = args.get('q', '')
            if len(query) > 100:
                raise Denied('invalid_query')
            result = research.page(user, category or args.get('category', ''), query,
                                   args.get('limit', 25), args.get('offset', 0),
                                   map_id=args.get('map_id', ''), layer=args.get('layer', ''))
        elif operation == 'search':
            args = parameters(request, {'q', 'category', 'limit', 'offset'})
            args['query'] = args.pop('q', '')
            result = research.execute(user, operation, args)
        elif operation in {'record', 'record-data'}:
            args = parameters(request, {'field', 'limit', 'offset'} if operation == 'record-data' else set())
            result = research.execute(user, operation, {'record_id': identity, **args})
        else:
            parameters(request, set())
            args = {'calculation': calculation}
            if expensive:
                args['payload'] = native.parse_body(request)
            result = research.execute(user, operation, args)
        final = auth.resolve_api_principal(request, required_scope=scope)
        if (not final.is_token or not final.actor or final.actor.id != user.id
                or final.client_key != initial.client_key or not final.scopes <= auth.CORVUS_ALLOWED_SCOPES):
            raise Denied('authorization_changed', 401)
        return game_api.response({**result, 'version': research.game.CONVERGENCE_VERSION})
    except (Denied, BuildAnalysisError, APIAuthError) as exc:
        return error(exc.code, exc.status)
    except Exception as exc:
        logger.warning('Convergence API unavailable operation=%s type=%s', operation, type(exc).__name__)
        return error('game_adapter_unavailable', 503)


read = auth.corvus_read_required(answer)
calculate = auth.corvus_calculate_required(answer)
urlpatterns = [
    path(BASE + 'manifest/', read, {'operation': 'manifest'}, name='convergence_api_manifest'),
    path(BASE + 'categories/', read, {'operation': 'categories'}, name='convergence_api_categories'),
    path(BASE + 'domains/<slug:category>/', read, {'operation': 'list'}, name='convergence_api_domain'),
    path(BASE + 'search/', read, {'operation': 'search'}, name='convergence_api_search'),
    path(BASE + 'records/', read, {'operation': 'list'}, name='convergence_api_records'),
    path(BASE + 'records/<str:identity>/', read, {'operation': 'record'}, name='convergence_api_record'),
    path(BASE + 'records/<str:identity>/data/', read, {'operation': 'record-data'}, name='convergence_api_record_data'),
    path(BASE + 'calculations/<slug:calculation>/contract/', read, {'operation': 'contract'},
         name='convergence_api_contract'),
    path(BASE + 'calculations/<slug:calculation>/', calculate, {'operation': 'calculate'},
         name='convergence_api_calculate'),
]
