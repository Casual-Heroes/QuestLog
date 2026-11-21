"""Decision delivery and correlated team reports, never an installation executor."""
import json
import time
from uuid import UUID,uuid5,NAMESPACE_URL
from sqlalchemy import select,and_,insert,update,case
from . import store as s,context

DECISION='questlog.handoff-decision.v1'
RESPONSE='questlog.handoff-team-response.v1'
ACTIONS=('acknowledge','approve','reject','revoke','request_info')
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

def outbound(db):
    delivered=s.events.alias('delivery');unrouted=s.events.alias('unrouted')
    events=db.execute(select(s.events).outerjoin(delivered,and_(delivered.c.review_id==s.events.c.review_id,
        delivered.c.revision==s.events.c.revision,delivered.c.action=='decision_dispatched')).outerjoin(unrouted,and_(
        unrouted.c.review_id==s.events.c.review_id,unrouted.c.revision==s.events.c.revision,unrouted.c.action=='decision_route_needed')).where(
        s.events.c.action.in_(ACTIONS),delivered.c.id.is_(None)).order_by(case((unrouted.c.id.is_(None),0),else_=1),
        s.events.c.created_at,s.events.c.id).limit(200)).mappings().all()
    result=[]
    for event in events:
        row=db.execute(select(s.reviews).where(s.reviews.c.id==event['review_id'])).mappings().one()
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

def run():
    from app.alfador_tracker.database import session
    from .transport import publish_decisions
    import hashlib
    with session() as db:
        if not context.enabled(db):return {'enabled':False}
        responses=ingest(db);packets=outbound(db)
    if not packets:return {'enabled':True,'exchange_published':0,'responses_recorded':responses}
    receipts=publish_decisions(packets)
    with session() as db:
        for value in packets:
            filename='QUESTLOG-DECISION-'+value['decision_id']+'.json'
            raw=(json.dumps(value,sort_keys=True,separators=(',',':'))+'\n').encode()
            digest=hashlib.sha256(raw).hexdigest()
            s.require(receipts.get(filename)==digest,'decision_delivery_not_verified',503)
            row=db.execute(select(s.reviews).where(s.reviews.c.id==value['review_id']).with_for_update()).mappings().one()
            record(db,row,'decision_dispatched',{'schema':'questlog.handoff-delivery.v1','decision_id':value['decision_id'],
                'filename':filename,'packet_sha256':digest,'recipients':value['recipients'],
                'state':'shared_exchange_published','team_consumption_verified':False},revision=value['review_revision'],
                key='handoff-dispatched:'+value['decision_id'])
    return {'enabled':True,'exchange_published':len(packets),'responses_recorded':responses,'execution_supported':False}

def attach(db,rows):
    ids=[row['id'] for row in rows]
    if not ids:return rows
    values=db.execute(select(s.events).where(s.events.c.review_id.in_(ids),s.events.c.action.in_(
        ['decision_dispatched','decision_route_needed','team_response',*ACTIONS])).order_by(s.events.c.created_at.desc(),s.events.c.id.desc()).limit(2000)).mappings().all()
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
    # Server A operator acknowledging their own document does not imply a remote worker task.
    recipients=[team for team in delivered['recipients'] if team!='server_a']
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
