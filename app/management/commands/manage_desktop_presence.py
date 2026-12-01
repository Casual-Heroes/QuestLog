"""Explicit installation and maintenance; no automatic schema changes on requests."""
import json
from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import inspect
from app.alfador_tracker.database import engine, session
from app.alfador_tracker.operations import backup_database
from app.questlog_web import desktop_presence as core


class Command(BaseCommand):
    help='Prepare Desktop presence tables or expire sessions. Does not enable sharing or restart services.'

    def add_arguments(self,parser):
        parser.add_argument('operation',choices=('status','install','tick'))

    def handle(self,*args,**options):
        target=engine()
        inspector=inspect(target)
        installed=all(inspector.has_table(table.name) for table in core.metadata.tables.values())
        if options['operation']=='status':
            self.stdout.write(json.dumps({**core.descriptor(),'schema_installed':installed}))
            return
        if options['operation']=='install':
            for table in core.metadata.tables.values():
                if inspector.has_table(table.name) and {c['name'] for c in inspector.get_columns(table.name)}!=set(table.c.keys()):
                    raise CommandError('Existing presence schema differs; no automatic ALTER.')
            backup=backup_database()
            core.metadata.create_all(target)
            self.stdout.write(json.dumps({'installed':True,'backup_directory':str(backup),
                'activation_changed':False,'existing_grants_changed':False,'services_restarted':False}))
            return
        if not installed:
            raise CommandError('Install the separate Desktop presence tables first.')
        with session() as db:
            count=core.expire(db)
        self.stdout.write(json.dumps({'queued':count}))
