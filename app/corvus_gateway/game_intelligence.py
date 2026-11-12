"""Owner-bound facade over the site's recorded-run intelligence engines."""
from sqlalchemy import text
import re

from app.db import get_db_session
from app.questlog_web import soulslike_intelligence as engine
from .game_services import INTELLIGENCE_GAMES, exact, fail, integer


def _owned(db, owner, game, identity):
    identity = integer(identity, 1, 2**63 - 1)
    row = db.execute(text('''SELECT session_token, game, game_mode
        FROM sl_collection_sessions WHERE id=:id AND user_id=:owner
        AND COALESCE(is_archived,0)!=2 LIMIT 1'''),
        {'id': identity, 'owner': owner}).mappings().first()
    source, mode = INTELLIGENCE_GAMES[game]
    actual_mode = (row or {}).get('game_mode') or ('vanilla' if source == 'elden_ring' else mode)
    if not row or row['game'] != source or actual_mode != mode:
        fail('journey_not_found', 404)
    return row['session_token']


def _redact(value, tokens=()):
    """Legacy engine tokens stay internal, including inside nested URLs."""
    if isinstance(value, dict):
        return {key: _redact(child, tokens) for key, child in value.items()
                if 'token' not in key.lower() and key.lower() not in {
                    'share_url', 'overlay_url', 'save_path', 'filesystem_path'}}
    if isinstance(value, list):
        return [_redact(child, tokens) for child in value]
    if isinstance(value, str) and any(token and token in value for token in tokens):
        return None
    return value


def _tokens(value):
    if isinstance(value, dict):
        return [child for key, child in value.items() if 'token' in key.lower()
                and isinstance(child, str)] + [token for child in value.values() for token in _tokens(child)]
    if isinstance(value, list):
        return [token for child in value for token in _tokens(child)]
    return []


def analyze(game, operation, payload, owner):
    if game not in INTELLIGENCE_GAMES:
        fail('unsupported_intelligence', 422)
    if operation not in {'boss-walls', 'run-compare', 'trends', 'play-sessions', 'session-compare'}:
        fail('unsupported_intelligence_operation', 404)
    tokens = []
    with get_db_session() as db:
        if operation == 'boss-walls':
            exact(payload, {'journey_id'}, {'journey_id'})
            token = _owned(db, owner, game, payload['journey_id'])
            tokens.append(token)
            result = engine.load_owned_boss_wall_analysis(db, owner, token)
            if result is None:
                fail('journey_not_found', 404)
        elif operation in {'play-sessions', 'session-compare'}:
            from app.questlog_web.soulslike_play_sessions import (
                load_owned_play_sessions, latest_owned_play_session_debrief, compare_owned_play_sessions)
            fields = {'journey_id', 'limit', 'offset'} if operation == 'play-sessions' else {
                'journey_id', 'left_session_id', 'right_session_id'}
            exact(payload, fields, {'journey_id'} if operation == 'play-sessions' else fields)
            token = _owned(db, owner, game, payload['journey_id'])
            tokens.append(token)
            sessions = load_owned_play_sessions(db, owner, token)
            if operation == 'play-sessions':
                limit = integer(payload.get('limit', 25), 1, 50)
                offset = integer(payload.get('offset', 0), 0, 1000000)
                result = {'sessions': sessions[offset:offset + limit], 'total': len(sessions),
                          'next_offset': offset + limit if offset + limit < len(sessions) else None,
                          'latest_debrief': latest_owned_play_session_debrief(db, owner, token)}
            else:
                ids = {row['id'] for row in sessions}
                left, right = payload['left_session_id'], payload['right_session_id']
                if any(not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', value)
                       or value not in ids for value in (left, right)):
                    fail('session_not_found', 404)
                result, error = compare_owned_play_sessions(db, owner, left, right)
                if error:fail('comparison_unavailable', 409)
        elif operation == 'run-compare':
            exact(payload, {'left_journey_id', 'right_journey_id'},
                  {'left_journey_id', 'right_journey_id'})
            left = _owned(db, owner, game, payload['left_journey_id'])
            right = _owned(db, owner, game, payload['right_journey_id'])
            tokens.extend((left, right))
            result, error = engine.compare_owned_runs(db, owner, left, right)
            if error:
                fail('comparison_unavailable', 404 if error == 'run_not_found' else 409)
        else:
            exact(payload, {'window'})
            source, mode = INTELLIGENCE_GAMES[game]
            result = engine.owned_run_trends(db, owner, game=source, game_mode=mode,
                         window=integer(payload.get('window', 10), 2, 20))
    return {'schema': 'questlog.game-intelligence.v1', 'game': game,
            'operation': operation, 'owner_only': True,
            'result': _redact(result, (*tokens, *_tokens(result)))}
