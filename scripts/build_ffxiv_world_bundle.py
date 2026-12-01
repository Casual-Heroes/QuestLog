#!/usr/bin/env python3
"""Validate a pinned metadata archive into a NEW inactive deployable reference bundle."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from questlog_ffxiv_world.index import build,Catalog,digest,decode,require
from questlog_ffxiv_world.mappings import build as map_build
from questlog_ffxiv_world import release


def bundle(archive,destination,expected_sha256,name):
    archive,destination=Path(archive),Path(destination)
    require(archive.is_file() and not archive.is_symlink() and archive.stat().st_size<=64*1024*1024
        and digest(archive)==expected_sha256,'archive_hash_mismatch')
    require(re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,79}',name) is not None,'invalid_bundle_name')
    require(not destination.exists() and not destination.is_symlink() and destination.parent.is_dir(),'new_bundle_required')
    destination.mkdir(mode=0o755)
    with zipfile.ZipFile(archive) as z:
        require(len(z.namelist())==len(set(z.namelist())) and sum(i.file_size for i in z.infolist())<=64*1024*1024,'invalid_archive')
        for line in z.read('MANIFEST.sha256').decode().splitlines():
            expected,path=line.split('  ',1)
            require(hashlib.sha256(z.read(path)).hexdigest()==expected,'archive_member_hash_mismatch')
        source=decode(z.read('export01/WORLD-REFERENCE-SOURCE-RECEIPT.json'))
        require(source.get('native_live_binding_verified') is False and source.get('private_character_data') is False,'invalid_source_receipt')
        require(set(source['hashes'])=={'world-reference-records.jsonl','quest-work-binding-evidence.json',
            'target-binding-evidence.json','gathering-reference-evidence.json'},'invalid_source_files')
        for path,expected in source['hashes'].items():
            raw=z.read('export01/'+path);require(hashlib.sha256(raw).hexdigest()==expected,'export_hash_mismatch')
            with (destination/path).open('xb') as target:target.write(raw)
    built=build(destination/'world-reference-records.jsonl',destination/'catalog.sqlite',
        expected_sha256=source['hashes']['world-reference-records.jsonl'],release=name,
        game_version=source['game_version'],language=source['language'])
    require(built['counts']==source['counts'],'export_count_mismatch')
    catalog=Catalog(destination/'catalog.sqlite',built['index_sha256'],game_version=source['game_version'],language=source['language'])
    mapped=map_build(catalog,destination/'quest-work-binding-evidence.json',destination/'target-binding-evidence.json',
        destination/'mappings.sqlite',quest_sha256=source['hashes']['quest-work-binding-evidence.json'],
        target_sha256=source['hashes']['target-binding-evidence.json'])
    document={'schema':'questlog.ffxiv-world-broker-release.v1','game_version':source['game_version'],'language':source['language'],
        'code':{path:digest(ROOT/path) for path in release.CODE},
        **{key:{'path':release.DATA_ROOT+name+'/'+key+'.sqlite','sha256':digest(destination/(key+'.sqlite'))}
            for key in ('catalog','mappings')}}
    receipt={'schema':'questlog.ffxiv-world-bundle.v1','status':'built_not_activated','name':name,
        'archive_sha256':expected_sha256,'release_digest':release.fingerprint(document),'catalog':built,'mappings':mapped,
        'native_live_verification':False,'services_changed':False}
    for filename,value in (('release.json',document),('SOURCE-RECEIPT.json',source),('BUNDLE-RECEIPT.json',receipt)):
        with (destination/filename).open('x') as target:json.dump(value,target,indent=2,sort_keys=True)
    files=sorted(path for path in destination.iterdir() if path.is_file())
    manifest=''.join(digest(path)+'  '+path.name+'\n' for path in files)
    with (destination/'MANIFEST.sha256').open('x') as target:target.write(manifest)
    return {'bundle':str(destination),'manifest_sha256':hashlib.sha256(manifest.encode()).hexdigest(),
        'release_digest':release.fingerprint(document),'records':sum(built['counts'].values()),'activated':False}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--expected-sha256',required=True);parser.add_argument('--name',required=True)
    args=parser.parse_args()
    try:print(json.dumps(bundle(args.archive,args.output,args.expected_sha256,args.name),indent=2))
    except Exception:
        print(json.dumps({'status':'bundle_not_activated','reason':'bundle_validation_failed','services_changed':False}));sys.exit(1)
