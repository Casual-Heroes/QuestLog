"""Independent online gameplay authority. No Core, legacy keys, XP or save writes.

Game observations are client reports, never anti-cheat attestation. All changes
use one owned enrollment, exact release and revision under a parent-row lock.
"""
from copy import deepcopy
from datetime import datetime
import json
import re
import time

from sqlalchemy import select, insert, update, text, inspect, func
from sqlalchemy.exc import IntegrityError

from . import gameplay_schema as s, enrollment, enrollment_schema, reads, service
from .protocol import (SCOPES, PLAY_CONTROL_SCOPE, PLAY_DEATH_SCOPE, PLAY_PROGRESS_SCOPE,
    PLAY_ITEMS_SCOPE, JOURNEY_LIFECYCLE_SCOPE, TrackerError, exact_fields, identifier, opaque, purpose_hash)

ROOT = '/api/v1/alfador-tracker/gameplay/'
PLAY_SCOPES = (PLAY_CONTROL_SCOPE, PLAY_DEATH_SCOPE, PLAY_PROGRESS_SCOPE, PLAY_ITEMS_SCOPE)
LEASE_MS = 6000
GRACE_MS = 300000
MAX_EVENTS = 100000


def ready(db):
    inspector = inspect(db.connection())
    return all(inspector.has_table(table.name) and {v['name'] for v in inspector.get_columns(table.name)}==set(table.c.keys())
        for table in s.metadata.tables.values())


def enabled(db):
    if not ready(db):
        return False
    return bool(db.execute(select(s.policy.c.enabled).where(s.policy.c.id=='gameplay')).scalar_one_or_none())


def descriptor(db):
    p = service.policy(db, active=False)
    installed = ready(db)
    registered = set(p['scopes'].split())
    active = bool(installed and p['enabled'] and enabled(db))
    stream_verified = db.execute(select(s.policy.c.stream_verified_at).where(s.policy.c.id=='gameplay')).scalar_one_or_none() if installed else None
    from .recovery import descriptor as recovery_descriptor
    recovery=recovery_descriptor(db)
    return {'schema':'questlog.tracker-gameplay-manifest.v1','contract_version':'1.0.0',
        'schema_installed':installed, 'enabled':active,
        'scope_registration':{value:value in registered for value in PLAY_SCOPES},
        'enrollment_required':True, 'fresh_explicit_consent_required':True,
        'control_url_template':ROOT+'journeys/{id}/control/',
        'heartbeat_url_template':ROOT+'journeys/{id}/heartbeat/',
        'events_url_template':ROOT+'journeys/{id}/events/',
        'state_url_template':ROOT+'journeys/{id}/state/',
        'items_url_template':ROOT+'journeys/{id}/items/',
        'operation_url_template':ROOT+'journeys/{id}/operations/{key}/',
        'openapi_url':ROOT+'openapi/', 'supported_games':['elden_ring','err'],
        'heartbeat_interval_seconds':2,'liveness_lease_seconds':6,'sitting_grace_seconds':300,
        'maximum_event_batch':50,'maximum_event_request_bytes':16384,
        'event_maximum_age_seconds':30,'offline_replay':'requires_review_not_automatic',
        'legacy_migration_enabled':False,'device_recovery_enabled':recovery['enabled'],'recovery':recovery,
        'updates':{'transport':'dedicated_authenticated_sse','enabled':bool(active and stream_verified),
            'url_template':ROOT+'stream/{id}/','target_tick_seconds':1,
            'measured_gameplay_to_desktop_latency_ms':None,'owner_end_to_end_acceptance':False}}


def _number(value):
    return reads._count(value, 999999999999) or 0


def _revision(state, binding, row):
    return reads.revision({'binding':binding['revision'],'release':binding['release_json'],
        'version':state['version'] if state else 0,
        'persisted':{**{key:row.get(key) for key in ('ended_at','death_count','rage_pct','hollow_streak',
            'last_attempted_boss_key')},'is_paused':bool(row.get('is_paused'))},'children':row.get('_child_revision')})


def _refresh_view(db,principal,binding,row):
    from .status import _identity, overall_death_metric
    from app.questlog_web.soulslike_boss_catalog import boss_was_defeated
    bosses=[dict(value) for value in db.execute(text('SELECT b.boss_key,b.is_defeated,b.defeated_at '
        'FROM sl_session_bosses b JOIN sl_collection_sessions j ON j.id=b.session_id '
        'WHERE j.id=:id AND j.user_id=:owner ORDER BY b.boss_key LIMIT 1001'),
        {'id':row['id'],'owner':principal.owner}).mappings()]
    if len(bosses)>1000:
        raise TrackerError('boss_snapshot_capacity_exceeded',status=503)
    entries=list(db.execute(text('SELECT c.id,c.is_collected FROM sl_collection_item_status c '
        'JOIN sl_collection_sessions j ON j.id=c.session_id WHERE j.id=:id AND j.user_id=:owner '
        'ORDER BY c.id LIMIT 20001'),{'id':row['id'],'owner':principal.owner}).mappings())
    if len(entries)>20000:
        raise TrackerError('collection_snapshot_capacity_exceeded',status=503)
    flags={_identity(principal.owner,binding['journey_id'],'collections',value['id']):
        bool(value['is_collected']) if value['is_collected'] in (0,1) else None for value in entries}
    defeated,overall=overall_death_metric(reads._count(row['death_count'],999999999999),bosses)
    groups=list(db.execute(text('SELECT d.boss_key,d.boss_name,COUNT(*) AS n FROM sl_death_events d '
        'JOIN sl_collection_sessions j ON j.id=d.session_id WHERE j.id=:id AND j.user_id=:owner '
        'GROUP BY d.boss_key,d.boss_name LIMIT 1001'),{'id':row['id'],'owner':principal.owner}).mappings())
    if len(groups)>1000:
        raise TrackerError('death_summary_capacity_exceeded',status=503)
    by_boss={}
    for value in groups:
        if value['boss_key']:
            by_boss[value['boss_key']]=by_boss.get(value['boss_key'],0)+int(value['n'])
    attributed=sum(int(value['n']) for value in groups if value['boss_name'] is not None)
    total=_number(row['death_count']); focus=row['last_attempted_boss_key']
    row['_child_revision']=reads.revision({'bosses':bosses,'collections':flags})
    row['_view']={'bosses':{value['boss_key']:boss_was_defeated(value['is_defeated'],value['defeated_at']) for value in bosses},
        'defeated_bosses':defeated,'overall_deaths_per_boss':overall,
        'deaths_per_boss':by_boss,'current_boss_deaths':by_boss.get(focus,0) if focus else None,
        'boss_deaths_total':attributed,'non_boss_deaths_total':max(0,total-attributed),
        'death_breakdown_valid':attributed<=total,
        'collections':{'revision':reads.revision(flags),'total':len(flags),'collected':sum(value is True for value in flags.values()),
            'unknown':sum(value is None for value in flags.values()),'flags':flags if len(flags)<=1000 else None,
            'requires_pages':len(flags)>1000}}


def _authorize(db, principal, public, scope=None, *, allow_ended=False):
    identifier(public)
    if SCOPES[2] not in principal.scopes:
        raise TrackerError('insufficient_scope', status=403)
    from . import tracking_setup
    if scope and scope not in principal.scopes and not tracking_setup.ready(db):
        raise TrackerError('insufficient_scope', status=403)
    if scope and not db.execute(text('SELECT email_verified FROM web_users WHERE id=:owner'),
                                {'owner': principal.owner}).scalar_one_or_none():
        raise TrackerError('verify_email', status=403)
    if not enabled(db):
        raise TrackerError('gameplay_disabled', status=403)
    # Native wrapper verifies the actual grant/account/scope before and after.
    binding = db.execute(select(enrollment_schema.bindings).where(
        enrollment_schema.bindings.c.owner_id==principal.owner,
        enrollment_schema.bindings.c.journey_id==public,
        enrollment_schema.bindings.c.grant_id==principal.grant)).mappings().first()
    if not binding:
        raise TrackerError('enrollment_required_for_this_device',status=409)
    mapping = reads._resource(db,principal.owner,'journey',public)
    suffix = ' FOR UPDATE' if db.bind.dialect.name!='sqlite' else ''
    # Exact parent ownership and row lock; never resolve through a capability.
    row = db.execute(text('SELECT id,user_id,game,game_mode,ended_at,is_archived,is_hardcore,'
        'death_count,session_death_count,lifetime_playtime_sec,listener_session_sec,app_streak_sec,'
        'longest_life_sec,rage_pct,hollow_streak,last_attempted_boss_key,last_attempted_boss,'
        'time_in_hollow_sec,hollow_entered_at,timing_mode,session_start_ts,leaderboard_submitted_at,'
        'is_paused,listener_last_ping,listener_game_running '
        'FROM sl_collection_sessions WHERE id=:id AND user_id=:owner AND COALESCE(is_archived,0)!=2'+suffix),
        {'id':mapping['source_id'],'owner':principal.owner}).mappings().first()
    if not row or reads._journey_game(row)!=binding['game'] or row['id']!=binding['source_id']:
        raise TrackerError('not_found',status=404)
    # Recovery takes the same parent lock. Re-read after waiting for it: an old
    # device must not authorize from the pre-lock enrollment snapshot.
    binding = db.execute(select(enrollment_schema.bindings).where(
        enrollment_schema.bindings.c.id==binding['id'],
        enrollment_schema.bindings.c.owner_id==principal.owner,
        enrollment_schema.bindings.c.grant_id==principal.grant).with_for_update()).mappings().first()
    if not binding:
        raise TrackerError('enrollment_required_for_this_device',status=409)
    setup_scopes = frozenset()
    if scope and not set((PLAY_CONTROL_SCOPE, PLAY_DEATH_SCOPE, PLAY_PROGRESS_SCOPE)) <= principal.scopes:
        binding_key = tracking_setup.binding_fingerprint([
            binding['id'], binding['source_id'], binding['save_digest'], binding['character_digest'], binding['save_slot'],
        ])
        setup_scopes = tracking_setup.scoped_play(
            db, principal.owner, principal.grant, binding['game'], public, int(time.time()), binding_key=binding_key)
    if scope and scope not in principal.scopes | setup_scopes:
        raise TrackerError('insufficient_scope', status=403)
    if row['is_hardcore'] or (row['ended_at'] is not None and not allow_ended):
        raise TrackerError('journey_ineligible',status=409)
    if scope:
        inspector=inspect(db.connection())
        if row['leaderboard_submitted_at'] is not None or any(inspector.has_table(table) and db.execute(text(
            f'SELECT 1 FROM {table} WHERE session_id=:id LIMIT 1'),{'id':row['id']}).first()
            for table in ('sl_tournament_entries','sl_leaderboard_entries')):
            raise TrackerError('competitive_journey_requires_site_review',status=409)
    from .release_transition import binding_release_mode
    release_mode = binding_release_mode(db, binding)
    if release_mode is None:
        raise TrackerError('release_changed',status=409)
    state = db.execute(select(s.state).where(s.state.c.binding_id==binding['id'],
        s.state.c.owner_id==principal.owner).with_for_update()).mappings().first()
    binding,row=dict(binding),dict(row)
    binding['catalog_transition_timing_only'] = release_mode == 'timing_only'
    binding['setup_scopes'] = setup_scopes
    _refresh_view(db,principal,binding,row)
    return binding,row,dict(state) if state else None


def _initial(binding,row,now):
    if reads._count(row['lifetime_playtime_sec'],999999999999) is None or reads._count(row['death_count'],999999999999) is None:
        raise TrackerError('unknown_baseline_requires_review',status=409)
    return dict(binding_id=binding['id'],owner_id=binding['owner_id'],journey_id=binding['journey_id'],
        source_id=row['id'],version=0,mode='disarmed',game_running=False,epoch=opaque(),
        last_seen_ms=0,accounted_ms=now,sitting_epoch_ms=now,life_epoch_ms=now,
        session_ms=0,life_ms=0,lifetime_ms=_number(row['lifetime_playtime_sec'])*1000,
        longest_ms=_number(row['longest_life_sec'])*1000,session_deaths=0,last_death_ms=0,
        pulse_sequence=0,pulse_digest=None,pulse_reply=None,last_changes='[]',
        fury_base=_number(row['rage_pct']),hollow_base=_number(row['hollow_streak']))


def advance(state, now):
    result = dict(state)
    if state['mode']=='running' and state['game_running']:
        until = min(now,state['last_seen_ms']+LEASE_MS)
        delta = max(0,until-state['accounted_ms'])
        for key in ('session_ms','life_ms','lifetime_ms'):
            result[key]+=delta
        result['longest_ms']=max(result['longest_ms'],result['life_ms'])
    result['accounted_ms']=max(now,state['accounted_ms'])
    return result


def _persist(db,state,row):
    # All clock values are server-integrated. No client duration is accepted.
    db.execute(update(s.state).where(s.state.c.binding_id==state['binding_id'],
        s.state.c.owner_id==state['owner_id']).values(**{k:v for k,v in state.items() if k not in ('binding_id','owner_id')}))
    values=dict(owner=state['owner_id'],id=row['id'],lifetime=state['lifetime_ms']//1000,
        session=state['session_ms']//1000,life=state['life_ms']//1000,longest=state['longest_ms']//1000,
        deaths=state['session_deaths'],paused=state['mode']!='running',
        running=state['mode']=='running' and state['game_running'],ping=state['last_seen_ms']//1000,
        sitting=state['sitting_epoch_ms']//1000,life_epoch=state['life_epoch_ms']//1000)
    db.execute(text('UPDATE sl_collection_sessions SET lifetime_playtime_sec=:lifetime,'
        'listener_session_sec=:session,app_session_sec=:session,app_streak_sec=:life,'
        'longest_life_sec=:longest,app_longest_sec=:longest,session_death_count=:deaths,'
        'is_paused=:paused,listener_game_running=:running,listener_last_ping=:ping,'
        'session_start_ts=:sitting,current_life_start=:life_epoch '
        'WHERE id=:id AND user_id=:owner'),values)
    row.update(lifetime_playtime_sec=values['lifetime'],listener_session_sec=values['session'],
        app_streak_sec=values['life'],longest_life_sec=values['longest'],session_death_count=values['deaths'],
        is_paused=values['paused'],listener_game_running=values['running'],listener_last_ping=values['ping'])


def projection(binding,row,state,now):
    actual = advance(state,now) if state else _initial(binding,row,now)
    stale = not actual['last_seen_ms'] or not 0<=now-actual['last_seen_ms']<=LEASE_MS
    running = actual['mode']=='running' and actual['game_running'] and not stale and row['ended_at'] is None
    total = _number(row['death_count']); seconds = actual['lifetime_ms']//1000
    session = actual['session_ms']//1000
    def rate(deaths,clock):
        return round(deaths*3600/clock,1) if clock>0 else None
    return {'schema':'questlog.tracker-gameplay-state.v1','journey_id':binding['journey_id'],
        'game':binding['game'],'release':json.loads(binding['release_json']),
        'binding_id':binding['id'],'binding_revision':binding['revision'],
        'progress_revision':_revision(state,binding,row),'version':actual['version'],
        'state':'ended' if row['ended_at'] is not None else actual['mode'] if state else 'not_started',
        'game_running':actual['game_running'],'fresh':not stale,
        'observed_at':reads.timestamp(now/1000),'lease_expires_at':reads.timestamp((actual['last_seen_ms']+LEASE_MS)/1000) if actual['last_seen_ms'] else None,
        'timer_command':'run' if running else 'hold','epoch':actual['epoch'] if state else None,
        'sitting_epoch':reads.timestamp(actual['sitting_epoch_ms']/1000),
        'life_epoch':reads.timestamp(actual['life_epoch_ms']/1000),
        'session_sec':session,'run_duration_sec':seconds,'lifetime_playtime_sec':seconds,
        'streak_sec':actual['life_ms']//1000,'longest_life_sec':actual['longest_ms']//1000,
        'total_deaths':total,'session_deaths':actual['session_deaths'],
        'session_deaths_per_hour':rate(actual['session_deaths'],session),
        'run_deaths_per_hour':rate(total,seconds),
        'current_boss_key':row['last_attempted_boss_key'],
        'fury':{'percentage':row['rage_pct'],'hollow_streak':row['hollow_streak'],
            'hollow_entered_at':reads.timestamp(row['hollow_entered_at']),
            'time_in_hollow_sec':_number(row['time_in_hollow_sec'])+
                (max(0,now//1000-row['hollow_entered_at']) if row['rage_pct']>=100 and row['hollow_entered_at'] and row['ended_at'] is None else 0)},
        **row.get('_view',{}),
        'changes':json.loads(actual['last_changes']), 'source':'client_reported_not_game_attested',
        'resync_required':True,'items_url':ROOT+'journeys/'+binding['journey_id']+'/items/'}


def read(db,principal,public,*,now=None):
    now = int(time.time()*1000) if now is None else now
    binding,row,state = _authorize(db,principal,public,allow_ended=True)
    return projection(binding,row,state,now)


def _input(data,binding,revision,extra):
    base={'game','release','binding_id','binding_revision','expected_revision'}
    exact_fields(data,base|set(extra),base|set(extra))
    if (data['game']!=binding['game'] or data['release']!=json.loads(binding['release_json']) or
            data['binding_id']!=binding['id'] or data['binding_revision']!=binding['revision']):
        raise TrackerError('binding_context_changed',status=409)
    if data['expected_revision']!=revision:
        raise TrackerError('revision_conflict',status=409)


def _operation(db,principal,public,binding,key,data,kind,now):
    enrollment.key(key)
    fingerprint=reads.revision({'kind':kind,'journey':public,'data':data})
    old=db.execute(select(s.operations).where(s.operations.c.id==key,
        s.operations.c.owner_id==principal.owner,s.operations.c.grant_id==principal.grant)).mappings().first()
    if old:
        if (old['owner_id']!=principal.owner or old['grant_id']!=principal.grant or
                old['binding_id']!=binding['id']):
            raise TrackerError('not_found',status=404)
        if old['request_digest']!=fingerprint:
            raise TrackerError('idempotency_conflict',status=409)
        if now-old['created_ms']>86400000:
            raise TrackerError('receipt_expired_reconcile',status=409)
        return fingerprint,json.loads(old['reply_json'])
    return fingerprint,None


def _receipt(db,principal,public,binding,key,fingerprint,result,now):
    db.execute(insert(s.operations).values(id=key,owner_id=principal.owner,grant_id=principal.grant,
        binding_id=binding['id'],journey_id=public,request_digest=fingerprint,
        reply_json=json.dumps(result,sort_keys=True),created_ms=now))
    return result


def control(db,principal,public,data,key,*,now=None,auto_reconnect=False):
    now=int(time.time()*1000) if now is None else now
    binding,row,state=_authorize(db,principal,public,PLAY_CONTROL_SCOPE,allow_ended=True)
    fingerprint,old=_operation(db,principal,public,binding,key,data,'control',now)
    if old:
        return old
    if row['ended_at'] is not None:
        raise TrackerError('journey_ineligible',status=409)
    _input(data,binding,_revision(state,binding,row),{'action'})
    action=data['action']
    if not isinstance(action,str) or action not in ('start','resume','pause','disarm','end'):
        raise TrackerError('invalid_request')
    if auto_reconnect and not ((state is None and action == 'start')
            or (state is not None and state['mode'] == 'running' and action == 'resume')):
        raise TrackerError('explicit_resume_required', status=409)
    if action=='end' and JOURNEY_LIFECYCLE_SCOPE not in principal.scopes:
        raise TrackerError('insufficient_scope',status=403)
    if state is None:
        if action!='start':
            raise TrackerError('start_required',status=409)
        if ((row['listener_game_running'] and row['listener_last_ping'] and now-row['listener_last_ping']*1000<10000)
                or (row['timing_mode']=='manual' and row['session_start_ts'] and not row['is_paused'])):
            raise TrackerError('another_tracker_active',status=409)
        state=_initial(binding,row,now)
        db.execute(insert(s.state).values(**state))
    state=advance(state,now)
    if action in ('start','resume'):
        if action=='start' and state['mode']=='running':
            raise TrackerError('already_started',status=409)
        if not auto_reconnect and now-state['last_seen_ms']>GRACE_MS:
            state.update(session_ms=0,session_deaths=0,sitting_epoch_ms=now,
                life_ms=0,life_epoch_ms=now)
        state.update(mode='running',game_running=False,last_seen_ms=now,accounted_ms=now,
            epoch=opaque(),pulse_sequence=0,pulse_digest=None,pulse_reply=None)
    elif action=='pause':
        state.update(mode='paused',game_running=False)
    else:
        state.update(mode='disarmed' if action=='disarm' else 'ended',game_running=False)
    if action=='end':
        _write_fury(db,principal.owner,row,row['rage_pct'],row['hollow_streak'],now,ending=True)
        db.execute(text('UPDATE sl_collection_sessions SET ended_at=:now WHERE id=:id AND user_id=:owner'),
            {'now':now//1000,'id':row['id'],'owner':principal.owner})
        row['ended_at']=now//1000
    state['version']+=1; state['last_changes']='[]'
    _persist(db,state,row)
    result=projection(binding,row,state,now)
    return _receipt(db,principal,public,binding,key,fingerprint,result,now)


def heartbeat(db,principal,public,data,*,now=None):
    now=int(time.time()*1000) if now is None else now
    binding,row,state=_authorize(db,principal,public,PLAY_CONTROL_SCOPE)
    exact_fields(data,{'game','release','binding_id','binding_revision','epoch','sequence','game_running'},
        {'game','release','binding_id','binding_revision','epoch','sequence','game_running'})
    if not state or state['mode'] not in ('running','paused'):
        raise TrackerError('tracker_not_armed',status=409)
    if (data['game']!=binding['game'] or data['release']!=json.loads(binding['release_json']) or
        data['binding_id']!=binding['id'] or data['binding_revision']!=binding['revision'] or data['epoch']!=state['epoch']):
        raise TrackerError('binding_context_changed',status=409)
    if type(data['sequence']) is not int or not 1<=data['sequence']<=2147483647 or type(data['game_running']) is not bool:
        raise TrackerError('invalid_request')
    fingerprint=reads.revision(data)
    if data['sequence']==state['pulse_sequence'] and fingerprint==state['pulse_digest']:
        return json.loads(state['pulse_reply'])
    if data['sequence']<=state['pulse_sequence']:
        raise TrackerError('stale_heartbeat',status=409)
    if now-state['last_seen_ms']>GRACE_MS:
        raise TrackerError('explicit_resume_required',status=409)
    state=advance(state,now)
    state.update(last_seen_ms=now,accounted_ms=now,game_running=data['game_running'],
        pulse_sequence=data['sequence'],pulse_digest=fingerprint)
    _persist(db,state,row)
    # Compute revision after synchronizing legacy fields; heartbeat does not
    # advance the event/control version, but no stale optimistic write is merged.
    result=projection(binding,row,state,now)
    state['pulse_reply']=json.dumps(result,sort_keys=True)
    db.execute(update(s.state).where(s.state.c.binding_id==binding['id'],s.state.c.owner_id==principal.owner).values(pulse_reply=state['pulse_reply']))
    return result


def _event_shape(item,now):
    if not isinstance(item,dict) or not isinstance(item.get('kind'),str):
        raise TrackerError('invalid_event')
    shapes={'death':{'boss_key'},'encounter':{'boss_key'},'boss':{'boss_key','defeated'},
        'collection':{'item_id','collected'}}
    if item['kind'] not in shapes:
        raise TrackerError('unsupported_event')
    fields={'event_id','kind','observed_at'}|shapes[item['kind']]
    exact_fields(item,fields,fields)
    enrollment.key(item['event_id'])
    try:
        stamp=item['observed_at']
        if not isinstance(stamp,str) or len(stamp)>40:
            raise ValueError()
        parsed=datetime.fromisoformat(stamp.replace('Z','+00:00'))
        if parsed.tzinfo is None:
            raise ValueError()
        observed=int(parsed.timestamp()*1000)
    except (ValueError,TypeError,OverflowError):
        raise TrackerError('invalid_observation_time') from None
    if not now-30000<=observed<=now+5000:
        raise TrackerError('offline_observation_requires_review',status=409)
    if 'boss_key' in item and not (item['boss_key'] is None and item['kind'] in ('death','encounter')):
        if not isinstance(item['boss_key'],str) or not 1<=len(item['boss_key'])<=200:
            raise TrackerError('invalid_encounter')
    for name in ('defeated','collected'):
        if name in item and type(item[name]) is not bool:
            raise TrackerError('invalid_event')
    if item['kind']=='collection' and (not isinstance(item['item_id'],str) or not re.fullmatch('[a-f0-9]{40}',item['item_id'])):
        raise TrackerError('invalid_collection_identity')


def _boss(db,owner,source,key):
    row=db.execute(text('SELECT b.id,b.boss_key,b.boss_name,b.is_defeated,b.defeated_at,b.tier '
        'FROM sl_session_bosses b JOIN sl_collection_sessions j ON j.id=b.session_id '
        'WHERE j.id=:id AND j.user_id=:owner AND b.boss_key=:key'),
        {'id':source,'owner':owner,'key':key}).mappings().all()
    if len(row)!=1:
        raise TrackerError('unknown_or_ambiguous_encounter',status=409)
    return dict(row[0])


def _fury_history(db,state):
    rows=db.execute(select(s.events).where(s.events.c.owner_id==state['owner_id'],
        s.events.c.binding_id==state['binding_id'],s.events.c.kind.in_(('death','boss')))
        .order_by(s.events.c.version,s.events.c.ordinal).limit(MAX_EVENTS+1)).mappings().all()
    if len(rows)>MAX_EVENTS:
        raise TrackerError('history_capacity_exceeded',status=503)
    return list(rows)


def _fury_replay(state,history):
    from app.questlog_web.views_soulslike import _fury_after_death,_boss_fury_recovery
    fury,hollow=state['fury_base'],state['hollow_base']
    for event in history:
        item=json.loads(event['payload_json'])
        if event['reversed_by'] or not item.get('_applied'):
            continue
        if event['kind']=='death':
            fury,hollow=_fury_after_death(fury,hollow)
        elif item['defeated']:
            result=_boss_fury_recovery(fury,hollow,item['_tier'])
            fury,hollow=result['rage_pct'],result['hollow_streak']
    return fury,hollow


def _write_fury(db,owner,row,fury,hollow,now,ending=False):
    from app.questlog_web.views_soulslike import _rage_name
    entered=row['hollow_entered_at']; total=_number(row['time_in_hollow_sec'])
    if entered and (fury<100 or ending):
        total+=max(0,now//1000-entered); entered=None
    if fury>=100 and entered is None and not ending:
        entered=now//1000
    if fury<100:
        entered=None
    row.update(rage_pct=fury,hollow_streak=hollow,hollow_entered_at=entered,time_in_hollow_sec=total)
    db.execute(text('UPDATE sl_collection_sessions SET rage_pct=:fury,hollow_streak=:hollow,rage_name=:name,'
        'hollow_entered_at=:entered,time_in_hollow_sec=:total WHERE id=:id AND user_id=:owner'),
        {'fury':fury,'hollow':hollow,'name':_rage_name(fury),'entered':entered,'total':total,'id':row['id'],'owner':owner})


def _apply_event(db,principal,binding,row,state,item,now,collection_cache):
    from app.questlog_web.views_soulslike import _fury_after_death,_boss_fury_recovery,_rage_name
    from app.questlog_web.soulslike_boss_catalog import boss_was_defeated
    item=deepcopy(item); kind=item['kind']; item['_applied']=False
    result={'event_id':item['event_id'],'kind':kind,'applied':False}
    params={'owner':principal.owner,'id':row['id']}
    if kind=='death':
        if item['boss_key']!=row['last_attempted_boss_key']:
            raise TrackerError('encounter_focus_changed',status=409)
        boss=_boss(db,principal.owner,row['id'],item['boss_key']) if item['boss_key'] else None
        if state['last_death_ms'] and now-state['last_death_ms']<8000:
            result['reason']='server_death_cooldown'
            return item,result
        if _number(row['death_count'])>=999999999999:
            raise TrackerError('death_counter_limit',status=409)
        db.execute(text('INSERT INTO sl_death_events (session_id,boss_name,boss_key,area_name,died_at,life_duration_sec) '
            'VALUES (:id,:name,:key,NULL,:now,:life)'),
            {'id':row['id'],'name':boss['boss_name'] if boss else None,'key':item['boss_key'],
                'now':now//1000,'life':state['life_ms']//1000})
        row['death_count']=_number(row['death_count'])+1
        life_duration=state['life_ms']//1000
        state['session_deaths']+=1; state['last_death_ms']=now
        state['life_ms']=0; state['life_epoch_ms']=now
        fury,hollow=_fury_after_death(row['rage_pct'],row['hollow_streak'])
        _write_fury(db,principal.owner,row,fury,hollow,now)
        db.execute(text('UPDATE sl_collection_sessions SET death_count=:total,last_death_boss=:boss,'
            'total_survival_sec=COALESCE(total_survival_sec,0)+:life WHERE id=:id AND user_id=:owner'),
            {**params,'total':row['death_count'],'boss':boss['boss_name'] if boss else None,'life':life_duration})
        item['_applied']=True
    elif kind=='encounter':
        boss=_boss(db,principal.owner,row['id'],item['boss_key']) if item['boss_key'] else None
        if boss and boss_was_defeated(boss['is_defeated'],boss['defeated_at']):
            raise TrackerError('encounter_already_defeated',status=409)
        row['last_attempted_boss_key']=item['boss_key']
        row['last_attempted_boss']=boss['boss_name'] if boss else None
        db.execute(text('UPDATE sl_collection_sessions SET last_attempted_boss_key=:key,last_attempted_boss=:name '
            'WHERE id=:id AND user_id=:owner'),{**params,'key':item['boss_key'],'name':row['last_attempted_boss']})
        item['_applied']=True
    elif kind=='boss':
        boss=_boss(db,principal.owner,row['id'],item['boss_key'])
        before=boss_was_defeated(boss['is_defeated'],boss['defeated_at'])
        if before!=item['defeated']:
            item['_tier']=boss['tier']
            if item['defeated']:
                recovery=_boss_fury_recovery(row['rage_pct'],row['hollow_streak'],boss['tier'])
                fury,hollow=recovery['rage_pct'],recovery['hollow_streak']
            else:
                history=_fury_history(db,state)
                if _fury_replay(state,history)!=(row['rage_pct'],row['hollow_streak']):
                    raise TrackerError('external_fury_change_requires_review',status=409)
                original=next((event for event in reversed(history) if event['kind']=='boss' and not event['reversed_by']
                    and (lambda payload: payload.get('_applied') and payload['defeated'] and payload['boss_key']==item['boss_key'])(json.loads(event['payload_json']))),None)
                if not original:
                    raise TrackerError('legacy_boss_reversal_requires_review',status=409)
                db.execute(update(s.events).where(s.events.c.owner_id==principal.owner,
                    s.events.c.binding_id==binding['id'],s.events.c.id==original['id']).values(reversed_by=item['event_id']))
                history=[{**dict(event),'reversed_by':item['event_id']} if event['id']==original['id'] else event for event in history]
                fury,hollow=_fury_replay(state,history)
            db.execute(text('UPDATE sl_session_bosses SET is_defeated=:defeated,defeated_at=:at WHERE id=:boss AND session_id=:id'),
                {'defeated':item['defeated'],'at':now//1000 if item['defeated'] else boss['defeated_at'],
                    'boss':boss['id'],'id':row['id']})
            _write_fury(db,principal.owner,row,fury,hollow,now)
            if item['defeated'] and row['last_attempted_boss_key']==item['boss_key']:
                row['last_attempted_boss_key']=None; row['last_attempted_boss']=None
                db.execute(text('UPDATE sl_collection_sessions SET last_attempted_boss_key=NULL,last_attempted_boss=NULL '
                    'WHERE id=:id AND user_id=:owner'),params)
            item['_applied']=True
    else:
        from .status import _identity
        if not collection_cache:
            rows=db.execute(text('SELECT c.id,c.item_name,c.item_type FROM sl_collection_item_status c '
                'JOIN sl_collection_sessions j ON j.id=c.session_id WHERE j.id=:id AND j.user_id=:owner '
                'ORDER BY c.id LIMIT 20001'),params).mappings().all()
            if len(rows)>20000:
                raise TrackerError('collection_capacity_exceeded',status=503)
            collection_cache.update({_identity(principal.owner,binding['journey_id'],'collections',value['id']):value for value in rows})
        found=collection_cache.get(item['item_id'])
        if found is None:
            raise TrackerError('unknown_collection_row',status=409)
        db.execute(text('UPDATE sl_collection_item_status SET is_collected=:value,collected_at=:at,'
            "collection_method='alfador_independent' WHERE id=:item AND session_id=:id"),
            {'value':item['collected'],'at':now//1000 if item['collected'] else None,'item':found['id'],'id':row['id']})
        result.update(item_id=item['item_id'],name=found['item_name'],category=found['item_type'],collected=item['collected'],
            provenance='alfador_independent',equipped_state='not_implied')
        item['_applied']=True
    result['applied']=item['_applied']
    if 'boss_key' in item:
        result['boss_key']=item['boss_key']
    if 'defeated' in item:
        result['defeated']=item['defeated']
    return item,result


def ingest(db,principal,public,data,key,*,now=None):
    now=int(time.time()*1000) if now is None else now
    binding,row,state=_authorize(db,principal,public,PLAY_CONTROL_SCOPE,allow_ended=True)
    if not isinstance(data,dict) or not isinstance(data.get('events'),list) or not 1<=len(data['events'])<=50:
        raise TrackerError('invalid_event_batch')
    permission={'death':PLAY_DEATH_SCOPE,'boss':PLAY_PROGRESS_SCOPE,'encounter':PLAY_PROGRESS_SCOPE,'collection':PLAY_ITEMS_SCOPE}
    effective_scopes = principal.scopes | binding['setup_scopes']
    ids=[]
    for item in data['events']:
        _event_shape(item,now)
        if permission[item['kind']] not in effective_scopes:
            raise TrackerError('insufficient_scope',status=403)
        ids.append(item['event_id'])
    if len(set(ids))!=len(ids) or sum(v['kind']=='death' for v in data['events'])>1:
        raise TrackerError('duplicate_or_delayed_event_batch')
    targets=[(item['kind'],item.get('item_id',item.get('boss_key'))) for item in data['events'] if item['kind'] in ('boss','collection')]
    if len(set(targets))!=len(targets):
        raise TrackerError('duplicate_event_target')
    fingerprint,old=_operation(db,principal,public,binding,key,data,'events',now)
    if old:
        return old
    _input(data,binding,_revision(state,binding,row),{'events'})
    if binding['catalog_transition_timing_only'] and any(
            item['kind'] != 'death' or item['boss_key'] is not None for item in data['events']):
        raise TrackerError('release_changed', status=409)
    if (not state or state['mode']!='running' or not state['game_running'] or
            not 0<=now-state['last_seen_ms']<=LEASE_MS or row['ended_at'] is not None):
        raise TrackerError('live_running_tracker_required',status=409)
    count=db.execute(select(func.count()).select_from(s.events).where(s.events.c.owner_id==principal.owner,
        s.events.c.binding_id==binding['id'])).scalar_one()
    if count+len(data['events'])>MAX_EVENTS:
        raise TrackerError('event_capacity_exceeded',status=409)
    state=advance(state,now); state['version']+=1
    results=[]; collection_cache={}
    for ordinal,item in enumerate(data['events']):
        old_event=db.execute(select(s.events).where(s.events.c.id==item['event_id'],
            s.events.c.owner_id==principal.owner,s.events.c.binding_id==binding['id'])).mappings().first()
        if old_event:
            if old_event['request_digest']!=reads.revision(item):
                raise TrackerError('event_identity_conflict',status=409)
            results.append({'event_id':item['event_id'],'kind':item['kind'],'applied':False,'reason':'already_recorded'})
            continue
        stored,result=_apply_event(db,principal,binding,row,state,item,now,collection_cache)
        db.execute(insert(s.events).values(id=item['event_id'],owner_id=principal.owner,binding_id=binding['id'],
            journey_id=public,kind=item['kind'],request_digest=reads.revision(item),payload_json=json.dumps(stored,sort_keys=True),
            received_ms=now,version=state['version'],ordinal=ordinal,reversed_by=None))
        results.append(result)
    state['last_changes']=json.dumps(results,sort_keys=True)
    _persist(db,state,row)
    _refresh_view(db,principal,binding,row)
    result=projection(binding,row,state,now)
    result['event_results']=results
    return _receipt(db,principal,public,binding,key,fingerprint,result,now)


def operation(db,principal,public,key,*,now=None):
    now=int(time.time()*1000) if now is None else now
    binding,_,_=_authorize(db,principal,public,PLAY_CONTROL_SCOPE,allow_ended=True)
    enrollment.key(key)
    row=db.execute(select(s.operations).where(s.operations.c.id==key,s.operations.c.owner_id==principal.owner,
        s.operations.c.grant_id==principal.grant,s.operations.c.journey_id==public,s.operations.c.binding_id==binding['id'])).mappings().first()
    if not row:
        raise TrackerError('not_found',status=404)
    reply=json.loads(row['reply_json'])
    scopes={'death':PLAY_DEATH_SCOPE,'encounter':PLAY_PROGRESS_SCOPE,'boss':PLAY_PROGRESS_SCOPE,'collection':PLAY_ITEMS_SCOPE}
    if any(scopes[event['kind']] not in principal.scopes for event in reply.get('event_results',[])):
        raise TrackerError('insufficient_scope',status=403)
    expired=now-row['created_ms']>86400000
    return {'schema':'questlog.tracker-gameplay-operation.v1','status':'committed_receipt_expired' if expired else 'committed',
        'safe_to_retry':False,'reply':None if expired else reply}


def items(db,principal,public,query):
    binding,row,state=_authorize(db,principal,public,allow_ended=True)
    limit=query.get('limit','25'); offset=query.get('offset','0')
    if any(not isinstance(value,str) or not value.isascii() or not value.isdecimal() for value in (limit,offset)) or not 1<=int(limit)<=50 or not 0<=int(offset)<=MAX_EVENTS:
        raise TrackerError('invalid_request')
    revision=_revision(state,binding,row)
    if query.get('expected_revision') and query['expected_revision']!=revision:
        raise TrackerError('revision_conflict',status=409)
    rows=db.execute(text('SELECT c.id,c.item_name,c.item_type,c.is_collected,c.collection_method '
        'FROM sl_collection_item_status c JOIN sl_collection_sessions j ON j.id=c.session_id '
        'WHERE j.id=:id AND j.user_id=:owner ORDER BY c.id LIMIT :limit OFFSET :offset'),
        {'id':row['id'],'owner':principal.owner,'limit':int(limit)+1,'offset':int(offset)}).mappings().all()
    from .status import _identity
    return {'schema':'questlog.tracker-gameplay-items.v1','journey_id':public,'progress_revision':revision,
        'items':[{'id':_identity(principal.owner,public,'collections',value['id']),'name':value['item_name'],
            'category':value['item_type'],'collected':bool(value['is_collected']) if value['is_collected'] in (0,1) else None,
            'provenance':value['collection_method'],'equipped_state':'not_implied'} for value in rows[:int(limit)]],
        'next_offset':int(offset)+int(limit) if len(rows)>int(limit) else None,'missing_rows':'unknown_not_false'}


def stream_frame(raw_token,app_version,protocol,journey_id,after_revision):
    from .database import session
    with session() as db:
        principal=service.authenticate(db,raw_token,SCOPES[2],app_version,protocol)
        if not ready(db) or not db.execute(select(s.policy.c.stream_verified_at).where(s.policy.c.id=='gameplay')).scalar_one_or_none():
            raise TrackerError('stream_not_activated',status=503)
        count=service.rate(db,'gameplay-stream:'+principal.grant,300)
        db.commit()
        frame=read(db,principal,journey_id)
        service.authenticate(db,raw_token,SCOPES[2],app_version,protocol,final=True)
        # Bounded sampled audit, not a sensitive full snapshot on every tick.
        if count==1 or count%60==0:
            service.audit(db,'gameplay_stream','allow','authorized_update_sample',
                owner=principal.owner,grant=principal.grant,app_version=app_version)
        return {'revision':frame['progress_revision'],'state':frame,
            'owner_key':purpose_hash('gameplay-stream-owner',principal.owner)}
