#!/usr/bin/env python3
"""Root-only synthetic live acceptance; never displays raw logs or credentials."""
import argparse
import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import sys
import time

ROOT=Path('/srv/ch-webserver')
HOST='questlog.casual-heroes.com'
spec=importlib.util.spec_from_file_location('logging_installer',ROOT/'scripts/security/install_tracker_logging.py')
installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)
LOGS=(Path('/var/log/nginx/access.log'),Path('/srv/ch-webserver/logs/gunicorn_access.log'),Path('/var/log/nginx/error.log'))


def fetch(path,*,origin=False,tls=True,referrer=None):
    headers = {'Connection': 'close', 'User-Agent': 'QuestLog-logging-acceptance/1'}
    if tls:
        context = ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        connection = http.client.HTTPSConnection(HOST, timeout=10, context=context)
        if origin:
            raw = socket.create_connection(('127.0.0.1', 443), timeout=10)
            connection.sock = context.wrap_socket(raw, server_hostname=HOST)
    elif origin:
        connection = http.client.HTTPConnection('127.0.0.1', 80, timeout=10)
        headers['Host'] = HOST
    else:
        raise ValueError('Only the loopback redirect probe may use plaintext HTTP')
    if referrer:headers['Referer']=referrer
    try:
        connection.request('GET',path,headers=headers)
        response=connection.getresponse();body=response.read(524289)
        if len(body)>524288:raise RuntimeError('probe_response_too_large')
        return response.status,body
    finally:connection.close()


def scan_logs(offsets,expected,secrets_):
    observed={}
    for path,(inode,offset) in offsets.items():
        info=path.stat()
        if info.st_ino!=inode or info.st_size<offset:raise RuntimeError('logs_rotated_retry_verification')
        if info.st_size-offset>2097152:raise RuntimeError('log_volume_exceeds_bounded_probe')
        with path.open('rb') as handle:handle.seek(offset);data=handle.read(2097153)
        if any(value.encode() in data for value in secrets_):raise RuntimeError('probe_secret_in_log')
        observed[path]=data
    return all(marker.encode() in observed[path] for path,marker in expected)


def scan_journal(output,secrets_):
    lines=output.splitlines()
    if len(lines)>=200:raise RuntimeError('journal_volume_exceeds_bounded_probe')
    if any(value in output for value in secrets_):raise RuntimeError('probe_secret_in_journal')


def verify():
    if os.geteuid()!=0:raise RuntimeError('root_required_run_with_sudo')
    for unit in ('nginx','casualheroes','questlog-error-sanitizer.service','questlog-error-sanitizer.socket'):
        installer.run(['/usr/bin/systemctl','is-active',unit])
    worker_titles=installer.run(['/usr/bin/ps','-C','nginx','-o','args='])
    if 'worker process is shutting down' in worker_titles:raise RuntimeError('old_nginx_workers_still_draining')
    loaded=installer.effective_command(installer.run(['/usr/bin/systemctl','show','casualheroes','--property=ExecStart','--value']))
    candidate=installer.command((ROOT/'deploy/systemd/casualheroes-access-logging.conf').read_text())
    if loaded!=candidate:raise RuntimeError('gunicorn_logging_configuration_not_loaded')
    effective=installer.run(['/usr/sbin/nginx','-T'])
    errors=[value.strip() for value in re.findall(r'^\s*error_log\s+([^;]+);',effective,re.M)]
    wanted='syslog:server=unix:'+installer.SOCKET+',facility=local6,tag=questlog_nginx error'
    if wanted not in errors or any(value not in ('/dev/null error',wanted) for value in errors):
        raise RuntimeError('unexpected_effective_error_sink')
    offsets={path:(path.stat().st_ino,path.stat().st_size) for path in LOGS}
    nonce=secrets.token_hex(12);query='QL_QUERY_'+nonce;ref='QL_REFERER_'+nonce
    paths={name:'/alfador-tracker/log-probe-'+name+'-'+nonce+'/' for name in ('http','https','public')}
    since='@'+str(int(time.time())-1)
    for name,origin,tls,code in (('http',True,False,301),('https',True,True,404),('public',False,True,404)):
        status,_=fetch(paths[name]+'?code='+query,origin=origin,tls=tls,referrer='https://example.invalid/?state='+ref)
        if status!=code:raise RuntimeError('unexpected_'+name+'_probe_status')
    expected=[(LOGS[0],paths[name]) for name in paths]+[(LOGS[1],paths[name]) for name in ('https','public')]
    deadline=time.monotonic()+5
    while True:
        if scan_logs(offsets,expected,(query,ref)):break
        if time.monotonic()>deadline:raise RuntimeError('origin_log_receipt_missing')
        time.sleep(.2)
    for unit in ('casualheroes','questlog-error-sanitizer.service'):
        output=installer.run(['/usr/bin/journalctl','-u',unit,'--since',since,'-n','200','-o','cat','--no-pager'])
        scan_journal(output,(query,ref))
    installer.receiver_probe()
    smoke={}
    for path in ('/','/login/','/register/','/soulslike/database/elden-ring/','/soulslike/database/elden-ring-reforged/',
                 '/api/v1/alfador-tracker/manifest/','/api/v1/alfador-tracker/editor-manifest/'):
        status,_=fetch(path)
        smoke[path]=status
        if status!=200:raise RuntimeError('public_smoke_check_failed')
    return {'status':'live_logging_verified','origin_http_https_receipts':True,'public_origin_receipt':True,
        'query_referrer_removed':True,'sanitized_error_receiver_receipt':True,'old_workers_drained':True,
        'public_smoke':smoke,'production_services_restarted':False,'credentials_issued':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify-active',action='store_true',required=True)
    parser.add_argument('--enable-build-write',action='store_true')
    options=parser.parse_args()
    try:
        os.chdir(ROOT)
        os.environ.pop('PYTHONPATH',None)
        os.environ.pop('PYTHONHOME',None)
        receipt=verify()
        if options.enable_build_write:
            result=installer.run([str(ROOT/'chwebsiteprj/bin/python'),str(ROOT/'manage.py'),
                'manage_alfador_tracker','allow-build-write','--confirm-log-redaction'])
            receipt['registration']=json.loads(result)
            status,body=fetch('/api/v1/alfador-tracker/editor-manifest/')
            if status!=200 or not json.loads(body).get('write_scope_registered'):
                raise RuntimeError('public_registration_confirmation_pending')
            receipt['public_write_scope_registered']=True
        else:receipt['tracker_registration_changed']=False
        print(json.dumps(receipt,indent=2),flush=True)
        return 0
    except Exception as exc:
        print(json.dumps({'status':'verification_not_complete','reason':installer.safe_reason(exc),
            'registration_may_have_changed':bool(options.enable_build_write and 'receipt' in locals()),
            'production_services_restarted':False}),flush=True)
        return 1


if __name__=='__main__':raise SystemExit(main())
