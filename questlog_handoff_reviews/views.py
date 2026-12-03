"""Browser-only decisions: existing dual-admin authorization, CSRF and owner allowlist."""
import json
import time
from functools import wraps
from django.http import JsonResponse
from django.urls import path
from django.views.decorators.http import require_http_methods
from django.views.decorators.cache import never_cache
from app.questlog_web.helpers import web_admin_required
from app.alfador_tracker.database import session
from sqlalchemy import select,func,case,and_,or_
from . import store as s,context,bridge,supporting,execution


def guarded(methods):
    def decorate(fn):
        @never_cache
        @web_admin_required
        @require_http_methods(methods)
        @wraps(fn)
        def call(request,*args,**kwargs):
            try:
                s.require(not getattr(request.web_user,'is_disabled',False),'not_permitted',403)
                with session() as db:
                    s.authorized(db,request.web_user.id)
                    value=fn(db,request,*args,**kwargs)
                response=JsonResponse(value)
            except s.Rejected as error:response=JsonResponse({'error':error.code},status=error.status)
            except Exception:response=JsonResponse({'error':'handoff_review_unavailable'},status=503)
            response['Cache-Control']='private, no-store';response['Referrer-Policy']='no-referrer'
            return response
        return call
    return decorate


@guarded(['GET'])
def listing(db,request):
    s.require(set(request.GET)<={'selected','offset','view'} and all(len(request.GET.getlist(key))==1 for key in request.GET))
    offset=request.GET.get('offset','0')
    s.require(offset.isascii() and offset.isdecimal() and len(offset)<=7 and int(offset)<=1000000)
    offset=int(offset)
    view=request.GET.get('view','all');s.require(view in ('all','pending','approved','completed','acked','rejected','bridge','stalled'),'invalid_review_view')
    now=int(time.time())
    completions=execution.verified_completions(db)
    completed=s.reviews.c.id.in_(list(completions))
    approved=and_(s.reviews.c.status=='approved',s.reviews.c.approval_expires_at>now,~completed)
    acked=s.reviews.c.status=='acknowledged'
    rejected=s.reviews.c.status.in_(['rejected','revoked','superseded'])
    visible=supporting.visible()
    # SQL NULL approval expiry is expired/unauthorized, not a missing row.
    pending=and_(visible,or_(s.reviews.c.status.not_in(['acknowledged','approved','rejected','revoked','superseded']),
        and_(s.reviews.c.status=='approved',~completed,or_(s.reviews.c.approval_expires_at.is_(None),s.reviews.c.approval_expires_at<=now))))
    live_ids,stalled_ids=bridge.queue_ids(db,visible,completions,now)
    buckets={'all':visible,'pending':pending,'approved':and_(visible,approved),'completed':and_(visible,completed),'acked':and_(visible,acked),
        'rejected':and_(visible,rejected),'bridge':s.reviews.c.id.in_(live_ids),'stalled':s.reviews.c.id.in_(stalled_ids)}
    chosen=None
    selected=request.GET.get('selected')
    if selected:
        from uuid import UUID
        try:s.require(str(UUID(selected))==selected)
        except ValueError:raise s.Rejected('invalid_selection') from None
        chosen=db.execute(select(s.reviews).where(s.reviews.c.id==selected)).mappings().first()
        if chosen and supporting.parent(chosen['path']):
            chosen=db.execute(select(s.reviews).where(s.reviews.c.path==supporting.parent(chosen['path']))
                .order_by(s.reviews.c.created_at.desc(),s.reviews.c.id).limit(1)).mappings().first()
            selected=chosen['id'] if chosen else None
        if chosen and chosen['status']=='receipt_recorded':chosen=None
        if chosen and view in ('bridge','stalled'):
            chosen=chosen if chosen['id'] in (live_ids if view=='bridge' else stalled_ids) else None
        if chosen and view not in ('all','bridge','stalled'):
            state='completed' if chosen['id'] in completions else s.public(chosen,now)['status']
            view='acked' if state=='acknowledged' else state if state in ('approved','completed') else 'rejected' if state in ('rejected','revoked','superseded') else 'pending'
    rank=case((s.reviews.c.status.in_(['pending_review','ready']),0),else_=1)
    counts={key:db.execute(select(func.count()).select_from(s.reviews).where(buckets[key])).scalar_one() for key in ('pending','approved','completed','acked','rejected')}
    counts.update(bridge=len(live_ids),stalled=len(stalled_ids))
    total=counts[view] if view in counts else db.execute(select(func.count()).select_from(s.reviews).where(buckets[view])).scalar_one()
    if view in ('bridge','stalled') and offset>=total:offset=0
    rows=db.execute(select(s.reviews).where(buckets[view]).order_by(rank,s.reviews.c.created_at.desc(),s.reviews.c.id).limit(50).offset(offset)).mappings().all()
    values=[s.public(row,now) for row in rows]
    if chosen:
        values=[row for row in values if row['id']!=selected]
        values.insert(0,s.public(chosen,now))
    policy=db.execute(select(s.policy).where(s.policy.c.id=='handoffs')).mappings().one()
    return {'reviews':execution.attach(db,bridge.attach(db,context.attach(db,supporting.attach(db,values))),completions=completions),'selected_id':chosen['id'] if chosen else None,'pending_count':counts['pending'],'counts':counts,'view':view,'limit':50,'execution_supported':False,
        'context_enabled':context.enabled(db),
        'offset':offset,'total':total,'has_more':offset+50<total,
        'monitor_enabled':bool(policy['enabled']),'last_poll_at':policy['last_poll_at'],
        'rejected_metadata_rows':policy['rejected_total']}


@guarded(['POST'])
def change(db,request,identity):
    s.require(len(request.body)<=8192,'request_too_large',413)
    s.require(request.content_type=='application/json','json_required',415)
    try:
        data=s.decode(request.body)
    except ValueError:raise s.Rejected('invalid_json') from None
    return apply_decision(db, request.web_user.id, identity, data)


def apply_decision(db, owner_id, identity, data):
    """Apply the same review and dispatcher checks from either owner UI."""
    if isinstance(data,dict) and data.get('action')=='retry_delivery':
        s.require(set(data)=={'action','decision_id'},'invalid_delivery_retry')
        return bridge.retry_delivery(db,str(identity),data['decision_id'])
    from questlog_dispatcher import state as dispatch_state,workflow
    initialized=dispatch_state.latest(db,'dispatcher_policy',dispatch_state.SEED,required=False)
    # Same lock order as bind_review: queue lock, then handoff row. Decisions
    # and their corresponding queue transition commit or roll back together.
    if initialized:dispatch_state.lock(db)
    if isinstance(data,dict) and data.get('action')=='prepare_document_review':
        s.require(initialized and set(data)=={'action','expected_revision','sha256','worker_id','scope'},
                  'invalid_document_review_binding')
        task=workflow.prepare_document_review(db,str(identity),data['expected_revision'],data['sha256'],
            data['worker_id'],data['scope'],owner_id)
        return {'task_id':task['id'],'execution_supported':False}
    if isinstance(data,dict) and data.get('action')=='bind_continuation':
        s.require(initialized and isinstance(data.get('continuation'),dict) and set(data)=={
            'action','expected_revision','plan_digest','candidate','continuation'},'invalid_continuation_binding')
        task=workflow.bind_review(db,str(identity),data['expected_revision'],data['plan_digest'],
            data['candidate'],owner_id,continuation=data['continuation'])
        return {'task_id':task['id'],'execution_supported':False}
    sender_action=isinstance(data,dict) and data.get('action') in ('approve_sender','start_work')
    result=execution.approve_sender(db,str(identity),data,owner_id) if sender_action else s.decision(db,owner_id,str(identity),data)
    # Decision validation happens first; a readiness rejection rolls the whole
    # transaction back, including its attempted approval/audit event.
    if data.get('action')=='approve':execution.require_approvable(db,result)
    if initialized:workflow.review_decision(db,result,'approve' if sender_action else data['action'],owner_id,
        data.get('reason',''),data.get('continuation_digest'))
    return {'review':result,'execution_supported':False}


@guarded(['GET'])
def history(db,request,identity):
    row=db.execute(select(s.reviews.c.id).where(s.reviews.c.id==str(identity))).first()
    s.require(row is not None,'not_found',404)
    rows=db.execute(select(s.events).where(s.events.c.review_id==str(identity)).order_by(s.events.c.created_at.desc(),s.events.c.id).limit(100)).mappings().all()
    total=db.execute(select(func.count()).select_from(s.events).where(s.events.c.review_id==str(identity))).scalar_one()
    values=[]
    for row in rows:
        value={key:row[key] for key in ('id','action','actor_id','revision','plan_digest','created_at')}
        payload=s.decode(row['plan_json']) if row['plan_json'] else None
        value['context']=payload if isinstance(payload,dict) and payload.get('schema')==context.CONTEXT else None
        value['followup']=payload if isinstance(payload,dict) and row['action'] in ('decision_dispatched','decision_route_needed','decision_delivery_failed','team_response',bridge.ARCHIVED) else None
        value['plan']=None if value['context'] or value['followup'] else payload;values.append(value)
    return {'events':values,'limit':100,'truncated':total>len(values),'execution_supported':False}


urlpatterns=[path('api/admin/handoff-reviews/',listing),path('api/admin/handoff-reviews/<uuid:identity>/',change),
    path('api/admin/handoff-reviews/<uuid:identity>/history/',history)]
