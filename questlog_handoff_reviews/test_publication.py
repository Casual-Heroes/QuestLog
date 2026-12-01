"""No incomplete intentions are published; approvals are never inferred."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from django.test import SimpleTestCase
from scripts.publish_alfador_handoff import publication_plan

class PublicationTests(SimpleTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.artifact=self.root/'release.zip';self.artifact.write_bytes(b'synthetic package; not executable')
        self.description={'schema':'questlog.handoff-review-description.v1',
            'artifact_sha256':hashlib.sha256(self.artifact.read_bytes()).hexdigest(),
            'handoff_id':'synthetic-release','title':'Reviewed component update',
            'summary':'Install the reviewed component after owner approval.',
            'publisher':'Server A / QuestLog','recipients':['server-b-core'],
            'kind':'action_request','requested_action':'install','target':'server_b',
            'install_location':'/srv/alfador-core','changes':['One component'],
            'prerequisites':['Exact approved baseline'],'restart_impact':'Manual operator restart only',
            'rollback':'Restore the approved previous component.','reported_status':'ready_for_review',
            'related':[],'proposed_command':'Use the exact approved component promoter.'}

    def save(self):
        self.artifact.with_name(self.artifact.name+'.review.json').write_text(json.dumps(self.description))

    def test_missing_instructions_reject_before_any_publication(self):
        result=subprocess.run([sys.executable,'scripts/publish_alfador_handoff.py',str(self.artifact),
            '--team','server-a','--recipient','server-b-core','--exchange-root',str(self.root/'exchange')],capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0);self.assertFalse((self.root/'exchange').exists())
        self.assertIn('sender_instructions_required',result.stderr)

    def test_valid_action_requires_no_implicit_approval(self):
        self.save();values=publication_plan([self.artifact],['server-b-core'])
        self.assertEqual(len(values),1);self.assertEqual(values[0][1],self.description['artifact_sha256'])
        self.assertNotIn('approved',self.description)

    def test_wrong_hash_or_recipient_rejected(self):
        self.save()
        with self.assertRaises(ValueError):publication_plan([self.artifact],['windows-desktop'])
        self.description['artifact_sha256']='b'*64;self.save()
        with self.assertRaises(ValueError):publication_plan([self.artifact],['server-b-core'])

    def test_missing_steps_or_rollback_rejected(self):
        for field in ('proposed_command','rollback','prerequisites','install_location'):
            previous=self.description[field];self.description[field]=[] if isinstance(previous,list) else '';self.save()
            with self.subTest(field=field),self.assertRaises(ValueError):publication_plan([self.artifact],['server-b-core'])
            self.description[field]=previous

    def test_receipt_has_explicit_acknowledgement_not_install(self):
        self.description.update(kind='receipt',requested_action='install');self.save()
        with self.assertRaises(ValueError):publication_plan([self.artifact],['server-b-core'])
        self.description.update(requested_action='acknowledge',proposed_command='');self.save()
        self.assertEqual(len(publication_plan([self.artifact],['server-b-core'])),1)

    def test_any_invalid_member_blocks_whole_batch(self):
        self.save();other=self.root/'missing.zip';other.write_bytes(b'not executable')
        with self.assertRaises(ValueError):publication_plan([self.artifact,other],['server-b-core'])
        self.assertFalse((self.root/'exchange').exists())

    def test_metadata_is_not_a_new_independent_request(self):
        self.save()
        with self.assertRaises(ValueError):publication_plan([self.artifact.with_name(self.artifact.name+'.review.json')],['server-b-core'])
