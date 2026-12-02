"""Owner-requested Journey reopening; no progress or identity migration."""
from sqlalchemy import inspect, text

from .soulslike_run_snapshots import RUN_SEGMENT_TABLE, _insert_segment


class ReopenRejected(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.public_message = message
        self.status = status


def reopen_owned_journey(db, *, user_id, token, now):
    """Caller owns the transaction. Serialize reopening on the Journey row."""
    lock = '' if db.get_bind().dialect.name == 'sqlite' else ' FOR UPDATE'
    run = db.execute(text("""
        SELECT id, ended_at, is_hardcore, leaderboard_submitted_at,
               death_count, lifetime_playtime_sec
        FROM sl_collection_sessions
        WHERE session_token=:token AND user_id=:uid
          AND COALESCE(is_archived, 0) != 2
    """ + lock), {'token': token, 'uid': user_id}).mappings().first()
    if not run:
        raise ReopenRejected('Journey not found.', 404)
    if run['ended_at'] is None:
        _remove_completion_receipt(db, user_id, token)
        return {'ok': True, 'already_open': True}, run['id']
    if run['is_hardcore'] or run['leaderboard_submitted_at'] is not None:
        raise ReopenRejected('Finalized hardcore or leaderboard Journeys cannot be reopened.')

    schema = inspect(db.connection())
    if schema.has_table('sl_leaderboard_entries') and db.execute(text("""
        SELECT 1 FROM sl_leaderboard_entries WHERE session_id=:sid LIMIT 1
    """), {'sid': run['id']}).first():
        raise ReopenRejected('A Journey submitted to a leaderboard cannot be reopened.')
    if schema.has_table('sl_tournament_entries') and db.execute(text("""
        SELECT 1 FROM sl_tournament_entries WHERE session_id=:sid LIMIT 1
    """), {'sid': run['id']}).first():
        raise ReopenRejected('A Journey submitted to a tournament cannot be reopened.')

    # Preserve closed segments and the initial snapshot, not a newer live build.
    if schema.has_table(RUN_SEGMENT_TABLE):
        segment = db.execute(text(f"""
            SELECT game_key, build_id, build_version, payload_json, ends_at
            FROM {RUN_SEGMENT_TABLE} WHERE session_id=:sid
            ORDER BY starts_at DESC, id DESC LIMIT 1
        """), {'sid': run['id']}).mappings().first()
        if segment and segment['ends_at'] is not None:
            bosses = db.execute(text("""
                SELECT COUNT(*) FROM sl_session_bosses
                WHERE session_id=:sid AND is_defeated=1
            """), {'sid': run['id']}).scalar()
            _insert_segment(
                db, session_id=run['id'], game_key=segment['game_key'],
                build_id=segment['build_id'], build_version=segment['build_version'],
                payload_json=segment['payload_json'], source='run_reopened',
                starts_at=now, death_count_start=run['death_count'],
                listener_seconds_start=run['lifetime_playtime_sec'],
                bosses_defeated_start=bosses,
            )

    db.execute(text("""
        UPDATE sl_collection_sessions
        SET ended_at=NULL, is_archived=0,
            session_start_ts=NULL, current_life_start=NULL, hollow_entered_at=NULL,
            listener_game_running=0, listener_last_ping=NULL, game_stopped_at=NULL,
            is_paused=0, session_paused_at=NULL
        WHERE id=:sid AND user_id=:uid AND ended_at IS NOT NULL
    """), {'sid': run['id'], 'uid': user_id})
    # This is a completion receipt, not the immutable reward ledger. Hiding it
    # publicly still shows a misleading "Only you" completion card to its owner.
    # Ending again creates the receipt from the then-current Journey evidence.
    _remove_completion_receipt(db, user_id, token)
    return {'ok': True, 'already_open': False}, run['id']


def _remove_completion_receipt(db, user_id, token):
    if inspect(db.connection()).has_table('web_legacy_records'):
        from .legacy_history import remove_legacy_history_source
        remove_legacy_history_source(
            db, user_id=user_id, source_type='soulslike_run', source_id=token,
        )
