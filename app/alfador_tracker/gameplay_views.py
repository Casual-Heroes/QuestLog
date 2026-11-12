"""Bounded independent gameplay ingress; all authority is server-derived."""
from .views import endpoint
from . import gameplay as core, service
from .protocol import SCOPES, PLAY_CONTROL_SCOPE
from .enrollment_views import body


@endpoint(['GET'],native=False)
def manifest(request,db,principal):
    return core.descriptor(db)


@endpoint(['GET'],native=False)
def openapi(request,db,principal):
    from .openapi_gameplay import document
    return document()


@endpoint(['GET'],scope=SCOPES[2])
def state(request,db,principal,journey_id):
    return core.read(db,principal,journey_id)


@endpoint(['GET'],scope=SCOPES[2],query=('limit','offset','expected_revision'))
def items(request,db,principal,journey_id):
    return core.items(db,principal,journey_id,request.tracker_query)


@endpoint(['POST'],scope=PLAY_CONTROL_SCOPE)
def control(request,db,principal,journey_id):
    service.rate(db,'gameplay-control:'+principal.grant,20)
    db.commit()
    return core.control(db,principal,journey_id,body(request),request.headers.get('Idempotency-Key'))


@endpoint(['POST'],scope=PLAY_CONTROL_SCOPE)
def heartbeat(request,db,principal,journey_id):
    service.rate(db,'gameplay-heartbeat:'+principal.grant,40)
    db.commit()
    return core.heartbeat(db,principal,journey_id,body(request))


@endpoint(['POST'],scope=PLAY_CONTROL_SCOPE,body_max=16384)
def events(request,db,principal,journey_id):
    service.rate(db,'gameplay-event-batches:'+principal.grant,20)
    db.commit()
    return core.ingest(db,principal,journey_id,body(request),request.headers.get('Idempotency-Key'))


@endpoint(['GET'],scope=PLAY_CONTROL_SCOPE)
def operation(request,db,principal,journey_id,operation_key):
    return core.operation(db,principal,journey_id,operation_key)
