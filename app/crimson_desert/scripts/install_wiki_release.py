"""Bounded, checksum-verified R10 staging. Never execute supplied consumer code.

Data installation is distinct from adapter selection and service restart.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
import zipfile

BUILD = '1.0.0.3479'
REVISION = 'r10'
MAX_BYTES = 6 * 1024**3


def safe_name(name):
    if name.startswith('./'):name=name[2:]
    path=PurePosixPath(name)
    if not name or '\\' in name or path.is_absolute() or any(p in ('..','') for p in name.split('/')):
        raise ValueError('Unsafe archive path')
    return path.as_posix()


def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def validate_archive(archive,revision=REVISION):
    members={}
    if len(archive.infolist())>20000:raise ValueError('Too many archive members')
    if sum(i.file_size for i in archive.infolist())>MAX_BYTES:raise ValueError('Archive expansion exceeds bound')
    for info in archive.infolist():
        if info.is_dir():continue
        name=safe_name(info.filename)
        if name in members or stat.S_ISLNK(info.external_attr>>16) or info.flag_bits&1:
            raise ValueError('Duplicate, linked or encrypted archive member')
        if info.file_size>1024**3:raise ValueError('Archive member exceeds bound')
        members[name]=info
    manifest=json.loads(archive.read(members['site/site-manifest.json']))
    if revision not in ('r10','r11') or manifest.get('build')!=BUILD or manifest.get('revision')!=revision:
        raise ValueError('Wrong release identity')
    artifacts={a['path']:a for a in manifest['artifacts']}
    if len(artifacts)!=len(manifest['artifacts']) or set(artifacts)!=(set(members)-{'site/site-manifest.json'}):
        raise ValueError('Manifest is not exhaustive')
    for name,a in artifacts.items():
        if members[name].file_size!=a['bytes']:raise ValueError('Manifest size mismatch: '+name)
    return manifest,members,artifacts


def stage(source,destination,expected_sha256=None,revision=REVISION):
    source=Path(source);destination=Path(destination)
    if destination.exists():raise FileExistsError('Release destination already exists')
    archive_sha=sha(source)
    if expected_sha256 and archive_sha!=expected_sha256:raise ValueError('Archive checksum mismatch')
    destination.parent.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(destination.parent).free<MAX_BYTES:raise ValueError('Insufficient staging capacity')
    temporary=Path(tempfile.mkdtemp(prefix='.cd-'+revision+'-',dir=destination.parent))
    try:
        with zipfile.ZipFile(source) as archive:
            manifest,members,artifacts=validate_archive(archive,revision)
            for name,info in members.items():
                target=temporary/name;target.parent.mkdir(parents=True,exist_ok=True)
                digest=hashlib.sha256();records=0;size=0
                with archive.open(info) as src,target.open('xb') as dst:
                    while chunk:=src.read(1024*1024):
                        size+=len(chunk)
                        if size>info.file_size:raise ValueError('Unexpected expansion')
                        digest.update(chunk);records+=chunk.count(b'\n');dst.write(chunk)
                if name in artifacts:
                    a=artifacts[name]
                    if size!=a['bytes'] or digest.hexdigest()!=a['sha256']:
                        raise ValueError('Manifest integrity mismatch: '+name)
                    if name.endswith('.jsonl') and a.get('records') is not None:
                        # Accept a final non-newline record but never silently drop it.
                        with target.open('rb') as f:
                            if size:f.seek(-1,os.SEEK_END);records+=f.read(1)!=b'\n'
                        if records!=a['records']:raise ValueError('Record count mismatch: '+name)
                target.chmod(0o644)
        receipt={'build':BUILD,'revision':revision,'archive_sha256':archive_sha,
            'manifest_sha256':sha(temporary/'site/site-manifest.json'),
            'artifacts_verified':len(artifacts),'bytes_verified':sum(a['bytes'] for a in artifacts.values()),
            'externally_supplied_checksum':bool(expected_sha256),'consumer_code_executed':False}
        (temporary/'installation.json').write_text(json.dumps(receipt,indent=2)+'\n')
        temporary.chmod(0o755)
        temporary.rename(destination)
        return receipt
    except Exception:
        shutil.rmtree(temporary)
        raise


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path);parser.add_argument('destination',type=Path)
    parser.add_argument('--expected-sha256')
    parser.add_argument('--revision',choices=('r10','r11'),default='r10')
    args=parser.parse_args()
    print(json.dumps(stage(args.source,args.destination,args.expected_sha256,args.revision),sort_keys=True))
