#!/usr/bin/env python3
"""Disposable browser regression of the real FFXIV Journey views and templates.

No production records or external services. The fixture HTTP endpoints below
exist only in this loopback test process, never in the application URLconf.
Requires PLAYWRIGHT_MODULE pointing to an installed Playwright Node package.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from unittest.mock import patch
from wsgiref.simple_server import make_server, WSGIRequestHandler

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
import django
django.setup()
from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.handlers.wsgi import WSGIRequest
from django.http import JsonResponse, FileResponse
from django.test import override_settings
from django.urls import resolve
from sqlalchemy import create_engine, update
from sqlalchemy.pool import StaticPool
from app.alfador_tracker import tests as auth_tests
from questlog_ffxiv_journeys.test_workspace import WorkspaceTests
from questlog_ffxiv_journeys import workspace as w, service as service, schema as s


def main():
    module=os.environ.get('PLAYWRIGHT_MODULE')
    if not module or not Path(module).is_dir():
        raise RuntimeError('Set PLAYWRIGHT_MODULE to an installed Playwright Node package.')
    fixture=WorkspaceTests('test_creation_is_canonical_private_and_no_er_equipment')
    templates=[{**item,'OPTIONS':{**item.get('OPTIONS',{}),'context_processors':[
        'django.template.context_processors.request']}} for item in settings.TEMPLATES]
    class Quiet(WSGIRequestHandler):
        def log_message(self,*args):
            pass
    settings_override=override_settings(DEBUG=True,ALLOWED_HOSTS=['127.0.0.1'],TEMPLATES=templates,
        CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}},
        STORAGES={**settings.STORAGES,'staticfiles':{'BACKEND':'django.contrib.staticfiles.storage.StaticFilesStorage'}})
    with settings_override,patch.object(auth_tests,'create_engine',side_effect=lambda *a,**k:
        create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)):
        fixture.setUp()
        fixture.create(current_goal='Explore Eorzea')
        guest_mode='--guest' in sys.argv
        if guest_mode:
            fixture.enterContext(patch('app.questlog_web.helpers.get_web_user',return_value=None))
            fixture.enterContext(patch.object(w,'get_db_session',side_effect=AssertionError('Guest must not access account records')))
        generation='b'*32
        sequence=0
        def watchlist(current):
            from uuid import uuid4
            with fixture.db() as db:
                row=w.extension(db,w.owned(db,1,fixture.token))
                identity=service.opaque()
                for data in ({'action':'begin','snapshot_id':identity,'generation':generation,
                              'observed_at':int(time.time()),'complete':True},
                             {'action':'chunk','snapshot_id':identity,'chunk_index':0,
                              'rows':[{'achievement_id':i,'current':current,'target':10,'completed':False} for i in (1,2,3,4)]},
                             {'action':'commit','snapshot_id':identity,'expected_chunks':1,'expected_rows':4}):
                    row=service.owned(db,1,row['id'])
                    service.watchlist(db,fixture.principal,row['id'],{'expected_revision':row['revision'],
                        'operation_id':str(uuid4()),**data},now=int(time.time()))
        def external():
            nonlocal sequence
            with fixture.db() as db:
                row=w.extension(db,w.owned(db,1,fixture.token))
                if not row['grant_id']:
                    db.execute(update(s.journeys).where(s.journeys.c.id==row['id']).values(grant_id=fixture.principal.grant))
                    service.control(db,fixture.principal,row['id'],{'expected_revision':row['revision'],
                        'operation_id':str(__import__('uuid').uuid4()),'action':'start','generation':generation},now=int(time.time()))
                row=service.owned(db,1,row['id'])
                if sequence == 0:
                    sequence+=1
                    service.event(db,fixture.principal,row['id'],{'expected_revision':row['revision'],
                        'operation_id':str(__import__('uuid').uuid4()),'event':{'kind':'context',
                            'generation':generation,'sequence':sequence,'observed_at':int(time.time()),'life':'alive',
                            'context':{'job_id':35,'level':92,'synced_level':90,'territory_id':1,'world_id':1,'duty_id':10}}},now=int(time.time()))
                    row=service.owned(db,1,row['id'])
                sequence+=1
                service.event(db,fixture.principal,row['id'],{'expected_revision':row['revision'],
                    'operation_id':str(__import__('uuid').uuid4()),'event':{'kind':'player_died',
                        'generation':generation,'sequence':sequence,'observed_at':int(time.time())}},now=int(time.time()))
        def application(environ,start_response):
            request=WSGIRequest(environ)
            try:
                if request.path=='/_fixture/external':
                    external();response=JsonResponse({'ok':True})
                elif request.path=='/_fixture/state':
                    response=JsonResponse(fixture.current())
                elif request.path=='/_fixture/watchlist':
                    watchlist(int(request.GET.get('current','3')));response=JsonResponse({'ok':True})
                elif request.path.startswith('/static/'):
                    path=finders.find(request.path[len('/static/'):])
                    response=FileResponse(open(path,'rb')) if path else JsonResponse({},status=404)
                elif request.path.startswith((w.ROOT,w.API)):
                    match=resolve(request.path)
                    response=match.func(request,*match.args,**match.kwargs)
                else:
                    # Do not run notification/analytics or other unrelated
                    # application endpoints requested by the shared chrome.
                    response=JsonResponse({},status=404)
            except Exception:
                import traceback
                traceback.print_exc()
                response=JsonResponse({'error':'fixture_failure'},status=500)
            headers=list(response.items())+[('Set-Cookie',cookie.output(header='').strip()) for cookie in response.cookies.values()]
            start_response(str(response.status_code)+' '+response.reason_phrase,headers)
            return response.streaming_content if response.streaming else [response.content]
        server=make_server('127.0.0.1',0,application,handler_class=Quiet)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            browser_script='test_ffxiv_guest_journey_browser.cjs' if guest_mode else 'test_ffxiv_journey_browser.cjs'
            result=subprocess.run(['node',str(ROOT/'scripts'/browser_script),
                f'http://127.0.0.1:{server.server_port}',fixture.token],timeout=90)
            if result.returncode:
                raise RuntimeError('Browser regression failed.')
        finally:
            server.shutdown();server.server_close();fixture.doCleanups()


if __name__=='__main__':
    main()
