"""Bounded non-persistent Vins sheet calculations for Alfador."""
import json
from django.http import JsonResponse
from django_ratelimit.decorators import ratelimit
from app.corvus_gateway.auth import corvus_calculate_required
from .calculator import analyze_weapon, validate_fixtures
from .release import records


@ratelimit(key='ip', rate='30/m', method='POST', block=True)
@corvus_calculate_required
def weapon_analysis(request):
    from app.corvus_gateway.game_services import authorize_game
    from app.corvus_gateway.build_analysis import BuildAnalysisError
    try:authorize_game('erv',request.corvus_principal.actor)
    except BuildAnalysisError as exc:
        return JsonResponse({'error':{'code':exc.code,'message':exc.message}},status=exc.status)
    if request.content_type != 'application/json' or len(request.body) > 8192:
        return JsonResponse({'error': {'code': 'invalid_request'}}, status=400)
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict) or set(payload) - {'weapon_id', 'upgrade_level', 'stats','affinity'}:
            raise ValueError('Unknown analysis fields')
        result = analyze_weapon(payload.get('weapon_id'), payload.get('upgrade_level', 0), payload.get('stats', {}),payload.get('affinity','Standard'))
    except (ValueError, TypeError):
        return JsonResponse({'error': {'code': 'invalid_vins_calculation', 'message': 'Select a canonical Vins weapon, a supported upgrade, and integer attributes from 1 to 99.'}}, status=400)
    except (OSError, KeyError):
        return JsonResponse({'error': {'code': 'vins_calculator_unavailable'}}, status=503)
    try:
        validate_fixtures()
    except (ValueError, OSError, KeyError):
        return JsonResponse({'error': {'code': 'vins_fixture_validation_failed'}}, status=503)
    row = next(r for r in records('weapons') if r['stable_id'] == result['stable_id'])
    result['database_url'] = 'https://questlog.casual-heroes.com' + row['detail_url']
    return JsonResponse(result)
