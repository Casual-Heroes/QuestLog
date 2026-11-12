"""Same-parent transaction boundary for legacy writes and native clock reads.

No legacy credential is accepted here and no enrollment is created. The caller
must already have derived the owner through the existing authentication layer.
"""
import time
from threading import Lock
from sqlalchemy import inspect, select, text
from . import gameplay_schema as s

_cache={}
_mutex=Lock()


def installed(db):
    # Cache only schema existence, never ownership, permissions or gameplay.
    key=db.get_bind(); now=time.monotonic()
    with _mutex:
        old=_cache.get(key)
    if old and now-old[0]<30:
        return old[1]
    present=(bool(db.execute(text("SELECT 1 FROM sqlite_master WHERE type='table' AND name=:name"),
        {'name':s.state.name}).first()) if key.dialect.name=='sqlite'
        else inspect(db.connection()).has_table(s.state.name))
    with _mutex:
        if len(_cache)>8:
            _cache.clear()
        _cache[key]=(now,present)
    return present


def legacy_write_conflict(db,token,owner):
    """Call INSIDE the legacy write transaction, before reading mutable state.

    Lock order matches native parent -> enrollment/state. Once a native Tracker
    has been explicitly disarmed, legacy clients may resume normally. Source
    installation alone and enrollment alone never block a legacy client.
    """
    if not installed(db):
        return None
    suffix=' FOR UPDATE' if db.get_bind().dialect.name!='sqlite' else ''
    parent=db.execute(text('SELECT id FROM sl_collection_sessions '
        'WHERE session_token=:token AND user_id=:owner'+suffix),{'token':token,'owner':owner}).scalar_one_or_none()
    if parent is None:
        return None  # Existing handler supplies its ordinary missing response.
    mode=db.execute(select(s.state.c.mode).where(s.state.c.source_id==parent,
        s.state.c.owner_id==owner).with_for_update()).scalar_one_or_none()
    if mode in ('running','paused'):
        from django.http import JsonResponse
        response=JsonResponse({'error':'independent_tracker_controls_this_journey',
            'message':'Disarm the independent Tracker before using legacy tracking controls.'},status=409)
        response['Cache-Control']='no-store'
        return response
    return None


def native_clocks(db,owner,source,now):
    """Read-only server projection, independent of current access credentials."""
    if not installed(db):
        return None
    state=db.execute(select(s.state).where(s.state.c.owner_id==owner,s.state.c.source_id==source)).mappings().first()
    if not state or state['mode'] not in ('running','paused'):
        return None
    from .gameplay import advance,LEASE_MS,GRACE_MS
    actual=advance(state,int(now*1000))
    fresh=bool(state['last_seen_ms'] and 0<=now*1000-state['last_seen_ms']<=LEASE_MS)
    running=bool(state['mode']=='running' and state['game_running'] and fresh)
    session=actual['session_ms']//1000; lifetime=actual['lifetime_ms']//1000
    return {'run_duration_sec':lifetime,'lifetime_playtime_sec':lifetime,'session_sec':session,
        'streak_sec':actual['life_ms']//1000,'longest_life_sec':actual['longest_ms']//1000,
        'session_deaths':state['session_deaths'],
        'session_deaths_per_hour':round(state['session_deaths']*3600/session,1) if session else None,
        'state':'paused' if state['mode']=='paused' else 'running' if running else 'idle',
        'timer_command':'run' if running else 'hold','rebase':'replace_with_each_authoritative_snapshot',
        'sitting_epoch_ms':state['sitting_epoch_ms'],'life_epoch_ms':state['life_epoch_ms'],
        'listener_connected':fresh,'sitting_boundary_expired':now*1000-state['last_seen_ms']>GRACE_MS,
        'grace_remaining_sec':max(0,(GRACE_MS-int(now*1000-state['last_seen_ms']))//1000) if not running else 0}
