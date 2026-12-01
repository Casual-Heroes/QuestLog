"""Operator-only backup/install helpers; no credential-generation CLI."""
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import time

from sqlalchemy import select, insert, inspect, text
from sqlalchemy.engine import make_url
from app.db import get_database_url
from . import schema as s
from .protocol import CLIENT, SCOPES

ROOT=Path(__file__).resolve().parents[2] / 'backups/alfador-tracker'


def legacy_fingerprint(db):
    digest=hashlib.sha256()
    count=0
    for row in db.execute(text('SELECT id,listener_api_key FROM web_users ORDER BY id')):
        digest.update(str(row[0]).encode()+b'\0'+str(row[1] or '').encode()+b'\n')
        count+=1
    return {'rows':count,'sha256':digest.hexdigest()}


def backup_database():
    """Consistent full SQL dump; secrets stay in an anonymous memory FD."""
    url=make_url(get_database_url())
    if not re.fullmatch(r'[A-Za-z0-9_]+',url.database or ''):
        raise RuntimeError('Unsupported configured database name')
    binary=shutil.which('mariadb-dump') or shutil.which('mysqldump')
    if not binary:raise RuntimeError('Database dump tool is unavailable')
    ROOT.mkdir(parents=True,exist_ok=True,mode=0o700)
    ROOT.chmod(0o700)
    directory=ROOT/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    directory.mkdir(mode=0o700)
    destination=directory/'database.sql.gz.partial'
    config={'user':url.username,'password':url.password}
    if url.query.get('unix_socket'):config['socket']=url.query['unix_socket']
    else:config.update(host=url.host or '127.0.0.1',port=str(url.port or 3306))
    def quote(value):
        return '"'+str(value).replace('\\','\\\\').replace('"','\\"').replace('\n','\\n').replace('\r','\\r')+'"'
    content='[client]\n'+''.join(key+'='+quote(value)+'\n' for key,value in config.items())
    descriptor=os.memfd_create('tracker-db-options',os.MFD_CLOEXEC)
    os.fchmod(descriptor,0o600)
    process=None
    diagnostic=os.memfd_create('tracker-db-backup-diagnostic',os.MFD_CLOEXEC)
    os.fchmod(diagnostic,0o600)
    try:
        os.write(descriptor,content.encode());os.lseek(descriptor,0,os.SEEK_SET)
        args=[binary,f'--defaults-extra-file=/proc/self/fd/{descriptor}',
            '--single-transaction','--skip-lock-tables','--quick','--hex-blob',
            '--routines','--events','--triggers','--no-tablespaces','--databases',url.database]
        # A non-public partial file is never accepted as installation evidence.
        with destination.open('xb') as output:
            destination.chmod(0o600)
            with gzip.GzipFile(fileobj=output,mode='wb',mtime=0) as compressed:
                process=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=diagnostic,pass_fds=(descriptor,))
                selector=selectors.DefaultSelector();selector.register(process.stdout,selectors.EVENT_READ)
                deadline=time.monotonic()+600;tail=b''
                while True:
                    if time.monotonic()>deadline:raise RuntimeError('Database backup timed out')
                    if not selector.select(1):continue
                    chunk=os.read(process.stdout.fileno(),1024*1024)
                    if not chunk:break
                    tail=(tail+chunk)[-1024:];compressed.write(chunk)
                selector.close()
                if process.wait(timeout=10)!=0 or b'Dump completed' not in tail:
                    os.lseek(diagnostic,0,os.SEEK_SET)
                    message=os.read(diagnostic,8192).decode('utf-8','replace').casefold()
                    # Classify diagnostics only; never display raw tool output.
                    reason=next((label for phrase,label in (
                        ('access denied','backup_privilege_denied'),('command denied','backup_privilege_denied'),
                        ('unknown variable','backup_option_unsupported'),('unknown option','backup_option_unsupported'),
                        ("can't connect",'backup_connection_failed'),('no such file','backup_option_file_unavailable'))
                        if phrase in message),'backup_tool_failed')
                    raise RuntimeError(reason)
        # Verify decompression/CRC through the entire backup before installing.
        raw_bytes=0
        with gzip.open(destination,'rb') as check:
            for chunk in iter(lambda:check.read(1024*1024),b''):raw_bytes+=len(chunk)
        final=directory/'database.sql.gz';destination.rename(final)
        hashed=hashlib.sha256()
        with final.open('rb') as check:
            for chunk in iter(lambda:check.read(1024*1024),b''):hashed.update(chunk)
        receipt={'schema':'questlog.alfador-tracker.backup.v1','created_at':datetime.now(timezone.utc).isoformat(),
            'file':'database.sql.gz','compressed_bytes':final.stat().st_size,
            'uncompressed_bytes':raw_bytes,'sha256':hashed.hexdigest(),'gzip_crc_verified':True,
            'restore_rehearsal_performed':False}
        path=directory/'receipt.json';path.write_text(json.dumps(receipt,indent=2)+'\n');path.chmod(0o600)
        return directory
    finally:
        os.close(descriptor)
        os.close(diagnostic)
        if process and process.poll() is None:process.kill();process.wait()


def install(engine):
    inspector=inspect(engine)
    for name,table in s.metadata.tables.items():
        if inspector.has_table(name):
            actual={column['name'] for column in inspector.get_columns(name)}
            if set(table.c.keys())!=actual:raise RuntimeError('Unexpected existing Tracker schema: '+name)
    # The backup is required even though installation creates only new tables.
    with engine.connect() as db:before=legacy_fingerprint(db)
    directory=backup_database()
    s.metadata.create_all(engine)
    with engine.begin() as db:
        if not db.execute(select(s.clients.c.client_id).where(s.clients.c.client_id==CLIENT)).first():
            db.execute(insert(s.clients).values(client_id=CLIENT,enabled=False,allowed_owners='[]',
                scopes=' '.join(SCOPES),minimum_version='1.0.15',policy_version=1,updated_at=int(time.time())))
        after=legacy_fingerprint(db)
    receipt={'schema':'questlog.alfador-tracker.install.v1','tables':sorted(s.metadata.tables),
             'default_enabled':False,'legacy_fingerprint_before':before,
             'legacy_fingerprint_after':after,'legacy_keys_unchanged':before==after}
    path=directory/'installation.json';path.write_text(json.dumps(receipt,indent=2)+'\n');path.chmod(0o600)
    if before!=after:raise RuntimeError('Legacy fingerprint changed during installation; investigate concurrent sign-ins')
    return directory
