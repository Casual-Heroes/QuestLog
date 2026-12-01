"""Operator-only creation of a durable, empty-of-model-work worker thread.

An empty thread/start response alone does not prove resumability. The constant
bootstrap note authorizes nothing; injecting it is local history, not a turn.
This helper never registers, starts a worker, or calls turn/start.
"""
from pathlib import Path
from .rpc import RPC
from .state import Halt,canonical
from .policy import permissions

NOTE=('QuestLog native worker bootstrap record. This thread is prepared for future '
      'exact owner-approved Dispatcher tasks. This record authorizes no work, tools, '
      'installation or restart. No model response is requested.')

class BootstrapRPC(RPC):
    METHODS=RPC.METHODS|{'thread/start','thread/inject_items'}

def durable_thread(config,intent,rpc_factory=BootstrapRPC):
    intent=Path(intent)
    if intent.exists() or intent.is_symlink():raise Halt('existing_thread_bootstrap_requires_reconciliation')
    def save(value):intent.write_bytes(canonical(value))
    record={'schema':'questlog.native-thread-bootstrap.v1','phase':'creating','model_turn_started':False}
    with intent.open('xb') as f:f.write(canonical(record))
    profile=permissions(config,config['source_roots'],False)
    rpc=rpc_factory(config['codex_binary'],config['codex_sha256'],profile)
    try:
        started=rpc.call('thread/start',{'cwd':config['source_roots'][0],'approvalPolicy':'never',
            'permissions':rpc.profile,'ephemeral':False,'historyMode':'paginated'})
        thread=started['thread']
        if thread.get('ephemeral') is not False:raise Halt('persistent_worker_thread_required')
        record.update(phase='created',thread_id=thread['id'],rollout_path=thread.get('path'));save(record)
        rpc.call('thread/inject_items',{'threadId':thread['id'],'items':[{'type':'message','role':'user',
            'content':[{'type':'input_text','text':NOTE}]}]})
        record.update(phase='bootstrap_record_saved');save(record)
    finally:rpc.close()
    # A new process must really resume the exact identity before registration.
    rpc=rpc_factory(config['codex_binary'],config['codex_sha256'],profile)
    try:
        resumed=rpc.call('thread/resume',{'threadId':record['thread_id'],'cwd':config['source_roots'][0],
            'approvalPolicy':'never','permissions':rpc.profile,'excludeTurns':True})
        if (resumed['thread']['id']!=record['thread_id'] or resumed['cwd']!=config['source_roots'][0]
            or resumed.get('approvalPolicy')!='never'
            or resumed.get('activePermissionProfile',{}).get('id')!=rpc.profile):
            raise Halt('durable_worker_thread_binding_mismatch')
    finally:rpc.close()
    record.update(phase='verified_after_process_exit');save(record)
    return record
