"""Explicit, revision-bound repair of missing legacy Curio effect selections."""
from copy import deepcopy
import hmac
import json
import re
import time

from django.core import signing
from sqlalchemy import text
from . import editing, reads
from .protocol import TrackerError, exact_fields

SALT='alfador-tracker-curio-repair-v1'
PREVIEW_SECONDS=300


def _revision(public,game,row):
    # Bind the entire raw row, not an already-normalized editable projection.
    return reads.revision({'id':public,'game':game,'release':reads.data_version(game),'raw':row})


def _inspect(db,owner,public,*,lock=False):
    resource,row=editing._load(db,owner,public,lock=lock)
    game=resource['game']
    if game!='err':raise TrackerError('repair_not_applicable',status=409)
    raw=row.get('curio_selections')
    def pairs(values):
        result={}
        for key,value in values:
            if key in result:raise ValueError()
            result[key]=value
        return result
    try:
        if isinstance(raw,str) and len(raw.encode())>131072:raise ValueError()
        selections=json.loads(raw,object_pairs_hook=pairs) if isinstance(raw,str) else ({} if raw is None else deepcopy(raw))
        if not isinstance(selections,dict) or len(selections)>50:raise ValueError()
        json.dumps(selections,allow_nan=False)
    except (ValueError,TypeError,RecursionError):
        raise TrackerError('legacy_repair_unavailable','This legacy collection requires separate review; nothing was changed.',409) from None
    records=None;issues=[]
    for name,entry in sorted(selections.items()):
        if (not isinstance(entry,dict) or set(entry)-{'effectIndex','active','collapsed'}
                or type(entry.get('active')) is not bool
                or ('collapsed' in entry and type(entry['collapsed']) is not bool)):
            raise TrackerError('legacy_repair_unavailable',status=409)
        if 'effectIndex' in entry:
            if type(entry['effectIndex']) is not int or not 0<=entry['effectIndex']<=15:
                raise TrackerError('legacy_repair_unavailable',status=409)
            continue
        if records is None:records=editing._records(db,game,'curios')
        candidates=[r for r in records if r['selection_value']==name]
        choices=candidates[0]['details'].get('choices') if len(candidates)==1 else None
        if not isinstance(choices,list) or not 1<=len(choices)<=16 or any(not isinstance(c,dict) for c in choices):
            raise TrackerError('legacy_repair_unavailable','Verified Curio choices are unavailable; nothing was changed.',409)
        options=[]
        for index,choice in enumerate(choices):
            # Display verified source text only, never an invented default.
            description=choice.get('description') or choice.get('effect') or choice.get('label')
            if not isinstance(description,str) or not description.strip():
                raise TrackerError('legacy_repair_unavailable','Verified effect descriptions are unavailable.',409)
            name_text=choice.get('name') or description
            if not isinstance(name_text,str):raise TrackerError('legacy_repair_unavailable',status=409)
            options.append({'index':index,'name':name_text[:200],'description':description[:4000]})
        issues.append({'curio':name,'missing_field':'effectIndex','choices':options})
    if len(json.dumps(issues).encode())>65536:
        raise TrackerError('legacy_repair_unavailable','Verified choices exceed the bounded review size.',409)
    return game,row,selections,issues


def describe(db,owner,public):
    game,row,_,issues=_inspect(db,owner,public)
    return {'schema':'questlog.alfador-tracker.build-repair.v1','id':public,'game':game,
        'game_data_version':reads.data_version(game),'revision':_revision(public,game,row),
        'status':'repair_required' if issues else 'not_required','issues':issues,
        'repair_url':f'/alfador-tracker/build-repair/{public}/',
        'automatic_changes':False}


def _candidate(db,owner,public,data,*,lock=False):
    allowed={'game','expected_revision','selections'}
    exact_fields(data,allowed,allowed)
    if not isinstance(data['expected_revision'],str) or not re.fullmatch(r'[a-f0-9]{64}',data['expected_revision']):
        raise TrackerError('invalid_request')
    game,row,selections,issues=_inspect(db,owner,public,lock=lock)
    if data['game']!=game:raise TrackerError('game_mismatch',status=409)
    if not hmac.compare_digest(data['expected_revision'],_revision(public,game,row)):
        raise TrackerError('revision_conflict','The build or game release changed. Review it again.',409)
    if not issues:raise TrackerError('repair_not_applicable',status=409)
    chosen=data['selections']
    if not isinstance(chosen,dict) or set(chosen)!={issue['curio'] for issue in issues}:
        raise TrackerError('invalid_request')
    changes=[]
    for issue in issues:
        name=issue['curio'];index=chosen[name]
        if type(index) is not int or index not in {c['index'] for c in issue['choices']}:
            raise TrackerError('invalid_request','Select an explicit verified effect for each missing selection.')
        selections[name]['effectIndex']=index
        changes.append({'curio':name,'field':'effectIndex','previously_present':False,'selected_index':index,
            'description':next(c['description'] for c in issue['choices'] if c['index']==index)})
    # Verify that this narrow change produces a schema-valid editor build. Never
    # silently repair other fields or return an invalid entire document again.
    candidate={**row,'curio_selections':json.dumps(selections,separators=(',',':'))}
    value=editing._snapshot(candidate,game)
    from jsonschema import Draft202012Validator
    from pathlib import Path
    spec=json.loads(Path(__file__).with_name('openapi.json').read_text())
    validator=Draft202012Validator({'$ref':'#/components/schemas/EditorERR','components':spec['components']})
    if next(validator.iter_errors(value),None) is not None:
        raise TrackerError('legacy_repair_unavailable','Other legacy fields require review; nothing was changed.',409)
    return game,row,candidate,changes


def preview(db,owner,public,data):
    game,row,_,changes=_candidate(db,owner,public,data)
    permit=signing.dumps({'owner':owner,'id':public,'request':data,'changes':changes},salt=SALT,compress=True)
    if len(json.dumps({'action':'save',**data,'preview_token':permit}).encode())>8192:
        raise TrackerError('legacy_repair_unavailable','This repair exceeds the bounded review size; separate review is required.',409)
    return {'schema':'questlog.alfador-tracker.build-repair-preview.v1','id':public,'game':game,
        'revision':_revision(public,game,row),'changes':changes,'preview_token':permit,
        'expires_in':PREVIEW_SECONDS,'saved':False}


def save(db,owner,public,data):
    allowed={'game','expected_revision','selections','preview_token'}
    exact_fields(data,allowed,allowed)
    token=data['preview_token']
    if not isinstance(token,str) or len(token)>12000:raise TrackerError('invalid_request')
    request={k:v for k,v in data.items() if k!='preview_token'}
    try:permit=signing.loads(token,salt=SALT,max_age=PREVIEW_SECONDS)
    except signing.BadSignature:
        raise TrackerError('invalid_preview','Preview expired or was changed. Review it again.',409) from None
    if not isinstance(permit,dict) or permit.get('owner')!=owner or permit.get('id')!=public or permit.get('request')!=request:
        raise TrackerError('invalid_preview','The approved preview does not match this repair.',409)
    game,row,candidate,changes=_candidate(db,owner,public,request,lock=True)
    if permit.get('changes')!=changes:
        raise TrackerError('invalid_preview','Verified effect choices changed. Review them again.',409)
    from app.questlog_web.soulslike_build_history import record_snapshot,snapshot_from_row
    now=max(int(time.time()),int(row.get('updated_at') or 0)+1)
    record_snapshot(db,game,row['id'],snapshot_from_row(row,game),int(row.get('updated_at') or now),reason='imported')
    result=db.execute(text(f'''UPDATE {reads.TABLES[game]}
        SET curio_selections=:curios,updated_at=:now
        WHERE id=:id AND user_id=:owner
          AND (updated_at=:previous OR (updated_at IS NULL AND :previous IS NULL))'''),
        {'curios':candidate['curio_selections'],'now':now,'id':row['id'],'owner':owner,'previous':row.get('updated_at')})
    if result.rowcount!=1:raise TrackerError('revision_conflict',status=409)
    _,candidate=editing._load(db,owner,public)
    version,_=record_snapshot(db,game,row['id'],snapshot_from_row(candidate,game),now,reason='tracker_legacy_repair')
    # Caller still owns commit and final authorization/audit. Do not hydrate or
    # normalize unrelated stored fields as a side effect of this targeted Save.
    return {'schema':'questlog.alfador-tracker.build-repair-result.v1','id':public,'game':game,
        'revision':_revision(public,game,candidate),'history_version':version,'saved':True,
        'changed_fields':['curio_selections'],'changes':changes}
