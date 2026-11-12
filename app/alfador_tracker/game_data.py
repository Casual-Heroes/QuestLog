"""Independent Desktop game-data ingress; never accepts Core credentials."""
from types import SimpleNamespace

from sqlalchemy import text

from .views import endpoint
from .protocol import GAME_READ_SCOPE, GAME_ANALYZE_SCOPE, SCOPES, TrackerError
from . import service, reads
from app.corvus_gateway import game_services
from app.corvus_gateway.game_api import dispatch
from app.corvus_gateway.build_analysis import BuildAnalysisError


@endpoint(['GET'], native=False)
def discovery(request, db, principal):
    policy = service.policy(db, active=False)
    registered = set(policy['scopes'].split())
    return {'schema': 'questlog.alfador-tracker.game-data-manifest.v1',
            'enabled': bool(policy['enabled']),
            'read_scope': GAME_READ_SCOPE, 'analyze_scope': GAME_ANALYZE_SCOPE,
            'read_scope_registered': GAME_READ_SCOPE in registered,
            'analyze_scope_registered': GAME_ANALYZE_SCOPE in registered,
            'requires_new_explicit_consent': True,
            'game_manifest_url_template': '/api/v1/alfador-tracker/games/{game}/manifest/',
            'openapi_url': '/api/v1/alfador-tracker/game-data-openapi/',
            'discovery_manifest_url':'/api/v1/alfador-tracker/discovery/manifest/',
            'games': sorted(game_services.CALCULATIONS),
            'writes': False, 'core_credentials_accepted': False}


@endpoint(['GET'], native=False)
def openapi(request, db, principal):
    from .openapi_game_data import document
    return document()


def _desktop_links(value):
    # Never tell Desktop to send its audience-bound credential to Corvus.
    if isinstance(value, dict):
        return {key: _desktop_links(child) for key, child in value.items()
                if key not in {'agent_actions', 'locations_url'}}
    if isinstance(value, list):
        return [_desktop_links(child) for child in value]
    if isinstance(value, str) and value.startswith('/api/v1/corvus/games/'):
        return value.replace('/api/v1/corvus/games/', '/api/v1/alfador-tracker/games/', 1)
    return value


def _dispatch(request, db, principal, game, operation, **kwargs):
    if operation.startswith('saved-calculate:') and SCOPES[1] not in principal.scopes:
        raise TrackerError('insufficient_scope',status=403)
    if operation.startswith('intelligence:') and SCOPES[2] not in principal.scopes:
        raise TrackerError('insufficient_scope', status=403)
    if operation.startswith(('calculate:', 'intelligence:','saved-calculate:')):
        service.rate(db, 'native-game-calculate:' + str(principal.owner), 12)
        # Only rate metadata has changed here. Rejected expensive requests must
        # not roll back their budget charge; final grant checks still run.
        db.commit()
    if game=='ffxiv' and operation in {'utility:world-status','utility:news','utility:market-search','utility:market-prices','utility:triad-cards'}:
        service.rate(db,'native-game-utility:'+str(principal.owner),12)
        db.commit()
    user = db.execute(text('SELECT id,is_vip,is_mod,is_admin,is_banned,is_disabled '
                           'FROM web_users WHERE id=:id'), {'id': principal.owner}).mappings().first()
    if not user:
        raise TrackerError('invalid_token', status=401)
    try:
        canonical = game_services.canonical_game(game)
        if operation.startswith('intelligence:'):
            if canonical not in game_services.INTELLIGENCE_GAMES:
                raise TrackerError('native_journey_identity_unavailable', status=422)
            payload = game_services.parse_body(request)
            for field in ('journey_id', 'left_journey_id', 'right_journey_id'):
                if field in payload:
                    from app.corvus_gateway.owned_games import resolve_native
                    payload[field] = resolve_native(db,principal.owner,canonical,'journey',payload[field])
            request = game_services._snapshot_request(payload)
        result = dispatch(request, game, operation,
            user=SimpleNamespace(**user), owner=principal.owner,
            base=f'/api/v1/alfador-tracker/games/{canonical}/', **kwargs)
        if operation == 'manifest':
            result['authentication'] = {'read_scope': GAME_READ_SCOPE, 'calculate_scope': GAME_ANALYZE_SCOPE,
                                        'credential_kind': 'independent_tracker', 'core_credentials_accepted': False}
            for descriptor in result.get('calculations', []):
                descriptor['required_scope'] = GAME_ANALYZE_SCOPE
            result['intelligence']['journey_id_kind'] = 'independent_opaque_id'
            result['intelligence']['required_scopes'] = [GAME_ANALYZE_SCOPE, SCOPES[2]]
            if 'journey_progress' in result:
                result['journey_progress']['required_scopes']=[GAME_READ_SCOPE,SCOPES[2]]
            for kind,descriptor in result.get('owned_resources',{}).items():
                descriptor['required_scopes']=[GAME_READ_SCOPE,SCOPES[1] if kind=='builds' else SCOPES[2] if kind in {'journeys','legacy_journeys'} else SCOPES[0]]
            if canonical not in game_services.INTELLIGENCE_GAMES:
                result['intelligence'].update(status='unsupported', operations=[], url_template=None,
                    reason='native_journey_identity_unavailable')
        return game_services.portable(_desktop_links(result))
    except TrackerError:
        raise
    except BuildAnalysisError as exc:
        raise TrackerError(exc.code, exc.message, exc.status) from None
    except (ValueError, TypeError):
        raise TrackerError('invalid_calculation_input') from None
    except Exception:
        raise TrackerError('game_adapter_unavailable', status=503) from None


@endpoint(['GET'], scope=GAME_READ_SCOPE)
def manifest(request, db, principal, game):
    return _dispatch(request, db, principal, game, 'manifest')


@endpoint(['GET'], scope=GAME_READ_SCOPE, query=('q', 'category', 'limit', 'offset'))
def records(request, db, principal, game):
    return _dispatch(request, db, principal, game, 'records')


@endpoint(['GET'], scope=GAME_READ_SCOPE, query=('q', 'category', 'limit', 'offset'))
def search(request, db, principal, game):
    return _dispatch(request, db, principal, game, 'search')


@endpoint(['GET'], scope=GAME_READ_SCOPE, query=('q', 'limit', 'offset'))
def domain(request, db, principal, game, category):
    return _dispatch(request, db, principal, game, 'domain', category=category)


@endpoint(['GET'], scope=GAME_READ_SCOPE)
def record(request, db, principal, game, record_id):
    return _dispatch(request, db, principal, game, 'record', record_id=record_id)


@endpoint(['POST'], scope=GAME_ANALYZE_SCOPE, body_max=game_services.MAX_BYTES)
def calculate(request, db, principal, game, operation):
    return _dispatch(request, db, principal, game, 'calculate:' + operation)


@endpoint(['GET'], scope=GAME_READ_SCOPE, query=('field', 'limit', 'offset'))
def record_data(request, db, principal, game, record_id):
    return _dispatch(request, db, principal, game, 'record-data', record_id=record_id)


@endpoint(['POST'], scope=GAME_ANALYZE_SCOPE, body_max=game_services.MAX_BYTES)
def intelligence(request, db, principal, game, operation):
    return _dispatch(request, db, principal, game, 'intelligence:' + operation)


@endpoint(['GET'],scope=GAME_READ_SCOPE,query=('limit','offset','field'))
def owned(request,db,principal,game,kind,public_id=None,data_only=False):
    from app.corvus_gateway.owned_games import native_page,source
    try:
        canonical=game_services.canonical_game(game)
        source(canonical,kind)
        required=SCOPES[1] if kind=='builds' else SCOPES[2] if kind in {'journeys','legacy_journeys'} else SCOPES[0]
        if required not in principal.scopes:raise TrackerError('insufficient_scope',status=403)
        user=db.execute(text('SELECT id,is_vip,is_mod,is_admin,is_banned,is_disabled FROM web_users WHERE id=:id'),{'id':principal.owner}).mappings().first()
        if not user:raise TrackerError('invalid_token',status=401)
        game_services.authorize_game(canonical,SimpleNamespace(**user))
        limit,offset=int(request.GET.get('limit','25')),int(request.GET.get('offset','0'))
        game_services.integer(limit,1,50);game_services.integer(offset,0,1000000)
        if not data_only and 'field' in request.GET:raise TrackerError('unsupported_input_fields')
        result=native_page(db,principal.owner,canonical,kind,
            limit=1 if data_only else limit,offset=0 if data_only else offset,public_id=public_id)
        if data_only:
            row=result['results'][0]
            result={'schema':'questlog.owned-game-data.v1','game':canonical,'id':row['id'],
                'read_revision':row['read_revision'],**game_services.slice_data(row['data'],
                    field=request.GET.get('field',''),limit=limit,offset=offset)}
        return game_services.portable(result)
    except BuildAnalysisError as exc:raise TrackerError(exc.code,exc.message,exc.status) from None
    except TrackerError:raise
    except (ValueError,TypeError):raise TrackerError('invalid_pagination') from None
    except Exception:raise TrackerError('owned_source_unavailable',status=503) from None


@endpoint(['GET'],scope=GAME_READ_SCOPE,query=('q','world','item_id','world_id','page','domain','job','guide_id','field','limit','offset'))
def utility(request,db,principal,game,operation):
    return _dispatch(request,db,principal,game,'utility:'+operation)


@endpoint(['GET'],scope=GAME_READ_SCOPE)
def contract(request,db,principal,game,operation):
    return _dispatch(request,db,principal,game,'contract:'+operation)


@endpoint(['GET'],scope=GAME_READ_SCOPE,query=('limit','offset','field'))
def progress(request,db,principal,game,public_id,section):
    if SCOPES[2] not in principal.scopes:raise TrackerError('insufficient_scope',status=403)
    try:
        from app.corvus_gateway.owned_games import resolve_native
        identity=resolve_native(db,principal.owner,game_services.canonical_game(game),'journey',public_id)
    except BuildAnalysisError as exc:raise TrackerError(exc.code,exc.message,exc.status) from None
    return _dispatch(request,db,principal,game,'progress:'+section,identity=identity)


@endpoint(['POST'],scope=GAME_ANALYZE_SCOPE,body_max=game_services.MAX_BYTES)
def saved_calculate(request,db,principal,game,public_id,operation):
    if SCOPES[1] not in principal.scopes:raise TrackerError('insufficient_scope',status=403)
    try:
        from app.corvus_gateway.owned_games import resolve_native
        identity=resolve_native(db,principal.owner,game_services.canonical_game(game),'build',public_id)
    except BuildAnalysisError as exc:raise TrackerError(exc.code,exc.message,exc.status) from None
    result=_dispatch(request,db,principal,game,'saved-calculate:'+operation,identity=identity)
    result['build_reference']['id']=public_id
    return result
