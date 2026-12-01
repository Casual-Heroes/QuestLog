"""Bounded invocation of the same fixed JavaScript used by the R2 matchup UI.

Not a generic script runner. No shell, caller executable/path, inherited secret
environment, eval, model code, network tools, or persistent state are exposed.
"""
import hashlib
import json
from pathlib import Path
import subprocess
from threading import BoundedSemaphore

from .catalog import BUILD_ID, builder_payloads, catalog, validate_build_state

_SLOTS = BoundedSemaphore(1)


def analyze(snapshot, options=None, *, matchup=False):
    from app.corvus_gateway.game_services import exact, fail, integer
    from .views import api_r2_prisms, api_r2_systems
    from app.corvus_gateway.game_services import _snapshot_request
    options = dict(options or {})
    exact(options, {'boss_id', 'scenario', 'status_count', 'difficulty', 'world_level', 'power_level', 'players'})
    if options.get('scenario', 'static') not in {'static', 'triggered'}:
        fail('invalid_scenario')
    for key, low, high in [('status_count',0,5),('world_level',1,100),('power_level',0,20),('players',1,3)]:
        if key in options:integer(options[key],low,high)
    state = validate_build_state(snapshot)
    data = dict(builder_payloads())
    data['mods'] = [row for row in data['mods_mutators'] if row['kind'] == 'mod']
    data['mutators'] = [row for row in data['mods_mutators'] if row['kind'] == 'mutator']
    data['fragments'] = data['relic_fragments']
    data['prisms'] = json.loads(api_r2_prisms(_snapshot_request({})).content)
    data['systems'] = json.loads(api_r2_systems(_snapshot_request({})).content)
    difficulties = {row['id'] for row in data['systems']['difficulty'].get('difficulties', [])}
    if options.get('difficulty') and options['difficulty'] not in difficulties:
        fail('invalid_difficulty')
    boss = {}
    encounter_type = 'bosses'
    if matchup:
        if not isinstance(options.get('boss_id'),str) or len(options['boss_id']) > 191:
            fail('boss_required')
        for category in ('bosses','aberrations'):
            boss = next((row for row in catalog(category) if row['source_id'] == options['boss_id']), None)
            if boss:
                encounter_type = category
                break
        if not boss:fail('boss_not_found',404)
    elif 'boss_id' in options:
        fail('boss_requires_matchup_operation')
    root = Path(__file__).resolve().parent
    payload = json.dumps({'data':data,'state':state,'boss':boss,
                          'options':options,'encounterType':encounter_type},allow_nan=False).encode()
    if len(payload) > 16 * 1024 * 1024:fail('calculator_catalog_too_large',503)
    if not _SLOTS.acquire(blocking=False):fail('calculator_busy',429)
    try:
        source_files=(root/'static/questlog_web/r2_matchup.js',root/'calculate.js')
        digests=tuple(hashlib.sha256(path.read_bytes()).hexdigest() for path in source_files)
        result = subprocess.run(['/usr/bin/node','--max-old-space-size=128',str(root/'calculate.js')],
            input=payload,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=4,
            cwd=root,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},check=False)
        if digests!=tuple(hashlib.sha256(path.read_bytes()).hexdigest() for path in source_files):
            fail('calculator_changed_retry',503)
    except (OSError,subprocess.TimeoutExpired):fail('calculator_unavailable',503)
    finally:_SLOTS.release()
    if result.returncode or len(result.stdout) > 512 * 1024:fail('calculator_unavailable',503)
    try:output=json.loads(result.stdout)
    except (ValueError,UnicodeError):fail('calculator_unavailable',503)
    return {'schema':'questlog.r2.build-analysis.v1','game':'remnant_2','release':BUILD_ID,
            'calculator_sha256':digests[0],'runner_sha256':digests[1],
            'state':state,'boss':{'source_id':boss.get('source_id'),'name':boss.get('name')} if boss else None,
            'calculated':output}
