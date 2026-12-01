"""Bounded literal documents and publisher-declared context, never execution policy."""
import hashlib
import json
import time
from uuid import uuid4
from sqlalchemy import select,insert,update,func,and_
from . import store as s

SCHEMA='questlog.handoff-review-description.v1'
CONTEXT='questlog.handoff-review-context.v1'
TARGETS=('server_a','server_b','desktop','addon','none')
FIELDS={'schema','artifact_sha256','handoff_id','title','summary','publisher','recipients','kind','requested_action',
    'target','install_location','changes','prerequisites','restart_impact','rollback','reported_status','related','proposed_command'}
KINDS=('action_request','receipt','report','documentation')
EXTRACTOR_VERSION=4


def document_facts(text):
    """Literal document excerpts, not generated instructions or approval authority."""
    import re
    paragraphs=[];current=[];fenced=False;headings=[];facts={}
    for line in text.splitlines():
        if line.strip().startswith('```'):
            fenced=not fenced
            if current:paragraphs.append(' '.join(current));current=[]
            continue
        if fenced:continue
        inline=re.match(r'^(From|Sender|Publisher):\s*(.+?)\.\s*(Recipients?|Audience|To):\s*(.+)$',line,re.I)
        if inline:
            facts[inline.group(1).lower()]=inline.group(2).strip()[:100]
            facts[inline.group(3).lower()]=inline.group(4).strip().rstrip('.')[:500]
            continue
        heading=re.match(r'^#{1,6}\s+(.+)',line)
        if heading:
            headings.append(heading.group(1)[:200])
            if current:paragraphs.append(' '.join(current));current=[]
            continue
        match=re.match(r'^(From|Sender|Publisher|Recipients?|Audience|To|Status|Target|Install location|Working directory):\s*(.+)$',line,re.I)
        if match:
            key=match.group(1).lower();value=match.group(2)
            if key in ('recipient','recipients','audience','to'):
                value=re.split(r'\.\s+Purpose:\s*',value,maxsplit=1,flags=re.I)[0]
            facts[key]=value[:500];continue
        if not line.strip():
            if current:paragraphs.append(' '.join(current));current=[]
        else:current.append(line.strip())
    if current:paragraphs.append(' '.join(current))
    facts['summary']='\n\n'.join(paragraphs)[:1200]
    facts['headings']=headings[:16]
    return facts


def enabled(db):
    row=db.execute(select(s.events.c.action).where(s.events.c.review_id=='policy',
        s.events.c.action.in_(['context_enable','context_disable'])).order_by(s.events.c.revision.desc()).limit(1)).first()
    return bool(row and row[0]=='context_enable')


def configure(db,value):
    db.execute(select(s.policy).where(s.policy.c.id=='handoffs').with_for_update()).mappings().one()
    revision=(db.execute(select(func.max(s.events.c.revision)).where(s.events.c.review_id=='policy')).scalar() or 0)+1
    s.audit(db,{'id':'policy','revision':revision},'context_enable' if value else 'context_disable')
    return {'context_enabled':bool(value),'execution_supported':False}


def safe_text(value,maximum):
    # Accept ordinary Windows line endings without normalizing the hashed bytes.
    # Bare CR, other control characters and bidi overrides remain prohibited.
    return isinstance(value,str) and len(value)<=maximum and not any((ord(c)<32 and c not in '\n\t') or ord(c)==127
        or 0x202A<=ord(c)<=0x202E or 0x2066<=ord(c)<=0x2069 for c in value.replace('\r\n','\n'))


def no_secrets(text):
    from scripts.security.check_staged_secrets import scan_lines
    return not scan_lines(('handoff-document.txt',n,line) for n,line in enumerate(text.splitlines(),1))


def validate_descriptor(value,sha):
    s.require(isinstance(value,dict) and set(value)==FIELDS,'invalid_handoff_description')
    s.require(value['schema']==SCHEMA and value['artifact_sha256']==sha,'description_not_bound_to_artifact')
    for key,size in (('handoff_id',100),('title',200),('summary',1200),('publisher',100),('install_location',400),
        ('restart_impact',600),('rollback',1000),('reported_status',120),('proposed_command',4000)):
        s.require(safe_text(value[key],size),'invalid_handoff_description')
    s.require(value['kind'] in KINDS and value['target'] in TARGETS and value['requested_action'] in
        ('install','activate','restart','rollback','update','review_only','implement','test','package','acknowledge'),'invalid_handoff_description')
    for key in ('recipients','changes','prerequisites'):
        s.require(isinstance(value[key],list) and len(value[key])<=12 and all(safe_text(v,500) for v in value[key]),'invalid_handoff_description')
    s.require(isinstance(value['related'],list) and len(value['related'])<=16,'invalid_handoff_description')
    for item in value['related']:
        s.require(isinstance(item,dict) and set(item)=={'artifact_sha256','label'} and safe_text(item['label'],200)
            and __import__('re').fullmatch('[a-f0-9]{64}',item['artifact_sha256']),'invalid_related_artifact')
    s.require(no_secrets(json.dumps(value,ensure_ascii=False,indent=2)),'description_withheld_possible_credentials')
    return value


def interpret(sha,value):
    s.require(isinstance(value,dict) and {'document','descriptor'}<=set(value)<= {'document','descriptor','publication','intent','support','support_proof'},'invalid_context_response')
    doc=value['document'];s.require(isinstance(doc,dict) and set(doc)=={'state','text','sha256'},'invalid_context_response')
    s.require(doc['state'] in ('available','not_text','too_large','changed','unavailable'),'invalid_context_response')
    text=doc['text'];errors=[];description=None;kind='unknown';reported=None;document_title=None;declared_publisher=None;declared_recipients=[]
    summary=None;sections=[];document_target=None;location=None;non_installable=False
    if doc['state']=='available':
        s.require(safe_text(text,24576) and len(text.encode())<=24576 and hashlib.sha256(text.encode()).hexdigest()==sha
            and doc['sha256']==sha,'document_hash_mismatch')
        if not no_secrets(text):text=None;errors.append('Document withheld: possible credentials.')
        elif text.lstrip().startswith('{'):
            try:
                data=s.decode(text)
                if isinstance(data,dict):kind='documentation'
                if (isinstance(data,dict) and isinstance(data.get('properties'),dict)
                        and isinstance(data['properties'].get('schema'),dict)
                        and data['properties']['schema'].get('const')==SCHEMA
                        and data.get('type')=='object' and '$schema' in data):
                    document_title='Handoff publisher description format'
                    summary='Developer reference: use this JSON schema to validate the sender instructions attached to each handoff. Review and update the publisher validation; this file is not an installer.'
                # Only explicit machine-schema claims classify a receipt. File names do not.
                receipt_schema=data.get('schema','') if isinstance(data,dict) else ''
                if receipt_schema=='alfador.ffxiv.world-peer-installation.v1' and data.get('role') in ('desktop','addon') and data.get('installed') is True:
                    kind='receipt';declared_publisher='Desktop' if data['role']=='desktop' else 'FFXIV add-on'
                    document_target=data['role']
                    document_title=declared_publisher+' installation receipt';reported='Publisher reports installed; runtime not independently verified here.'
                if isinstance(receipt_schema,str) and any(part in receipt_schema for part in ('.installation.','.compatibility.','.activation.','.readiness.')):
                    if data.get('installed') is True or data.get('installed_verified') is True or data.get('status')=='passed':
                        kind='receipt';reported='Publisher reports: '+(data['status'] if safe_text(data.get('status'),120) else 'installed')
                if isinstance(data,dict):
                    if safe_text(data.get('status'),120):reported=data['status']
                    for key in ('summary','description','note'):
                        if safe_text(data.get(key),1200) and data[key]:summary=data[key];break
                    if kind=='receipt' and not summary:summary=document_title or 'Publisher supplied verification/installation evidence; no new installation is requested.'
                    sender=data.get('sender')
                    if safe_text(sender,100):declared_publisher=sender
                    recipients=data.get('recipients')
                    if isinstance(recipients,list) and len(recipients)<=12 and all(safe_text(v,200) for v in recipients):declared_recipients=recipients
                if receipt_schema=='alfador.ffxiv.activity-queue-capability-evidence.v1' and data.get('installed') is False and data.get('activated') is False:
                    kind='report';document_title='FFXIV activity and queue capability report'
                    non_installable=True
                    summary='Source-candidate capability and test evidence. The publisher reports no installation or activation; native in-game verification is not established.'
            except (ValueError,TypeError):pass
        else:
            import re
            facts=document_facts(text);summary=facts['summary'];sections=facts['headings'];kind='documentation'
            reported=facts.get('status');location=facts.get('install location') or facts.get('working directory')
            lines=text.splitlines()
            if lines and lines[0].lstrip().startswith('#'):document_title=lines[0].lstrip('# ').strip()[:200]
            declared_publisher=facts.get('from') or facts.get('sender') or facts.get('publisher')
            recipient=facts.get('recipients') or facts.get('recipient') or facts.get('audience') or facts.get('to')
            if recipient:declared_recipients=[part.strip().rstrip('.') for part in re.split('[;,]',recipient) if part.strip()]
    else:text=None
    # Bounded companion evidence can supply explicit routing, but never approval.
    support=value.get('support');proof=value.get('support_proof')
    if support is not None and proof is not None:
        try:
            for part,limit in ((support,24576),(proof,12288)):
                s.require(isinstance(part,dict) and set(part)=={'state','text','sha256','name'} and part['state']=='available'
                    and safe_text(part['text'],limit) and len(part['text'].encode())<=limit
                    and hashlib.sha256(part['text'].encode()).hexdigest()==part['sha256'],'invalid_supporting_document')
            import re
            pairs=[]
            for line in proof['text'].splitlines():
                match=re.fullmatch(r'([a-f0-9]{64})  ([A-Za-z0-9][A-Za-z0-9._-]{0,199})',line)
                s.require(match is not None,'invalid_supporting_checksum');pairs.append(match.groups())
            s.require(len(pairs)<=16 and len({name for _,name in pairs})==len(pairs)
                and (sha,proof['name']) in pairs and (support['sha256'],support['name']) in pairs
                and no_secrets(support['text']) and no_secrets(proof['text']),'supporting_hash_mismatch')
            facts=document_facts(support['text'])
            if not declared_publisher:declared_publisher=facts.get('sender') or facts.get('publisher') or facts.get('from')
            recipient=facts.get('recipients') or facts.get('recipient') or facts.get('audience') or facts.get('to')
            if not declared_recipients and recipient:declared_recipients=[part.strip().rstrip('.') for part in re.split('[;,]',recipient) if part.strip()]
        except (s.Rejected,ValueError,TypeError):errors.append('Companion routing document could not be matched to this artifact checksum.')
    legacy=value.get('intent')
    if legacy is not None:
        try:
            s.require(isinstance(legacy,dict) and set(legacy)=={'state','text','sha256'} and legacy['state']=='available'
                and safe_text(legacy['text'],12288) and len(legacy['text'].encode())<=12288
                and hashlib.sha256(legacy['text'].encode()).hexdigest()==legacy['sha256'],'invalid_source_intent')
            intent=s.decode(legacy['text'])
            fields={'schema','artifact','sha256','sender_team','recipients','kind','intention','instructions','targets','expected_response',
                'status','supersedes','auto_execute','installation_available','approval_boundary','rollback','next_owner'}
            s.require(isinstance(intent,dict) and set(intent)==fields and intent['schema']=='alfador.handoff-intent.candidate.v1'
                and intent['sha256']==sha and intent['kind']=='implementation_request' and intent['status']=='source_only'
                and intent['auto_execute'] is False and intent['installation_available'] is False,'source_intent_not_noninstallable')
            for key in ('artifact','sender_team','intention','instructions','expected_response','approval_boundary','rollback','next_owner'):
                s.require(safe_text(intent[key],1200) and bool(intent[key]),'invalid_source_intent')
            for key in ('recipients','targets'):
                s.require(isinstance(intent[key],list) and len(intent[key])<=12 and all(safe_text(item,500) for item in intent[key]),'invalid_source_intent')
            s.require(no_secrets(legacy['text']),'source_intent_withheld')
            non_installable=True
            if kind=='unknown':
                kind='documentation';document_title=('Source review: '+intent['artifact'])[:200];summary=intent['intention']
                declared_publisher=intent['sender_team'];declared_recipients=intent['recipients'];reported='Source only — not an installer'
                location='\n'.join(intent['targets'])
        except (s.Rejected,ValueError,TypeError):errors.append('Legacy intent did not verify as a hash-bound source-only request; it cannot authorize installation.')
    intrinsic_receipt=kind=='receipt'
    if doc['state'] in ('changed','unavailable','too_large'):errors.append('Document is missing, changed, or too large to verify. Request a bounded handoff.')
    sidecar=value['descriptor']
    publication=value.get('publication')
    if publication is not None:
        try:
            s.require(isinstance(publication,dict) and set(publication)=={'state','text','sha256'} and publication['state']=='available'
                and safe_text(publication['text'],12288) and hashlib.sha256(publication['text'].encode()).hexdigest()==publication['sha256'],'invalid_publication')
            source=s.decode(publication['text'])
            s.require(isinstance(source,dict) and source.get('schema')=='alfador.shared-handoff.v1' and source.get('sha256')==sha
                and no_secrets(publication['text']),'invalid_publication')
            if not declared_publisher and safe_text(source.get('source_team'),100):declared_publisher=source['source_team']
            recipients=source.get('recipients')
            if not declared_recipients and isinstance(recipients,list) and len(recipients)<=12 and all(safe_text(v,200) for v in recipients):declared_recipients=recipients
            if not summary and safe_text(source.get('note'),1200):summary=source['note']
        except (s.Rejected,ValueError,TypeError):errors.append('Publication metadata could not be verified for this file.')
    if sidecar is not None:
        try:
            s.require(isinstance(sidecar,dict) and set(sidecar)=={'state','text','sha256'} and sidecar['state']=='available'
                and safe_text(sidecar['text'],12288) and len(sidecar['text'].encode())<=12288
                and hashlib.sha256(sidecar['text'].encode()).hexdigest()==sidecar['sha256'],'invalid_description_file')
            description=validate_descriptor(s.decode(sidecar['text']),sha);kind=description['kind'];reported=description['reported_status'] or reported
            if intrinsic_receipt and kind=='action_request':
                kind='receipt';errors.append('This artifact is an installation receipt, not an installable package.')
            if non_installable and kind=='action_request' and description['requested_action'] not in ('review_only','implement','test','package'):
                kind='documentation';errors.append('Source-only evidence conflicts with the requested installation/action. A reviewed installable release is required.')
        except (s.Rejected,ValueError,TypeError):errors.append('Publisher description is invalid or does not match this file.')
    if description is None and kind not in ('receipt','documentation','report'):
        errors.append('Publisher has not supplied a complete review description. Do not guess who should install this or where.')
    missing=[]
    if description:
        for key in ('title','summary','publisher','recipients'):
            if not description[key]:missing.append(key)
        if kind=='action_request':
            for key in ('install_location','changes','prerequisites','restart_impact','rollback','proposed_command'):
                if not description[key]:missing.append(key)
            if description['target']=='none':missing.append('target')
            if description['requested_action']=='acknowledge':missing.append('installation_action')
            if description['reported_status'].lower() in ('installed','superseded','withdrawn'):missing.append('not_a_current_installation_request')
    else:missing=[] if kind in ('documentation','report','receipt') else ['publisher_description']
    return {'schema':CONTEXT,'extractor_version':EXTRACTOR_VERSION,'artifact_sha256':sha,'description':description,'kind':kind,'reported_status':reported,
        'document_summary':summary,'document_sections':sections,'document_target':document_target,'document_location':location,
        'document_text':text,'document_state':doc['state'],'errors':errors,'missing_fields':missing,
        'document_title':document_title,'declared_publisher':declared_publisher,'declared_recipients':declared_recipients,
        'approval_ready':bool(description and kind=='action_request' and not missing and not errors),
        'delivery_source':'Server B inbox over authenticated SSH','publisher_identity':'publisher-declared; not device attestation',
        'runtime_installation_verified':False,'execution_supported':False}


def latest(db,ids):
    if not ids:return {}
    version=select(s.events.c.review_id,func.max(s.events.c.revision).label('revision')).where(
        s.events.c.action=='context_received',s.events.c.review_id.in_(ids)).group_by(s.events.c.review_id).subquery()
    rows=db.execute(select(s.events).join(version,and_(s.events.c.review_id==version.c.review_id,
        s.events.c.revision==version.c.revision)).where(s.events.c.action=='context_received')).mappings().all()
    result={}
    for row in rows:
        data=s.decode(row['plan_json']);data['context_digest']=s.digest(data);data['read_at']=row['created_at'];result[row['review_id']]=data
    return result


def save(db,identity,sha,value):
    s.require(isinstance(value,dict) and value.get('schema')==CONTEXT and value.get('artifact_sha256')==sha,'invalid_context')
    row=db.execute(select(s.reviews).where(s.reviews.c.id==identity).with_for_update()).mappings().one();row=dict(row)
    s.require(row['sha256']==sha,'artifact_changed',409)
    previous=latest(db,[identity]).get(identity)
    same=False
    if previous:
        stable={k:v for k,v in previous.items() if k not in ('read_at','context_digest')}
        same=s.digest(stable)==s.digest(value)
    if row['status'] in ('superseded','receipt_recorded'):return False
    if not same and row['status'] in ('approved','ready'):
        s.audit(db,row,'context_invalidated_plan')
    changes={'revision':row['revision']+1}
    if not same:
        changes.update(plan_json=None,plan_digest=None,approved_by=None,approval_expires_at=None)
        if row['status'] not in ('rejected','acknowledged') or value['kind']=='action_request':changes['status']='pending_review'
    db.execute(update(s.reviews).where(s.reviews.c.id==identity).values(**changes))
    encoded=json.dumps(value,ensure_ascii=False,separators=(',',':'));s.require(len(encoded.encode())<=60000,'context_too_large')
    db.execute(insert(s.events).values(id=str(uuid4()),review_id=identity,action='context_received',actor_id=None,
        revision=changes['revision'],plan_json=encoded,plan_digest=None,created_at=int(time.time())))
    return True


def request_refresh(db,row,actor=None):
    revision=row['revision']+1
    db.execute(update(s.reviews).where(s.reviews.c.id==row['id']).values(revision=revision))
    s.audit(db,{**dict(row),'revision':revision},'context_refresh_requested',actor)
    return {**dict(row),'revision':revision}


def attach(db,values):
    data=latest(db,[row['id'] for row in values]) if enabled(db) else {}
    for row in values:
        row['context']=data.get(row['id'])
        row['approval_context_ready']=bool(row['context'] and row['context']['approval_ready'])
    return values


def enrich():
    from app.alfador_tracker.database import session
    from . import transport
    with session() as db:
        if not enabled(db):return {'context_enabled':False}
        last=select(s.events.c.review_id,func.max(s.events.c.revision).label('revision')).where(
            s.events.c.action.in_(['context_received','context_refresh_requested'])).group_by(s.events.c.review_id).subquery()
        checkpoint=select(s.events.c.review_id,s.events.c.action,s.events.c.plan_json,s.events.c.created_at).join(last,and_(s.events.c.review_id==last.c.review_id,
            s.events.c.revision==last.c.revision)).where(s.events.c.action.in_(['context_received','context_refresh_requested'])).subquery()
        from . import supporting
        rows=db.execute(select(s.reviews).outerjoin(checkpoint,s.reviews.c.id==checkpoint.c.review_id).where(
            supporting.visible(),
            s.reviews.c.status.notin_(['rejected','superseded']),
            (checkpoint.c.action.is_(None))|(checkpoint.c.action=='context_refresh_requested')|
            checkpoint.c.plan_json.notlike('%"extractor_version":'+str(EXTRACTOR_VERSION)+'%')|
            ((checkpoint.c.plan_json.like('%"document_state":"unavailable"%')) & (checkpoint.c.created_at<int(time.time())-300))
            ).order_by(s.reviews.c.created_at,s.reviews.c.id).limit(8)).mappings().all()
    processed=0;started=time.monotonic()
    for row in rows:
        if time.monotonic()-started>=20:break
        try:value=interpret(row['sha256'],transport.fetch_context(row['path'],row['sha256']))
        except Exception:
            value=interpret(row['sha256'],{'document':{'state':'unavailable','text':None,'sha256':None},'descriptor':None})
        with session() as db:
            if not enabled(db):break
            processed+=int(save(db,row['id'],row['sha256'],value))
    from . import core_installs
    return {'context_enabled':True,'documents_read':processed,'artifact_execution':False,
            'core_install_preparation':core_installs.poll()}


def approval_guard(db,row,plan):
    if not enabled(db):return None
    current=latest(db,[row['id']]).get(row['id'])
    s.require(current is not None and current.get('approval_ready') is True,'complete_publisher_context_required',409)
    description=current['description']
    s.require(plan['target']==description['target'] and plan['action']==description['requested_action']
        and plan['command']==description['proposed_command'],'plan_target_action_or_command_mismatch',409)
    return current['context_digest']
