"""Separate worker/public-key boundary and existing human Admin/CSRF boundary."""
import time,math
from django.http import JsonResponse
from django.urls import path
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache
from django.core.cache import cache
from sqlalchemy import select, func
from app.alfador_tracker.database import session
from questlog_handoff_reviews import store as h
from questlog_handoff_reviews.views import guarded
from . import state as s,wire as w,service,auth,workflow,operator_wait,receipts

def response(value,status=200):
    result=JsonResponse(value,status=status)
    result['Cache-Control']='private, no-store';result['Referrer-Policy']='no-referrer'
    result['X-Content-Type-Options']='nosniff'
    # Additive HTTP metadata: legacy JSON schemas and discovery pins stay intact.
    result['X-QuestLog-Validation-Clock']='request-start-monotonic-v1'
    if value.get('execution_authorized') is True and not value.get('replayed'):
        until=value.get('valid_until')
        remaining=until-time.time() if type(until) is int else -1
        result['X-QuestLog-Validation-Remaining-Seconds']=str(math.floor(remaining) if 0<remaining<=15 else 0)
    if status==429:result['Retry-After']='10'
    return result

@never_cache
def manifest(request):
    if request.method!='GET':return response({'error':'method_not_allowed'},405)
    try:
        with session() as db:p=s.latest(db,'dispatcher_policy',s.SEED,required=False)
        return response({'schema':'questlog.dispatcher.manifest.v1','version':'1.0.0','implemented':True,
            'enabled':bool(p and p['enabled']),'worker_path':w.WORKER_PATH,'openapi_url':'/api/v1/questlog-dispatcher/openapi/',
            'authentication':'per_worker_ed25519_signature','cookie_or_legacy_fallback':False,
            'development_actions':list(w.DEVELOPMENT),'separate_approval_actions':list(w.PRIVILEGED),
            'lease_seconds':60,'validation_seconds':15,'signature_clock_skew_seconds':60,
            'request_bytes':16000,'registration_capacity':1000,'task_capacity':1000,
            'remote_worker_installation_verified_by_manifest':False})
    except Exception:return response({'error':'dispatcher_temporarily_unavailable'},503)

@never_cache
def openapi(request):
    if request.method!='GET':return response({'error':'method_not_allowed'},405)
    from .contracts import openapi as document
    return response(document())

@csrf_exempt
@require_POST
@never_cache
def worker(request):
    try:
        h.require(request.content_type=='application/json','json_required',415)
        h.require(len(request.body)<=16000,'dispatcher_request_too_large',413)
        data=h.decode(request.body);w.closed(data,('version','operation','operation_id','payload'))
        h.require(data['version'] in (w.VERSION,workflow.VERSION,operator_wait.VERSION,receipts.VERSION),'unsupported_dispatcher_version')
        w.identifier(data['operation_id'])
        allowed=('feedback','feedback_received','plan_revision','propose','procedure_started','procedure_step','procedure_report','procedure_status','procedure_resume','procedure_resolve') if data['version']==workflow.VERSION else ('poll','status','claim','validate','reserve_dispatch','heartbeat','started','report','reconcile','follow_on')
        if data['version']==operator_wait.VERSION:allowed=('wait','status','begin','complete')
        if data['version']==receipts.VERSION:allowed=('deliver','read_review_document')
        h.require(data['operation'] in allowed,'unknown_dispatcher_operation')
        # Bound verification work without trusting forwarded/client-selected IPs.
        import hashlib
        bucket=hashlib.sha256(str(request.META.get('REMOTE_ADDR','')).encode()).hexdigest()
        key='dispatcher-request:'+bucket+':'+str(int(time.time())//60)
        if cache.add(key,1,timeout=65):count=1
        else:count=cache.incr(key)
        h.require(count<=180,'dispatcher_rate_limited',429)
        with session() as db:
            worker_id=auth.authenticate(db,request,request.body)
            runner=receipts.run if data['version']==receipts.VERSION else operator_wait.run if data['version']==operator_wait.VERSION else workflow.run if data['version']==workflow.VERSION else service.run
            result=runner(db,worker_id,data['operation'],data['operation_id'],data['payload'])
            import json
            h.require(len(json.dumps({'version':w.VERSION,**result}).encode())<=65536,'dispatcher_reply_too_large',413)
        return response({'version':data['version'],**result})
    except h.Rejected as error:return response({'error':error.code},error.status)
    except Exception:return response({'error':'dispatcher_temporarily_unavailable'},503)

@guarded(['GET','POST'])
def admin(db,request):
    if request.method=='GET':
        p=s.latest(db,'dispatcher_policy',s.SEED,required=False)
        if p is None:return {'version':w.VERSION,'initialized':False,'policy':None,'workers':[],'tasks':[]}
        workers=s.all_latest(db,'dispatcher_worker');now=int(time.time())
        # Native workers use claim/status/feedback while idle, not legacy poll.
        # Derive contact from authenticated requests without changing their
        # registration revision or binding simply to draw an online indicator.
        if workers:
            contacts=dict(db.execute(select(h.events.c.review_id,func.max(h.events.c.created_at)).where(
                h.events.c.action=='dispatcher_nonce',h.events.c.review_id.in_([item['id'] for item in workers]))
                .group_by(h.events.c.review_id)).all())
            for item in workers:item['last_seen_at']=max(item['last_seen_at'],contacts.get(item['id'],0))
        tasks=s.all_latest(db,'dispatcher_task')
        failed_ids=[task['id'] for task in tasks if task['state']=='failed']
        reviewed=set(db.execute(select(h.events.c.review_id,h.events.c.revision).where(
            h.events.c.action=='dispatcher_failure_ack',h.events.c.review_id.in_(failed_ids))).all()) if failed_ids else set()
        for task in tasks:
            task['failure_acknowledged']=(task['id'],task['revision']) in reviewed
            task['workflow']=workflow.metadata(db,task['id'])
            task['procedure']=s.latest(db,'dispatcher_procedure',task['id'],required=False)
            task['operator_wait']=operator_wait.get(db,task['id'])
            task['delivered_artifacts']=receipts.metadata(db,task['id'],task=task)
            worker=next((item for item in workers if item['id']==task['worker_id']),None)
            task['display_state']='awaiting_follow_on_approval' if task['follow_on_id'] and s.latest(db,'dispatcher_task',task['follow_on_id'])['state']=='pending_approval' else task['state']
            if task['state']=='queued' and (not worker or not worker['enabled'] or now-worker['last_seen_at']>120):task['display_state']='waiting_for_device'
            if task['state']=='queued' and worker and task['action']!='review' and not worker['verification_sha256']:
                task['display_state']='waiting_for_runner_verification'
            blocked=[identity for identity in task['dependencies'] if s.latest(db,'dispatcher_task',identity)['state'] in ('failed','cancelled')]
            task['blocking_dependencies']=blocked
            if task['state']=='queued' and blocked:task['display_state']='blocked_dependency'
            if task['operator_wait'] and task['state'] not in w.TERMINAL:
                if task['operator_wait']['state']=='waiting':task['display_state']='waiting_for_operator'
                elif task['operator_wait']['state']=='released':task['display_state']='waiting_for_operator_terminal'
        return {'version':w.VERSION,'policy':p,'workers':[s.public_worker(item) for item in workers],
            'tasks':sorted(tasks,key=lambda task:task['queue_order'])[-100:],'remote_execution_verified':False}
    h.require(request.content_type=='application/json' and len(request.body)<=16000,'invalid_dispatcher_admin_request')
    data=h.decode(request.body);h.require(isinstance(data,dict),'invalid_dispatcher_admin_request')
    operation=data.get('operation');owner=request.web_user.id
    if operation=='register':
        w.closed(data,('operation','registration','expected_revision'))
        h.require(owner==s.policy(db)['owner_id'],'wrong_dispatcher_owner',403)
        return {'worker':s.public_worker(service.register(db,data['registration'],data['expected_revision']))}
    if operation=='assign':
        w.closed(data,('operation','task'));return {'task':service.create(db,data['task'],owner)}
    if operation=='resume_operator':
        w.closed(data,('operation','task_id','expected_revision','expected_wait_revision'))
        return operator_wait.resume(db,data['task_id'],data['expected_revision'],data['expected_wait_revision'],owner)
    if operation=='set_worker_enabled':
        w.closed(data,('operation','worker_id','expected_revision','enabled'));s.lock(db)
        h.require(owner==s.policy(db)['owner_id'] and type(data['enabled']) is bool,'not_permitted',403)
        current=service.registered(db,w.identifier(data['worker_id']))
        h.require(type(data['expected_revision']) is int and current['revision']==data['expected_revision'],'registration_revision_conflict',409)
        return {'worker':s.public_worker(s.bump(db,'dispatcher_worker',current,enabled=data['enabled']))}
    if operation=='acknowledge_failure':
        w.closed(data,('operation','task_id','expected_revision'))
        return {'task':service.acknowledge_failure(db,data['task_id'],data['expected_revision'],owner)}
    if operation in ('approve','cancel'):
        w.closed(data,('operation','task_id','expected_revision'))
        fn=(workflow.approve if workflow.metadata(db,data['task_id']) else service.approve) if operation=='approve' else service.cancel
        return {'task':fn(db,data['task_id'],data['expected_revision'],owner)}
    raise h.Rejected('unknown_dispatcher_admin_operation')

@guarded(['POST'])
def workflow_admin(db,request):
    h.require(request.content_type=='application/json' and len(request.body)<=16000,'invalid_workflow_request')
    data=h.decode(request.body);h.require(isinstance(data,dict),'invalid_workflow_request')
    operation=data.get('operation');owner=request.web_user.id
    if operation=='bind_review':
        w.closed(data,('operation','review_id','expected_review_revision','plan_digest','candidate'))
        task=workflow.bind_review(db,data['review_id'],data['expected_review_revision'],data['plan_digest'],data['candidate'],owner)
    elif operation=='reject':
        w.closed(data,('operation','task_id','expected_revision','reason'))
        task=workflow.reject(db,data['task_id'],data['expected_revision'],owner,data['reason'])
    elif operation=='approve':
        w.closed(data,('operation','task_id','expected_revision'))
        task=workflow.approve(db,data['task_id'],data['expected_revision'],owner)
    else:raise h.Rejected('unknown_workflow_admin_operation')
    return {'version':workflow.VERSION,'task':task,'workflow':workflow.metadata(db,task['id'])}

@never_cache
def workflow_discovery(request):
    if request.method!='GET':return response({'error':'method_not_allowed'},405)
    try:
        with session() as db:p=s.latest(db,'dispatcher_policy',s.SEED,required=False)
        return response({'schema':'questlog.dispatcher.workflow-manifest.v1','version':workflow.VERSION,
            'enabled':bool(p and p['enabled']),'worker_path':w.WORKER_PATH,
            'openapi_url':'/api/v1/questlog-dispatcher/workflow-openapi/',
            'operations':['feedback','feedback_received','plan_revision','propose','procedure_started','procedure_step','procedure_report','procedure_status','procedure_resume','procedure_resolve'],'proposals_require_owner_approval':True,
            'acknowledgement_authorizes_execution':False,'new_credentials_required':False,
            'authentication':'existing_per_worker_ed25519_signature',
            'local_development_or_install_runner_verified_by_discovery':False})
    except Exception:return response({'error':'dispatcher_temporarily_unavailable'},503)

@never_cache
def workflow_schema(request):
    if request.method!='GET':return response({'error':'method_not_allowed'},405)
    from .workflow_contracts import openapi as document
    return response(document())

@never_cache
def operator_schema(request):
    if request.method!='GET':return response({'error':'method_not_allowed'},405)
    from .operator_contracts import openapi as document
    return response(document())

@never_cache
def operator_manifest(request):
    if request.method!='GET':return response({'error':'method_not_allowed'},405)
    try:
        with session() as db:p=s.latest(db,'dispatcher_policy',s.SEED,required=False)
        return response({'schema':'questlog.dispatcher.operator-manifest.v1','version':operator_wait.VERSION,
            'enabled':bool(p and p['enabled']),'worker_path':w.WORKER_PATH,
            'openapi_url':'/api/v1/questlog-dispatcher/operator-openapi/',
            'operations':['wait','status','begin','complete'],'human_wait_timeout_seconds':None,
            'command_timeout_max_seconds':300,'worker_can_renew_approval':False,
            'human_resume_requires_admin_and_csrf':True,'passwordless_sudo_required':False,
            'privileged_steps_require_registered_local_recipe':True,
            'remote_workers_installed_or_verified_by_discovery':False})
    except Exception:return response({'error':'dispatcher_temporarily_unavailable'},503)

@never_cache
def receipt_schema(request):
    if request.method!='GET':return response({'error':'method_not_allowed'},405)
    from .receipt_contracts import openapi as document
    result=response(document())
    result['X-QuestLog-Findings-Receipts']='signed-native-v1'
    return result

urlpatterns=[path('api/v1/questlog-dispatcher/worker/',worker),path('api/admin/questlog-dispatcher/',admin),
    path('api/v1/questlog-dispatcher/manifest/',manifest),path('api/v1/questlog-dispatcher/openapi/',openapi),
    path('api/admin/questlog-dispatcher/workflow/',workflow_admin),
    path('api/v1/questlog-dispatcher/workflow-manifest/',workflow_discovery),
    path('api/v1/questlog-dispatcher/workflow-openapi/',workflow_schema),
    path('api/v1/questlog-dispatcher/operator-openapi/',operator_schema),
    path('api/v1/questlog-dispatcher/operator-manifest/',operator_manifest),
    path('api/v1/questlog-dispatcher/receipt-openapi/',receipt_schema)]
