#!/usr/bin/env python3
"""Package explicit non-secret Tracker contracts and synthetic public math cases.

No HTTP authentication, player reads, mutations, registrations or service control.
Generated output is an exclusive-create ZIP, never an overwrite of a prior packet.
Run using QuestLog's interpreter from the repository root.
"""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

ROOT=Path(__file__).resolve().parents[1]


def encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False).encode()+b'\n'


def sha(raw):return hashlib.sha256(raw).hexdigest()


def fixture_inputs():
    base={'name':'Synthetic public calculation reference','total_level':20,
        'vigor':15,'mind':10,'endurance':12,'strength':14,'dexterity':14,
        'intelligence':10,'faith':10,'arcane':10,'weapon_upgrade_levels':{'rh1':0}}
    def case(identity,game,weapon,upgrade=0,affinity='Standard',stats=None,**kwargs):
        snapshot={**deepcopy(base),**(stats or {}),**kwargs}
        snapshot['weapon_upgrade_levels']={'rh1':upgrade}
        equipment={'weapons':{'rh1':{'name':weapon,'affinity':affinity,'upgrade_level':upgrade}},'armor':{},'talismans':[]}
        return {'id':identity,'game':game,'input':{'snapshot':snapshot,'equipment':equipment}}
    result=[case('er-dagger-base','elden_ring','Dagger'),
        case('er-dagger-max','elden_ring','Dagger',25,stats={'strength':40,'dexterity':40}),
        case('er-staff-scaling','elden_ring','Academy Glintstone Staff',25,stats={'intelligence':60}),
        case('er-unmet-requirements','elden_ring','Dagger',stats={'strength':1,'dexterity':1}),
        case('err-blood-buildup','err','Dagger',25,'Blood',{'arcane':40,'strength':20,'dexterity':20}),
        case('err-frenzied-buildup','err','Dagger',25,'Frenzied',{'arcane':40,'strength':20,'dexterity':20}),
        case('err-rune-level-with-modifiers','err','Dagger',stats={'total_level':140},
             fortune_name='Apothecary',rh1_enkindle_affix='Acrobatic',rh1_enkindle_rarity='Rare',
             rune_inventory=[{'name':'Grafted Arcane','effect':'+1 (+4) Arcane','copies':2}])]
    result[-1]['input']['equipment']['weapons']['rh1']['enkindling']={'affix':'Acrobatic','rarity':'Rare'}
    result[-1]['input']['equipment']['armor']={'chest':{'name':'Battlemage Robe'}}
    extra=case('err-armor-talisman-resources','err','Dagger')
    extra['input']['equipment']['armor']={'chest':{'name':'Battlemage Robe'}}
    extra['input']['equipment']['talismans']=[{'name':'Viridian Amber Medallion'}]
    result.append(extra)
    return result


def build_entries():
    sys.path.insert(0,str(ROOT))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
    import django
    django.setup()
    from jsonschema import Draft202012Validator
    from app.questlog_web.views_soulslike_data import _dataset_artifact
    from app.corvus_gateway.build_analysis import analyze_build
    files={}
    def source(path,target):files[target]=(ROOT/path).read_bytes()
    source('app/alfador_tracker/openapi.json','independent/openapi.json')
    spec=json.loads(files['independent/openapi.json'])
    if spec['info']['version']!='1.3.0':raise ValueError('Expected exact independent OpenAPI 1.3.0')
    for name in ('editor-er.json','editor-err.json'):
        source('deploy/alfador-tracker/examples/'+name,'independent/examples/'+name)
        example=json.loads(files['independent/examples/'+name])
        Draft202012Validator({'$ref':'#/components/schemas/BuildEditor','components':spec['components']}).validate(example)
    for name in ('legacy-build-repair-handoff.md','journey-lifecycle-handoff.md','build-editor-handoff.md',
                 'desktop-full-release-evidence-20261107.md'):
        source('deploy/alfador-tracker/'+name,'handoffs/'+name)
    source('app/docs/eldentracker_data_sync_handoff.md','public-calculations/data-sync-handoff.md')
    source('app/docs/examples/eldentracker_catalog_sync.py','public-calculations/eldentracker_catalog_sync.py')
    source('deploy/alfador-tracker/package-readme-20261107.md','README.md')
    source('deploy/alfador-tracker/calculation-fixtures.schema.json','public-calculations/schemas/calculation-fixtures.schema.json')
    source('deploy/alfador-tracker/public-calculation-bundle.schema.json','public-calculations/schemas/public-calculation-bundle.schema.json')
    metadata={}
    for game,name,version in [('elden_ring','vanilla_calculations','1.17.3'),('err','err_calculations','2.3.8.1')]:
        payload,raw,digest=_dataset_artifact(name)
        if payload['game']!=game or payload['regulation_version']!=version:raise ValueError('Unexpected game/release')
        Draft202012Validator(json.loads(files['public-calculations/schemas/public-calculation-bundle.schema.json'])).validate(payload)
        files['public-calculations/datasets/'+name+'.json']=raw
        metadata[game]={'dataset':name,'game':game,'game_version':version,'schema_version':payload['schema_version'],
            'sha256':digest,'bytes':len(raw),'revision':digest,
            'url':'https://questlog.casual-heroes.com/api/soulslike/data/'+name+'/'+digest+'/'}
    fixtures=fixture_inputs()
    for fixture in fixtures:
        game=fixture['game'];args=fixture['input']
        expected=analyze_build(game,deepcopy(args['snapshot']),deepcopy(args['equipment']))
        repeated=analyze_build(game,deepcopy(args['snapshot']),deepcopy(args['equipment']))
        if encoded(expected)!=encoded(repeated):raise ValueError('Nondeterministic reference fixture')
        if expected['game_key']!=game or expected['game_version']!=metadata[game]['game_version']:
            raise ValueError('Mixed fixture release')
        if expected['build']['id'] is not None:raise ValueError('Only unsaved synthetic builds may be packaged')
        fixture.update(game_version=expected['game_version'],dataset_sha256=metadata[game]['sha256'],expected=expected)
    document={'schema':'questlog.desktop-calculation-fixtures.v1','generation':'server_generated_synthetic_reference',
        'transport':'offline_public_data_parity_no_core_credential',
        'comparison':{'integers_and_statuses':'exact','floats':{'relative_tolerance':1e-9,'absolute_tolerance':1e-6}},
        'coverage':['weapon_ar','requirements','casting_scaling','status_buildup','armor','talisman_resources',
                    'fortune_enkindling_rune_stat_modifiers','canonical_rune_level'],
        'not_covered':['target_boss_matchups','attack_motion_sequences','hits_to_proc','complete_spell_damage',
            'every_conditional_effect','exhaustive_cross_language_parity','vins'],
        'release_pins':metadata,'fixtures':fixtures}
    Draft202012Validator(json.loads(files['public-calculations/schemas/calculation-fixtures.schema.json'])).validate(document)
    files['public-calculations/fixtures/er-err-expected-results.json']=encoded(document)
    files['public-calculations/public-manifest.source-snapshot.json']=encoded({
        'schema':'questlog.public-calculation-package-manifest.v1','source_candidate_not_live_receipt':True,
        'account_required':False,'api_version':1,'schema_version':1,'calculation_contract_version':1,'datasets':metadata})
    files['PACKAGE-MANIFEST.json']=encoded({'schema':'questlog.tracker-handoff-package.v1','prepared_date':'2026-11-07',
        'independent_openapi_version':'1.3.0','files':[{'path':name,'sha256':sha(raw),'bytes':len(raw)} for name,raw in sorted(files.items())],
        'credentials_included':False,'private_player_data_included':False,'service_changes':False})
    return files


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    files=build_entries()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with ZipFile(args.output,'x',compression=ZIP_DEFLATED,compresslevel=9) as archive:
        for name,raw in sorted(files.items()):archive.writestr(name,raw)
    with ZipFile(args.output) as archive:
        if archive.testzip() is not None:raise ValueError('ZIP verification failed')
        manifest=json.loads(archive.read('PACKAGE-MANIFEST.json'))
        for item in manifest['files']:
            raw=archive.read(item['path'])
            if sha(raw)!=item['sha256'] or len(raw)!=item['bytes']:raise ValueError('Package verification failed')
    with args.output.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
    print(json.dumps({'path':str(args.output.resolve()),'sha256':digest,'bytes':args.output.stat().st_size,
        'files':len(files),'synthetic_fixtures':8,'private_data':False,'services_restarted':False}))


if __name__=='__main__':main()
