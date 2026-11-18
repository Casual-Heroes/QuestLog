"""Narrow pin-refresh tests on disposable files/tables, without root or production writes."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import SimpleTestCase
from sqlalchemy import create_engine,insert,select,update
from sqlalchemy.orm import Session
from app.alfador_ai import research_pins as pins,research_sessions_schema as s
from questlog_public_research import pin_repair
from scripts.security import prepare_ffxiv_journey_workspace as deploy


class DeploymentTests(SimpleTestCase):
    def setUp(self):
        self.folder=TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name)
        self.engine=create_engine('sqlite://');self.addCleanup(self.engine.dispose)
        s.releases.create(self.engine)
        reviewed={}
        for path in deploy.REVIEWED:
            target=self.root/path;target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text('# reviewed fixture source\n')
            reviewed[path]=hashlib.sha256(target.read_bytes()).hexdigest()
        self.enterContext(patch.object(deploy,'ROOT',self.root))
        self.enterContext(patch.object(pins,'ROOT',self.root))
        self.enterContext(patch.object(deploy,'REVIEWED',reviewed))
        self.enterContext(patch.object(pin_repair,'REVIEWED',{}))
        self.documents={}
        for game in ('elden_ring','err'):
            entries=[{**pins.entry(game,path),'sha256':'0'*64} for path in reviewed]
            document={'schema':pins.SCHEMA,'game':game,'version':'fixture-version','files':entries}
            self.save(game,document)

    def save(self,game,document):
        raw=pins.canonical(document);digest=hashlib.sha256(raw).hexdigest()
        relative='app/runtime_data/ai_research_pins/research-native-dependencies-'+digest+'.json'
        path=self.root/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        wrapper={'game':game,'version':'fixture-version','data_digest':hashlib.sha256(pins.canonical([])).hexdigest(),
            'calculator_digest':'a'*64,'files':[{'path':relative,'sha256':digest}]}
        with self.engine.begin() as db:
            db.execute(s.releases.delete().where(s.releases.c.game==game))
            db.execute(insert(s.releases).values(game=game,document_json=json.dumps(wrapper)))
        self.documents[game]=deepcopy(document)

    def test_check_refreshes_only_reviewed_sources_and_preserves_release_data(self):
        with Session(self.engine) as db:
            before=list(db.execute(select(s.releases)).all())
            prepared=deploy.prepare(db)
            self.assertEqual(list(db.execute(select(s.releases)).all()),before)
        self.assertEqual(len(prepared),2)
        for item in prepared:
            self.assertEqual(set(item['changed_paths']),set(deploy.REVIEWED))
            self.assertEqual(item['new_pin']['version'],'fixture-version')
            self.assertEqual(item['new_pin']['data_digest'],hashlib.sha256(pins.canonical([])).hexdigest())

    def test_any_unreviewed_drift_is_rejected(self):
        target=self.root/'app/unreviewed.py';target.write_text('# unrelated\n')
        document=self.documents['err']
        document['files'].append({**pins.entry('err','app/unreviewed.py'),'sha256':'0'*64})
        self.save('err',document)
        with Session(self.engine) as db,self.assertRaisesRegex(RuntimeError,'unreviewed_dependency_changed'):
            deploy.prepare(db)

    def test_reviewed_source_mutation_is_not_implicitly_approved(self):
        path=next(iter(deploy.REVIEWED))
        (self.root/path).write_text('# changed after review\n')
        with Session(self.engine) as db,self.assertRaisesRegex(RuntimeError,'reviewed_source_changed'):
            deploy.prepare(db)

    def test_concurrent_registry_change_prevents_all_writes(self):
        with Session(self.engine) as db:
            prepared=deploy.prepare(db)
        with self.engine.begin() as db:
            db.execute(update(s.releases).where(s.releases.c.game=='err').values(document_json='{}'))
        with TemporaryDirectory() as folder,Session(self.engine) as db,self.assertRaisesRegex(RuntimeError,'concurrent_release_registry_change'):
            pin_repair.apply(db,prepared,Path(folder))
        with Session(self.engine) as db:
            self.assertNotEqual(db.execute(select(s.releases.c.document_json).where(s.releases.c.game=='elden_ring')).scalar_one(),
                                json.dumps(prepared[0]['new_pin'],sort_keys=True))
