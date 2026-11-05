"""Explicit manual ER/ERR lifecycle transitions, separate from build/AI writes."""
import hmac
import re
import time

from sqlalchemy import inspect, text

from . import reads
from .protocol import JOURNEY_LIFECYCLE_SCOPE, TrackerError, exact_fields


def _owned(db, owner, public, *, lock=False):
    mapping=reads._resource(db,owner,'journey',public)
    suffix=' FOR UPDATE' if lock and db.bind.dialect.name!='sqlite' else ''
    row=db.execute(text('''
        SELECT id, session_token, game, game_mode, started_at, ended_at,
               is_hardcore, leaderboard_submitted_at, is_archived
        FROM sl_collection_sessions
        WHERE id=:id AND user_id=:owner AND COALESCE(is_archived,0)!=2
    '''+suffix),{'id':mapping['source_id'],'owner':owner}).mappings().first()
    if not row or reads._journey_game(row)!=mapping['game']:
        raise TrackerError('not_found',status=404)
    return row


def _state(db, public, row):
    blocked=None
    if row['ended_at'] is not None:
        if row['is_hardcore']:blocked='finalized_hardcore'
        elif row['leaderboard_submitted_at'] is not None:blocked='leaderboard_submission'
        else:
            schema=inspect(db.connection())
            for table,reason in (('sl_leaderboard_entries','leaderboard_submission'),
                                 ('sl_tournament_entries','tournament_submission')):
                if schema.has_table(table) and db.execute(text(
                    f'SELECT 1 FROM {table} WHERE session_id=:sid LIMIT 1'),{'sid':row['id']}).first():
                    blocked=reason
                    break
    status='active' if row['ended_at'] is None else 'completed'
    # Separate lifecycle revision: heartbeats/death counters do not make an
    # explicit End impossible during play. Closure/competition state does.
    revision=reads.revision({k:v for k,v in row.items() if k!='session_token'} | {'blocked':blocked})
    return {'schema':'questlog.alfador-tracker.journey-lifecycle.v1',
        'id':public,'game':reads._journey_game(row),'status':status,
        'revision':revision,'ended_at':reads.timestamp(row['ended_at']),
        'allowed_actions':['end'] if status=='active' else ([] if blocked else ['reopen']),
        'reopen_blocked_reason':blocked}


def lifecycle(db, owner, public):
    return _state(db,public,_owned(db,owner,public))


def transition(db, principal, public, data):
    if JOURNEY_LIFECYCLE_SCOPE not in principal.scopes:
        raise TrackerError('insufficient_scope',status=403)
    exact_fields(data,{'action','game','expected_revision'},{'action','game','expected_revision'})
    if (not isinstance(data['action'],str) or not isinstance(data['game'],str)
            or data['action'] not in ('end','reopen') or data['game'] not in reads.TABLES
            or not isinstance(data['expected_revision'],str)
            or not re.fullmatch(r'[0-9a-f]{64}',data['expected_revision'])):
        raise TrackerError('invalid_request')
    row=_owned(db,principal.owner,public,lock=True)
    if data['game']!=reads._journey_game(row):raise TrackerError('game_mismatch',status=409)
    before=_state(db,public,row)
    if not hmac.compare_digest(before['revision'],data['expected_revision']):
        raise TrackerError('revision_conflict','Reload the Journey before trying again.',409)
    if data['action'] not in before['allowed_actions']:
        raise TrackerError('transition_not_allowed','This Journey cannot perform that transition.',409)
    now=int(time.time())
    if data['action']=='reopen':
        from app.questlog_web.soulslike_reopen import ReopenRejected, reopen_owned_journey
        try:
            reopen_owned_journey(db,user_id=principal.owner,token=row['session_token'],now=now)
        except ReopenRejected as exc:
            raise TrackerError('transition_not_allowed',str(exc),exc.status) from None
    else:
        from app.questlog_web.views_soulslike import end_owned_session
        if end_owned_session(db,uid=principal.owner,token=row['session_token'],now=now,
                             username=principal.username) is None:
            raise TrackerError('revision_conflict','Reload the Journey before trying again.',409)
    # No commit here: the native wrapper revalidates grant/revocation and writes
    # the security audit before this transaction may commit.
    return _state(db,public,_owned(db,principal.owner,public))
