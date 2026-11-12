"""Export exact schemas and synthetic examples; never export an account/token."""
import hashlib
import json
from pathlib import Path
import zipfile


def export():
    from .openapi_gameplay import document
    from .openapi_enrollment import document as consent_document
    from .test_gameplay import GameplayTests
    root=Path(__file__).resolve().parents[2]
    destination=root/'deploy/alfador-tracker/packages/questlog-tracker-gameplay-1.0.0-20261108.zip'
    spec=document()
    fixture=GameplayTests('runTest')
    try:
        fixture.setUp()
        initial=fixture.read()
        context=fixture.context()
        start={**context,'action':'start'}
        armed=fixture.arm()
        death=fixture.event('death',now=fixture.ms+2000,boss_key=None)
        event_input={**fixture.context(fixture.ms+2000),'events':[death]}
        event_result=fixture.ingest([death],fixture.ms+2000,data=event_input)
        clock=fixture.read(fixture.ms+3000)
        expired=fixture.read(fixture.ms+9000)
        paused=fixture.action('pause',fixture.ms+9000)
        with fixture.db() as db:
            from .gameplay import items
            collection=items(db,fixture.principal,fixture.public,{})
        files={'openapi-gameplay.json':spec,'openapi-enrollment-consent.json':consent_document(),
            'examples/state-not-started.json':initial,'examples/request-start.json':start,
            'examples/state-armed.json':armed,'examples/request-events.json':event_input,
            'examples/receipt-death.json':event_result,'examples/state-advancing.json':clock,
            'examples/state-lease-expired.json':expired,'examples/state-paused.json':paused,
            'examples/items.json':collection,
            'acceptance-state.json':{'schema':'questlog.tracker-gameplay.candidate-receipt.v1',
                'examples':'synthetic_disposable_sqlite_only','schema_installed_disabled':True,
                'scopes_registered':False,'stream_service_installed':False,'nginx_stream_installed':False,
                'live_desktop_acceptance':False,'measured_end_to_end_latency_ms':None,
                'verified_legacy_migration':False,'credentials_included':False}}
    finally:
        fixture.doCleanups()
    from jsonschema import Draft202012Validator
    for name,key in (('state-not-started','GameplayState'),('state-armed','GameplayState'),
            ('request-start','GameplayControl'),('request-events','GameplayEvents'),
            ('receipt-death','GameplayEventReply'),('state-advancing','GameplayState'),
            ('state-lease-expired','GameplayState'),('state-paused','GameplayState'),('items','GameplayItems')):
        Draft202012Validator({'$ref':'#/components/schemas/'+key,'components':spec['components']}).validate(files['examples/'+name+'.json'])
    content={name:(json.dumps(value,indent=2,sort_keys=True)+'\n').encode() for name,value in files.items()}
    content['SERVER_A_HANDOFF.md']=(root/'deploy/alfador-tracker/gameplay-handoff-1.0.0.md').read_bytes()
    for name in ('gameplay-stream.service','gameplay-stream.nginx.conf'):
        content['operator/'+name]=(root/'deploy/alfador-tracker'/name).read_bytes()
    content['MANIFEST.sha256']=''.join(hashlib.sha256(value).hexdigest()+'  '+name+'\n' for name,value in sorted(content.items())).encode()
    destination.parent.mkdir(parents=True,exist_ok=True)
    # Exact generated candidate artifact only. Never overwrite an older handoff.
    if destination.exists():raise RuntimeError('Candidate archive already exists; choose a new explicit version')
    with zipfile.ZipFile(destination,'x',zipfile.ZIP_DEFLATED) as archive:
        for name,value in sorted(content.items()):archive.writestr(name,value)
    return {'path':str(destination),'sha256':hashlib.sha256(destination.read_bytes()).hexdigest(),
        'files':len(content),'private_credentials_included':False,'live_acceptance':False}
