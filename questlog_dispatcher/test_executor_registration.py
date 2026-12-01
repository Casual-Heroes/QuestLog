import copy
from .tests import DispatcherTests
from . import executor_registration as native,state as s,wire as w
from questlog_handoff_reviews import store as h

class NativeRegistrationTests(DispatcherTests):
    def proof(self,registration=None):
        registration=registration or self.worker
        return {'schema':'questlog.executor.native-sandbox-proof.v1','status':'passed',
            'configuration_sha256':'c'*64,'registration_binding_digest':h.digest({k:v for k,v in registration.items() if k not in ('enabled','verification_sha256')}),
            'source_roots':[registration['worktree']],'model_turn_started':False,'checks':{
                'source_write_allowed':True,'private_read_denied':True,'private_write_denied':True,'network_denied':True}}
    def test_exact_proof_registers_once_without_queuing_or_starting_work(self):
        with self.db() as db:
            first=native.apply(db,self.worker,self.proof(),'d'*64,'c'*64,1)
            second=native.apply(db,self.worker,self.proof(),'d'*64,'c'*64,1)
            self.assertEqual(first['revision'],2);self.assertTrue(second['replayed'])
            self.assertEqual(s.all_latest(db,'dispatcher_task'),[])
    def test_scratch_only_or_other_registration_proof_cannot_enable_worker(self):
        for change in ({'registration_binding_digest':None},{'configuration_sha256':'e'*64},{'status':'pending'}):
            with self.db() as db,self.assertRaises(h.Rejected):
                native.apply(db,self.worker,{**self.proof(),**change},'d'*64,'c'*64,1)
    def test_worktree_review_requires_write_denial_proof(self):
        from .receipts import document_worker_ready
        checks=['binding','no_tools','review_document','review_worktree']
        proof={**self.proof(),'review_document_checks':checks,
               'review_document_required_checks':['binding','no_tools','review_document']}
        with self.db() as db,self.assertRaisesRegex(h.Rejected,'native_read_only_worktree_proof_required'):
            native.apply(db,self.worker,proof,'d'*64,'c'*64,1)
        with self.db() as db:
            native.apply(db,self.worker,{**proof,'review_worktree_write_denied':True},'d'*64,'c'*64,1)
            worker=s.latest(db,'dispatcher_worker',self.worker['worker_id'])
            self.assertTrue(document_worker_ready(db,worker,['binding','review_document','review_worktree']))
            self.assertFalse(document_worker_ready(db,worker,['review_document','review_worktree']))
            self.assertFalse(document_worker_ready(db,{**worker,'verification_sha256':'f'*64},checks))
    def test_native_upgrade_cannot_reassign_chat_or_erase_unknown_work(self):
        altered={**self.worker,'chat_id':'different-chat'}
        with self.db() as db,self.assertRaises(h.Rejected):native.apply(db,altered,self.proof(altered),'d'*64,'c'*64,1)
        self.create('review');self.start()
        with self.db() as db,self.assertRaises(h.Rejected):native.apply(db,self.worker,self.proof(),'d'*64,'c'*64,1)
