"""Independent Desktop discovery, not a Core/legacy credential bridge."""
from .views import endpoint
from .protocol import GAME_READ_SCOPE,TrackerError
from . import service
from app.corvus_gateway.discovery_api import dispatch,descriptor
from app.corvus_gateway.build_analysis import BuildAnalysisError
from app.corvus_gateway import game_services


def run(request,db,principal,operation,**kwargs):
    if operation not in {'manifest','games','upcoming','detail','reference'}:raise TrackerError('unsupported_operation',status=404)
    service.rate(db,'native-discovery:'+str(principal.owner),6);db.commit()
    try:
        if operation=='manifest':
            if request.GET:raise TrackerError('unsupported_input_fields')
            result=descriptor('/api/v1/alfador-tracker/')
            # Existing Desktop catalog/profile grants never silently acquire
            # access to a private Steam library. Core has its separate contract.
            result['steamquest']={'supported':False,'url':None,
                'reason':'independent_private_steam_consent_not_registered'}
            result['igdb']['required_scope']=GAME_READ_SCOPE
            return result
        return game_services.portable(dispatch(request,operation,principal.owner,**kwargs))
    except BuildAnalysisError as exc:raise TrackerError(exc.code,exc.message,exc.status) from None
    except TrackerError:raise
    except Exception:raise TrackerError('discovery_unavailable',status=503) from None


@endpoint(['GET'],scope=GAME_READ_SCOPE,query=('q','match','limit','offset','release','sort','from','to','platforms','genres','themes','game_modes','game_types','companies'))
def catalog(request,db,principal,operation='games',identity=None,reference=None):
    return run(request,db,principal,operation,identity=identity,reference=reference)


@endpoint(['GET'],scope=GAME_READ_SCOPE)
def manifest(request,db,principal):return run(request,db,principal,'manifest')
