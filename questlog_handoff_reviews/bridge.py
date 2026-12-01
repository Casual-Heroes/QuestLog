"""Decision delivery and correlated team reports, never an installation executor."""
import json
import time
from uuid import UUID,uuid5,NAMESPACE_URL
from sqlalchemy import select,and_,or_,insert,update,case,func
from . import store as s,context

DECISION='questlog.handoff-decision.v1'
RESPONSE='questlog.handoff-team-response.v1'
ACTIONS=('acknowledge','approve','reject','revoke','request_info')
ARCHIVED='decision_delivery_archived'
RELATED_WORK='related_work_linked'
RELATED_REPORT='related_work_reported'
ALIASES={'server_a':'server_a','server-a':'server_a','server-a-owner':'server_a','Server A operator':'server_a',
    'server-a-reference':'server_a','Core/Server B':'server_b','FFXIV addon development':'addon',
    'Server A / QuestLog':'server_a','Server A':'server_a',
    'server_b':'server_b','server-b':'server_b','server-b-core':'server_b','Server B Core':'server_b','Server B/Core':'server_b',
    'Server B / Core':'server_b','Server B operator':'server_b','Core source maintainer':'server_b',
    'desktop':'desktop','windows-desktop':'desktop','Windows Desktop':'desktop','Desktop':'desktop',
    'addon':'addon','ffxiv-addon':'addon','FFXIV add-on':'addon','ffxiv':'addon','wow-addon':'addon'}

def identity(value):
    try:return isinstance(value,str) and str(UUID(value))==value
    except ValueError:return False

def routes(details,action):
    description=details.get('description') or {}
    # Information requests/rejections go to the explicit publisher, never guessed
    # from transport identity. Decisions also go to the explicit recipients.
    supplied=list(description.get('recipients') or details.get('declared_recipients') or [])
    publisher=description.get('publisher') or details.get('declared_publisher')
    if publisher in ALIASES:supplied.append(publisher)
    if action=='request_info':supplied=[publisher] if publisher else []
    tokens=[part.strip() for value in supplied if isinstance(value,str) for part in value.split(';')]
    return sorted({ALIASES[value] for value in tokens if value in ALIASES})

def packet(event,row,details,reason=''):
    description=details.get('description') or {}
    recipients=routes(details,event['action'])
    return {'schema':DECISION,'sender':'server_a_questlog','decision_id':event['id'],'review_id':row['id'],
        'review_revision':event['revision'],'artifact_sha256':row['sha256'],'artifact_path':row['path'],
        'title':description.get('title') or details.get('document_title') or row['path'].rsplit('/',1)[-1],
        'recipients':recipients,'decision':event['action'],'decided_at':event['created_at'],
        'actor_id':event['actor_id'],'plan_digest':event['plan_digest'],
        'approved_plan':s.decode(event['plan_json']) if event['plan_json'] else None,
        'approval_expires_at':event['created_at']+3600 if event['action']=='approve' else None,
        'instructions':(description.get('proposed_command') or '')+('\nOwner feedback: '+reason if reason else ''),
        'admin_url':'https://questlog.casual-heroes.com/admin/?tab=handoff-reviews&handoff='+row['id'],
        'execution_authorized':False,'live_approval_revalidation_required':True,
        'meaning':'Acknowledgement is not completion; review approval is not installation approval. Return a correlated team response.'}

def record(db,row,action,payload,revision=None,now=None,key=None):
    event_id=str(uuid5(NAMESPACE_URL,key)) if key else None
    if event_id and db.execute(select(s.events.c.id).where(s.events.c.id==event_id)).first():return False
    db.execute(insert(s.events).values(id=event_id or str(__import__('uuid').uuid4()),review_id=row['id'],
        action=action,actor_id=None,revision=row['revision'] if revision is None else revision,
        plan_digest=s.digest(payload),plan_json=json.dumps(payload,separators=(',',':')),
        created_at=int(time.time()) if now is None else now))
    return True

def archived_through(review_id, revision):
    archive=s.events.alias('bridge_archive')
    return select(archive.c.id).where(archive.c.review_id==review_id,
        archive.c.action==ARCHIVED,archive.c.revision>=revision).exists()


def outbound(db, decision_id=None):
    delivered=s.events.alias('delivery');unrouted=s.events.alias('unrouted')
    query=select(s.events).outerjoin(delivered,and_(delivered.c.review_id==s.events.c.review_id,
        delivered.c.revision==s.events.c.revision,delivered.c.action=='decision_dispatched')).outerjoin(unrouted,and_(
        unrouted.c.review_id==s.events.c.review_id,unrouted.c.revision==s.events.c.revision,unrouted.c.action=='decision_route_needed')).where(
        s.events.c.action.in_(ACTIONS),delivered.c.id.is_(None),
        ~archived_through(s.events.c.review_id,s.events.c.revision))
    if decision_id is not None:
        query=query.where(s.events.c.id==decision_id)
    events=db.execute(query.order_by(case((unrouted.c.id.is_(None),0),else_=1),
        s.events.c.created_at,s.events.c.id).limit(200)).mappings().all()
    result=[]
    for event in events:
        row=db.execute(select(s.reviews).where(s.reviews.c.id==event['review_id'])).mappings().one()
        if row['status']=='receipt_recorded':continue
        details=context.latest(db,[row['id']]).get(row['id'],{})
        feedback=db.execute(select(s.events.c.plan_json).where(s.events.c.review_id==row['id'],
            s.events.c.revision==event['revision'],s.events.c.action=='owner_feedback')).first()
        reason=s.decode(feedback[0]).get('reason','') if feedback else ''
        value=packet(event,row,details,reason)
        if not context.no_secrets(json.dumps(value,indent=2)) or len(json.dumps(value,separators=(',',':')).encode())>9000:
            record(db,row,'decision_route_needed',{'schema':'questlog.handoff-routing.v1','decision_id':event['id'],
                'state':'decision_withheld_check_size_and_credentials'},revision=event['revision'],key='handoff-route:'+event['id'])
            continue
        if not value['recipients']:
            record(db,row,'decision_route_needed',{'schema':'questlog.handoff-routing.v1','decision_id':event['id'],
                'state':'publisher_or_recipient_not_identified'},revision=event['revision'],key='handoff-route:'+event['id'])
            continue
        result.append(value)
        if len(result)==8:break
    return result

def validate_response(value):
    fields={'schema','decision_id','decision_sha256','review_id','review_revision','artifact_sha256',
        'recipient','sequence','status','summary','result_artifacts'}
    s.require(isinstance(value,dict) and set(value)==fields and value['schema']==RESPONSE,'invalid_team_response')
    s.require(identity(value['decision_id']) and identity(value['review_id']),'invalid_team_response')
    import re
    for key in ('decision_sha256','artifact_sha256'):s.require(isinstance(value[key],str) and re.fullmatch('[a-f0-9]{64}',value[key]),'invalid_team_response')
    s.require(value['recipient'] in ('server_a','server_b','desktop','addon') and type(value['sequence']) is int
        and 1<=value['sequence']<=1000000 and type(value['review_revision']) is int and value['review_revision']>0,'invalid_team_response')
    s.require(value['status'] in ('received','in_progress','blocked','completed') and context.safe_text(value['summary'],1200)
        and bool(value['summary'].strip()),'invalid_team_response')
    s.require(isinstance(value['result_artifacts'],list) and len(value['result_artifacts'])<=8,'invalid_team_response')
    for artifact in value['result_artifacts']:
        s.require(isinstance(artifact,dict) and set(artifact)=={'name','sha256'} and context.safe_text(artifact['name'],200)
            and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,199}',artifact['name'])
            and isinstance(artifact['sha256'],str) and re.fullmatch('[a-f0-9]{64}',artifact['sha256']),'invalid_team_response')
    s.require(context.no_secrets(json.dumps(value,indent=2)),'team_response_withheld_possible_credentials')
    if value['status']=='completed':s.require(value['result_artifacts'],'completion_evidence_required')
    return value

def accept_response(db,value,receipt_row=None):
    validate_response(value)
    if receipt_row:
        name = f"QUESTLOG-RESPONSE-{value['decision_id']}-{value['recipient']}-{value['sequence']}.json"
        s.require(receipt_row['path'].rsplit('/', 1)[-1] == name, 'team_response_filename_mismatch', 409)
    row=db.execute(select(s.reviews).where(s.reviews.c.id==value['review_id']).with_for_update()).mappings().first()
    s.require(row is not None and row['sha256']==value['artifact_sha256'],'response_artifact_mismatch',409)
    deliveries=db.execute(select(s.events).where(s.events.c.review_id==row['id'],s.events.c.revision==value['review_revision'],
        s.events.c.action=='decision_dispatched')).mappings().all()
    delivery=next((s.decode(item['plan_json']) for item in deliveries
        if s.decode(item['plan_json']).get('decision_id')==value['decision_id']),None)
    s.require(delivery is not None and delivery['packet_sha256']==value['decision_sha256']
        and value['recipient'] in delivery['recipients'],'response_decision_or_recipient_mismatch',409)
    old=db.execute(select(s.events).where(s.events.c.review_id==row['id'],s.events.c.action=='team_response')).mappings().all()
    reports=[s.decode(item['plan_json']) for item in old]
    reports=[item for item in reports if item['decision_id']==value['decision_id'] and item['recipient']==value['recipient']]
    previous=max(reports,key=lambda item:item['sequence']) if reports else None
    if previous and previous['sequence']==value['sequence']:
        s.require(s.digest(previous)==s.digest(value),'conflicting_response_replay',409)
        if receipt_row:db.execute(update(s.reviews).where(s.reviews.c.id==receipt_row['id']).values(status='receipt_recorded'))
        return False
    s.require(not previous or (value['sequence']>previous['sequence'] and previous['status']!='completed'),'stale_team_response',409)
    record(db,row,'team_response',value,key='handoff-response:'+value['decision_id']+':'+value['recipient']+':'+str(value['sequence']))
    if receipt_row:
        db.execute(update(s.reviews).where(s.reviews.c.id==receipt_row['id']).values(status='receipt_recorded'))
    return True

def ingest(db):
    rows=db.execute(select(s.reviews).where(s.reviews.c.path.like('%QUESTLOG-RESPONSE-%'),
        s.reviews.c.status.in_(['pending_review','needs_info'])).order_by(s.reviews.c.created_at).limit(8)).mappings().all()
    captured=context.latest(db,[row['id'] for row in rows]);count=0
    for row in rows:
        text=captured.get(row['id'],{}).get('document_text')
        if not text:continue
        try:
            s.require(len(text.encode())<=12000,'team_response_too_large',413)
            with db.begin_nested():count+=int(accept_response(db,s.decode(text),row))
        except (s.Rejected,ValueError,TypeError):
            db.execute(update(s.reviews).where(s.reviews.c.id==row['id']).values(status='needs_info'))
    return count


def file_result_evidence(db):
    """Keep verified text referenced by a recorded team receipt with its parent."""
    parents = {}
    receipts = {}
    reports = db.execute(select(s.events.c.review_id, s.events.c.plan_json).where(
        s.events.c.action == 'team_response')).all()
    for review_id, raw in reports:
        report = s.decode(raw)
        if not report.get('result_artifacts'):
            continue
        name = f"QUESTLOG-RESPONSE-{report['decision_id']}-{report['recipient']}-{report['sequence']}.json"
        receipts[name] = (review_id, report['result_artifacts'])
    if not receipts:
        return 0
    recorded = db.execute(select(s.reviews.c.path).where(
        s.reviews.c.source == 'server_b', s.reviews.c.status == 'receipt_recorded',
        s.reviews.c.path.like('%QUESTLOG-RESPONSE-%'))).scalars()
    for path in recorded:
        prefix, _, name = path.rpartition('/')
        if name not in receipts:
            continue
        review_id, artifacts = receipts[name]
        for artifact in artifacts:
            if not artifact['name'].lower().endswith(('.json', '.md', '.txt')):
                continue
            key = (f"{prefix}/{artifact['name']}" if prefix else artifact['name'], artifact['sha256'])
            parents.setdefault(key, set()).add(review_id)
    if not parents:
        return 0
    rows = db.execute(select(s.reviews).where(
        s.reviews.c.source == 'server_b', s.reviews.c.path.in_({path for path, _ in parents}),
        s.reviews.c.status.in_(['pending_review', 'needs_info', 'acknowledged']),
        s.reviews.c.plan_digest.is_(None))).mappings().all()
    captured = context.latest(db, [row['id'] for row in rows])
    count = 0
    for row in rows:
        linked = parents.get((row['path'], row['sha256']), set()) - {row['id']}
        details = captured.get(row['id'], {})
        if (not linked or details.get('description') is not None
                or details.get('errors')
                or details.get('kind') not in ('documentation', 'report', 'receipt')
                or details.get('document_state') != 'available'):
            continue
        updated = db.execute(update(s.reviews).where(
            s.reviews.c.id == row['id'], s.reviews.c.revision == row['revision'],
            s.reviews.c.status == row['status']).values(
            status='receipt_recorded', revision=row['revision'] + 1))
        if updated.rowcount:
            s.audit(db, {**row, 'revision': row['revision'] + 1, 'plan_json': json.dumps(
                {'schema': 'questlog.supporting-result-filed.v1', 'parent_review_ids': sorted(linked)})},
                'supporting_result_filed')
            if row['status'] == 'acknowledged':
                s.audit(db, {**row, 'revision': row['revision'] + 1, 'plan_json': json.dumps(
                    {'reason': 'Routed as evidence on its parent review.'})}, ARCHIVED)
            count += 1
    return count


def publish(db, packets, publish_decisions):
    import hashlib
    from subprocess import TimeoutExpired
    try:
        receipts=publish_decisions(packets)
    except (ValueError, OSError, TimeoutExpired) as error:
        # Transport errors can contain system paths. Only expose known reason codes.
        code=str(error)
        if isinstance(error, TimeoutExpired):
            failure='handoff_source_timeout'
        else:
            failure=code if code in ('handoff_source_timeout','handoff_source_unavailable','handoff_source_too_large') else 'exchange_request_failed'
        receipts={}
    else:
        failure='exchange_checksum_unverified'
        if not isinstance(receipts,dict):
            receipts={}
    published=0
    for value in sorted(packets,key=lambda packet:packet['review_id']):
        decision_id=value['decision_id']
        filename='QUESTLOG-DECISION-'+decision_id+'.json'
        raw=(json.dumps(value,sort_keys=True,separators=(',',':'))+'\n').encode()
        digest=hashlib.sha256(raw).hexdigest()
        row=db.execute(select(s.reviews).where(s.reviews.c.id==value['review_id']).with_for_update()).mappings().one()
        if receipts.get(filename)!=digest:
            record(db,row,'decision_delivery_failed',{'decision_id':decision_id,'reason':failure},
                revision=value['review_revision'],key='handoff-delivery-failed:'+decision_id+':'+failure)
            continue
        record(db,row,'decision_dispatched',{'schema':'questlog.handoff-delivery.v1','decision_id':decision_id,
            'filename':filename,'packet_sha256':digest,'recipients':value['recipients'],
            'state':'shared_exchange_published','team_consumption_verified':False},revision=value['review_revision'],
            key='handoff-dispatched:'+decision_id)
        published+=1
    return published


def retry_delivery(db, review_id, decision_id):
    from .transport import publish_decisions
    s.require(context.enabled(db),'handoff_bridge_paused',409)
    s.require(identity(decision_id),'invalid_decision')
    row=db.execute(select(s.reviews).where(s.reviews.c.id==review_id).with_for_update()).mappings().first()
    s.require(row is not None,'not_found',404)
    events=db.execute(select(s.events).where(s.events.c.review_id==review_id,
        s.events.c.action.in_(ACTIONS)).order_by(s.events.c.revision.desc(),s.events.c.created_at.desc(),s.events.c.id.desc()).limit(1)).mappings().first()
    s.require(events and events['id']==decision_id and row['status']!='superseded','decision_changed_reload_required',409)
    s.require(not db.execute(select(archived_through(review_id,events['revision']))).scalar_one(),
        'decision_delivery_archived',409)
    if events['action']=='approve':
        s.require(row['status']=='approved' and row['plan_digest']==events['plan_digest']
            and (row['approval_expires_at'] or 0)>time.time(),'approval_expired_or_changed',409)
    already_sent=db.execute(select(s.events.c.id).where(s.events.c.review_id==review_id,
        s.events.c.revision==events['revision'],s.events.c.action=='decision_dispatched')).first()
    if already_sent:return {'delivery':'published'}
    packets=outbound(db,decision_id)
    if not packets:return {'delivery':'routing_blocked'}
    return {'delivery':'published' if publish(db,packets,publish_decisions) else 'failed'}


def receive_server_a(db, inbox):
    """Record receipt only after reading Server A's verified local copy."""
    from scripts.handoff_team_reply import load
    event=s.events
    rows=db.execute(select(event.c.plan_json).where(event.c.action=='decision_dispatched',
        ~archived_through(event.c.review_id,event.c.revision)).order_by(event.c.created_at.desc()).limit(200)).all()
    received=0
    for (raw,) in rows:
        delivery=s.decode(raw)
        decision_id=delivery['decision_id']
        if 'server_a' not in delivery['recipients'] or not identity(decision_id):
            continue
        event_id=str(uuid5(NAMESPACE_URL,'handoff-response:'+decision_id+':server_a:1'))
        if db.execute(select(event.c.id).where(event.c.id==event_id)).first():
            continue
        try:
            value,digest=load(inbox/('QUESTLOG-DECISION-'+decision_id+'.json'))
            if digest!=delivery['packet_sha256'] or value['decision_id']!=decision_id:
                continue
            response={k:value[k] for k in ('decision_id','review_id','review_revision','artifact_sha256')}
            response.update(schema=RESPONSE,decision_sha256=digest,recipient='server_a',sequence=1,
                status='received',summary='Server A receiver read the exact decision copy from the shared exchange.',
                result_artifacts=[])
            with db.begin_nested():
                received+=int(accept_response(db,response))
        except (OSError,ValueError,TypeError,KeyError):
            continue
    return received


def report_related_work(db):
    """Project an explicitly linked Dispatcher job onto the originating ACK."""
    from questlog_dispatcher import state, workflow
    from . import execution

    event = s.events
    links = db.execute(select(event).where(event.c.action == RELATED_WORK)).mappings().all()
    if not links:
        return 0
    count = 0
    completions = None
    for link in links:
        binding = s.decode(link['plan_json'])
        task = state.latest(db, 'dispatcher_task', binding['task_id'], required=False)
        meta = workflow.metadata(db, binding['task_id'])
        if not task or not meta or meta['review_id'] != binding['child_review_id'] or task['team'] != binding['recipient']:
            continue
        phase = task['state']
        if phase not in ('queued', 'running', 'completed', 'failed', 'cancelled', 'blocked', 'reconcile_required'):
            continue
        parent = db.execute(select(s.reviews).where(s.reviews.c.id == link['review_id']).with_for_update()).mappings().first()
        if not parent or parent['status'] != 'acknowledged':
            continue
        reports = db.execute(select(event.c.plan_json).where(event.c.review_id == parent['id'],
            event.c.action == RELATED_REPORT).order_by(event.c.created_at.desc(), event.c.id.desc())).scalars()
        last = max((item for item in map(s.decode, reports) if item.get('link_id') == link['id']),
            key=lambda item:item['task_revision'], default=None)
        if last and (last['phase'] == phase or last['task_revision'] >= task['revision']):
            continue
        latest = db.execute(select(event).where(event.c.review_id == parent['id'],
            event.c.action.in_(ACTIONS)).order_by(event.c.revision.desc(), event.c.created_at.desc(), event.c.id.desc())).mappings().first()
        if not latest or latest['id'] != binding['decision_id'] or latest['action'] != 'acknowledge':
            continue
        if db.execute(select(archived_through(parent['id'], latest['revision']))).scalar_one():
            continue
        delivery = db.execute(select(event.c.plan_json).where(event.c.review_id == parent['id'],
            event.c.revision == latest['revision'], event.c.action == 'decision_dispatched')).scalar_one_or_none()
        if not delivery:
            continue
        delivery = s.decode(delivery)
        if delivery['decision_id'] != latest['id'] or task['team'] not in delivery['recipients']:
            continue
        artifacts = []
        details = f"Linked {task['action']} task {task['id']}: {phase.replace('_', ' ')}."
        if phase == 'completed':
            if completions is None:
                completions = execution.verified_completions(db)
            result = completions.get(meta['review_id'], {})
            if result.get('task_id') != task['id']:
                continue
            artifacts = [{'name':result['receipt_name'], 'sha256':result['receipt_sha256']}]
            details += f" QuestLog verified the worker result. Receipt: {result['receipt_name']}."
        details += f" Full result and status: /admin/?tab=work-approvals&dispatcher_task={task['id']}"
        previous = [s.decode(raw) for raw in db.execute(select(event.c.plan_json).where(
            event.c.review_id == parent['id'], event.c.action == 'team_response')).scalars()]
        latest_reports = [r for r in previous if r['decision_id'] == latest['id'] and r['recipient'] == task['team']]
        if any(r['status'] == 'completed' for r in latest_reports):
            continue
        sequence = 1 + max((r['sequence'] for r in latest_reports), default=0)
        report = {'schema':RESPONSE,'decision_id':latest['id'],'decision_sha256':delivery['packet_sha256'],
            'review_id':parent['id'],'review_revision':latest['revision'],'artifact_sha256':parent['sha256'],
            'recipient':task['team'],'sequence':sequence,
            'status':'in_progress' if phase in ('queued', 'running', 'completed') else 'blocked',
            'summary':details,'result_artifacts':artifacts}
        with db.begin_nested():
            accept_response(db, report)
            record(db, parent, RELATED_REPORT, {'link_id':link['id'], 'task_id':task['id'],
                'phase':phase, 'task_revision':task['revision']},
                key=f"related-work:{link['id']}:{task['revision']}:{phase}")
        count += 1
    return count


def run():
    from app.alfador_tracker.database import session
    from pathlib import Path
    from questlog_dispatcher.workflow import release_continuations
    from .transport import publish_decisions
    with session() as db:
        if not context.enabled(db):return {'enabled':False}
        continued=release_continuations(db)
        responses=ingest(db)
        responses+=receive_server_a(db,Path('/home/fulldata/ServerHandoffs/inbox'))
        related=report_related_work(db)
        evidence=file_result_evidence(db)
        packets=outbound(db)
    with session() as db:
        published=publish(db,packets,publish_decisions) if packets else 0
    return {'enabled':True,'exchange_published':published,'delivery_failed':len(packets)-published,
        'responses_recorded':responses,'linked_work_updates':related,'supporting_evidence_filed':evidence,
        'continuations_released':continued,
        'execution_supported':False}

IDLE_SECONDS = 24 * 60 * 60


def queue_ids(db, visible, completions, now):
    """Classify current messages before paginating. Older replies cannot close a new decision."""
    from collections import defaultdict
    event = s.events
    revision = select(event.c.review_id,func.max(event.c.revision).label('number')).where(
        event.c.action.in_(ACTIONS)).group_by(event.c.review_id).subquery()
    rows = db.execute(select(event.c.id,event.c.review_id,event.c.action,event.c.created_at,
        case((event.c.action.in_(ACTIONS),None),else_=event.c.plan_json)).select_from(event).join(
        revision,revision.c.review_id==event.c.review_id).join(
        s.reviews,s.reviews.c.id==event.c.review_id).where(visible,
        s.reviews.c.status!='superseded',~archived_through(event.c.review_id,revision.c.number),or_(event.c.action=='team_response',
            and_(revision.c.number==event.c.revision,event.c.action.in_((*ACTIONS,'decision_dispatched')))))).all()
    by_review = defaultdict(list)
    for row in rows:
        by_review[row.review_id].append(row)
    live, stalled = set(), set()
    for review_id, events in by_review.items():
        if review_id in completions:
            continue
        decision = max((e for e in events if e.action in ACTIONS),key=lambda e:(e.created_at,e.id))
        delivery = None
        finished = set()
        last_progress = decision.created_at
        for _, _, action, created_at, raw in events:
            if action in ACTIONS:
                continue
            message = s.decode(raw)
            if message.get('decision_id') != decision.id:
                continue
            if action == 'decision_dispatched':
                delivery = message
                last_progress = max(last_progress,created_at)
            elif action == 'team_response':
                last_progress = max(last_progress,created_at)
                if message.get('status') == 'completed':
                    finished.add(message['recipient'])
        if delivery:
            if decision.action in ('reject','revoke'):
                continue
            if decision.action in ('acknowledge','request_info') and set(delivery['recipients']) <= finished:
                continue
        (stalled if now-last_progress >= IDLE_SECONDS else live).add(review_id)
    return live, stalled


def attach(db,rows):
    ids=[row['id'] for row in rows]
    if not ids:return rows
    values=db.execute(select(s.events).where(s.events.c.review_id.in_(ids),s.events.c.action.in_(
        ['decision_dispatched','decision_route_needed','decision_delivery_failed','team_response',
            RELATED_WORK,RELATED_REPORT,ARCHIVED,*ACTIONS])).order_by(s.events.c.created_at.desc(),s.events.c.id.desc()).limit(2000)).mappings().all()
    for row in rows:
        relevant=[item for item in values if item['review_id']==row['id']]
        deliveries=[];reports=[]
        for event in relevant:
            if event['action'] not in ('decision_dispatched','team_response'):continue
            value=s.decode(event['plan_json'])
            if event['action']=='decision_dispatched':deliveries.append(value)
            elif event['action']=='team_response':reports.append(value)
        teams={}
        for report in reports:
            key=report['decision_id']+':'+report['recipient']
            if key not in teams or report['sequence']>teams[key]['sequence']:teams[key]=report
        row['followup']={'delivery':deliveries,'team_reports':list(teams.values()),
            'routing_missing':bool(relevant and not deliveries),'execution_supported':False,
            'report_identity':'publisher-declared over existing SSH exchange; not independent device attestation'}
        decisions=[item for item in relevant if item['action'] in ACTIONS]
        current=max(decisions,key=lambda item:(item['revision'],item['created_at'],item['id'])) if decisions else None
        if current:
            decision_id=current['id']
            delivery=next((d for d in deliveries if d['decision_id']==decision_id),None)
            problems=[s.decode(event['plan_json']) for event in relevant
                if event['revision']==current['revision'] and event['action'] in ('decision_route_needed','decision_delivery_failed')]
            issue=problems[0] if problems and not delivery else {}
            archived=any(event['action']==ARCHIVED and event['revision']>=current['revision'] for event in relevant)
            destinations=delivery['recipients'] if delivery else routes(row.get('context') or {},current['action'])
            row['followup']['message']={'decision_id':decision_id,'decision':current['action'],
                'decided_at':current['created_at'],'recipients':destinations,'published':bool(delivery),'archived':archived,
                'reason':issue.get('reason') or issue.get('state') or (None if destinations else 'publisher_or_recipient_not_identified'),
                'can_retry':not archived and not delivery and bool(destinations) and row['status']!='superseded'
                    and (current['action']!='approve' or row['status']=='approved')}
            updates = [s.decode(event['plan_json']) for event in relevant if event['action'] == RELATED_REPORT]
            related = []
            for link in (event for event in relevant if event['action'] == RELATED_WORK):
                binding = s.decode(link['plan_json'])
                if binding['decision_id'] != decision_id:
                    continue
                latest = max((item for item in updates if item['link_id'] == link['id']),
                    key=lambda item:item['task_revision'], default=None)
                related.append({**binding, 'phase': latest['phase'] if latest else 'pending'})
            row['followup']['related_work'] = related
        row['followup']['progress']=progress(row,current,deliveries,list(teams.values()))
        row['followup']['routing_missing']=row['followup']['progress']['state']=='routing_missing'
        row['execution_status']=row['followup']['progress']['state']
    return rows


def progress(row,decision,deliveries,reports):
    """Separate owner decision, delivery, receipt and claimed completion. Never authorize work."""
    value={'decision_id':decision['id'] if decision else None,'state':'awaiting_decision',
        'label':'Awaiting your decision. No work completion is recorded.',
        'missing_receipts':[],'completion_reported':False,'installation_verified':False}
    if decision is None:return value
    action=decision['action']
    if action in ('reject','revoke'):
        return {**value,'state':'not_authorized','label':'Rejected or revoked. This decision does not authorize execution.'}
    if action=='request_info':
        return {**value,'state':'awaiting_sender_details','label':'Waiting for the sender to supply the missing details.'}
    delivered=next((item for item in deliveries if item['decision_id']==decision['id']),None)
    if not delivered:
        destinations=routes(row.get('context') or {},action)
        return {**value,'state':'awaiting_delivery' if destinations else 'routing_missing',
            'label':'Decision awaits delivery; no team receipt recorded.' if destinations else 'Decision saved, but its sender/recipient is missing. Delivery cannot be confirmed.'}
    recipients=delivered['recipients']
    current={item['recipient']:item for item in reports if item['decision_id']==decision['id']}
    missing=[team for team in recipients if team not in current]
    value.update(missing_receipts=missing)
    if recipients and all(current.get(team,{}).get('status')=='completed' for team in recipients):
        return {**value,'state':'completion_reported','completion_reported':True,
            'label':'Teams reported this review complete with evidence. This is not independent proof of installation.'}
    if action=='approve' and row.get('status')=='expired':
        return {**value,'state':'approval_expired_unverified',
            'label':'Approval expired. No matching completion receipt proves the work ran; do not blindly rerun it.'}
    if any(current.get(team,{}).get('status')=='blocked' for team in recipients):
        return {**value,'state':'blocked','label':'A team reported a blocker. Review its message; completion is not confirmed.'}
    if any(current.get(team,{}).get('status')=='in_progress' for team in recipients):
        return {**value,'state':'in_progress','label':'A team reports work in progress. Completion evidence is still pending.'}
    if not recipients:
        return {**value,'state':'local_decision_recorded','label':'Decision recorded for Server A. No remote execution is confirmed.'}
    if missing:
        return {**value,'state':'awaiting_receipt','label':'Decision delivered; still waiting for the named teams to confirm receipt.'}
    return {**value,'state':'received_not_completed',
        'label':'Teams confirmed receipt. Reading/integration or completion evidence is still pending; nothing is assumed installed.'}
