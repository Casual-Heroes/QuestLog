import json
from django.test import SimpleTestCase
from sqlalchemy import select,func
from .tests import ReviewTests
from .test_context import descriptor,envelope
from . import context as c,store as h,views

class SenderDecisionTests(SimpleTestCase):
    setUp=ReviewTests.setUp
    db=ReviewTests.db
    http=ReviewTests.http
    arrived=ReviewTests.arrived
    def pending(self,action='review_only'):
        row=self.arrived();info=descriptor(row['sha256']);info.update(requested_action=action,proposed_command='Review the exact supplied source; do not install.')
        with self.db() as db:
            c.configure(db,True);c.save(db,row['id'],row['sha256'],c.interpret(row['sha256'],envelope(info)))
        with self.db() as db:
            row=h.public(db.execute(select(h.reviews).where(h.reviews.c.id==row['id'])).mappings().one())
            current=c.latest(db,[row['id']])[row['id']]
        return row,{'action':'approve_sender','expected_revision':row['revision'],'sha256':row['sha256'],'context_digest':current['context_digest']}
    def test_unlinked_review_action_request_cannot_record_nonexecuting_approval(self):
        row,data=self.pending();reply=self.http(views.change,'post',data,identity=row['id'])
        self.assertEqual(reply.status_code,409,reply.content)
        with self.db() as db:
            current=db.execute(select(h.reviews).where(h.reviews.c.id==row['id'])).mappings().one()
            self.assertEqual(current['status'],'pending_review')
            self.assertEqual(current['revision'],row['revision'])
    def test_changed_sender_context_requires_reload(self):
        row,data=self.pending();data['context_digest']='0'*64
        self.assertEqual(self.http(views.change,'post',data,identity=row['id']).status_code,409)
    def test_reviewer_cannot_supply_or_override_routing_or_checks(self):
        for field,value in (('target','desktop'),('worker_id','another-worker'),('checks',['invented'])):
            row,data=self.pending();data[field]=value
            self.assertEqual(self.http(views.change,'post',data,identity=row['id']).status_code,400)
    def test_missing_install_task_rolls_back_both_preparation_and_approval(self):
        row,data=self.pending('install');reply=self.http(views.change,'post',data,identity=row['id'])
        self.assertEqual(reply.status_code,409,reply.content)
        with self.db() as db:
            current=db.execute(select(h.reviews).where(h.reviews.c.id==row['id'])).mappings().one()
            self.assertEqual(current['status'],'pending_review');self.assertEqual(current['revision'],row['revision'])
            self.assertEqual(db.execute(select(func.count()).select_from(h.events).where(h.events.c.review_id==row['id'],h.events.c.action.in_(['approve','prepare']))).scalar_one(),0)
