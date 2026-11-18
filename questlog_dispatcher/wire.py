"""Closed dispatcher v1 shapes. Message content never changes authorization."""
import re
from pathlib import PurePosixPath,PureWindowsPath
from uuid import UUID
from questlog_handoff_reviews import store as h,context

VERSION='questlog.dispatcher.v1'
WORKER_PATH='/api/v1/questlog-dispatcher/worker/'
DEVELOPMENT=('review','implement','test','package')
PRIVILEGED=('install','activate','restart','rollback')
TEAMS=('server_a','server_b','desktop','addon')
TERMINAL=('completed','failed','cancelled')

def closed(value,fields):
    h.require(isinstance(value,dict) and set(value)==set(fields),'invalid_dispatcher_shape')

def opaque(value):
    try:return isinstance(value,str) and str(UUID(value))==value
    except ValueError:return False

def identifier(value):h.require(opaque(value),'invalid_dispatcher_identity');return value

def text(value,limit=1200,empty=False):
    h.require(context.safe_text(value,limit) and (empty or bool(value.strip())),'invalid_dispatcher_text')
    h.require(context.no_secrets(value),'dispatcher_credentials_prohibited')
    return value

def digest(value):h.require(isinstance(value,str) and re.fullmatch('[a-f0-9]{64}',value),'invalid_dispatcher_digest');return value

def registration(value):
    closed(value,('worker_id','device_id','team','repository','worktree','lock_id','chat_id','public_key',
        'allowed_actions','recipes','enabled','verification_sha256'))
    for key in ('worker_id','device_id','lock_id'):identifier(value[key])
    h.require(value['team'] in TEAMS and type(value['enabled']) is bool,'invalid_worker_registration')
    for key in ('repository','worktree','chat_id'):text(value[key],500)
    h.require(not any(ord(char)<32 for key in ('repository','worktree','chat_id') for char in value[key]),'invalid_worker_binding')
    h.require(re.fullmatch('[A-Za-z0-9][A-Za-z0-9._:-]{0,199}',value['chat_id']),'invalid_chat_identity')
    h.require(not re.search(r'://[^/\s]*@',value['repository']),'repository_credentials_prohibited')
    path=PureWindowsPath(value['worktree']) if re.match(r'^[A-Za-z]:',value['worktree']) else PurePosixPath(value['worktree'])
    h.require(path.is_absolute() and '..' not in path.parts,'absolute_pinned_worktree_required')
    digest(value['public_key'])
    h.require(isinstance(value['allowed_actions'],list) and value['allowed_actions'] and all(isinstance(item,str) for item in value['allowed_actions'])
        and len(value['allowed_actions'])==len(set(value['allowed_actions']))
        and all(action in DEVELOPMENT+PRIVILEGED for action in value['allowed_actions']),'invalid_worker_actions')
    h.require(isinstance(value['recipes'],dict) and len(value['recipes'])<=8,'invalid_worker_recipes')
    for key,pin in value['recipes'].items():text(key,100);digest(pin)
    if value['verification_sha256'] is not None:digest(value['verification_sha256'])
    return value

def task(value):
    closed(value,('worker_id','action','artifact_sha256','instructions','checks','dependencies','timeout_seconds','recipe_id','recipe_sha256','deployment'))
    identifier(value['worker_id']);digest(value['artifact_sha256']);text(value['instructions'],4000)
    h.require(value['action'] in DEVELOPMENT+PRIVILEGED,'invalid_dispatcher_action')
    h.require(isinstance(value['checks'],list) and 1<=len(value['checks'])<=12,'explicit_checks_required')
    for item in value['checks']:text(item,200)
    h.require(len(set(value['checks']))==len(value['checks']),'duplicate_check_name')
    h.require(isinstance(value['dependencies'],list) and len(value['dependencies'])<=12,'invalid_task_dependencies')
    for item in value['dependencies']:identifier(item)
    h.require(type(value['timeout_seconds']) is int and 60<=value['timeout_seconds']<=3600,'bounded_task_timeout_required')
    if value['action'] in PRIVILEGED:
        text(value['recipe_id'],100);digest(value['recipe_sha256'])
        closed(value['deployment'],('package_version','prerequisites','install_steps','verify_steps','rollback_steps','restart_impact'))
        for key in ('package_version','install_steps','verify_steps','rollback_steps','restart_impact'):text(value['deployment'][key],1500)
        prerequisites=value['deployment']['prerequisites']
        h.require(isinstance(prerequisites,list) and 1<=len(prerequisites)<=12,'deployment_prerequisites_required')
        for item in prerequisites:text(item,200)
    else:h.require(value['recipe_id'] is None and value['recipe_sha256'] is None and value['deployment'] is None,'development_cannot_invoke_install_recipe')
    return value

def evidence(value,checks):
    closed(value,('checks','artifacts','summary'))
    text(value['summary'])
    h.require(isinstance(value['checks'],dict) and set(value['checks'])==set(checks)
        and all(result=='passed' for result in value['checks'].values()),'required_checks_not_passed',409)
    h.require(isinstance(value['artifacts'],list) and 1<=len(value['artifacts'])<=8,'completion_artifacts_required')
    for item in value['artifacts']:
        closed(item,('name','sha256'));text(item['name'],200);digest(item['sha256'])
        h.require(re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,199}',item['name']),'invalid_evidence_name')
    return value
