"""An opt-in ERR catalog transition for an existing, unchanged lock claim."""

import json
import re

from django.conf import settings
from sqlalchemy import inspect, text


_APPROVED_TRANSITION = '7c8a4f84df265d339401f473f2fd5cfd3e23cee47b9b8b585d7db676566b2b8a'


def binding_release_mode(db, binding):
    from .enrollment import release
    from .reads import revision

    stored = json.loads(binding['release_json'])
    current = release(binding['game'])
    if stored == current:
        return 'current'

    transition = getattr(settings, 'ALFADOR_TRACKER_ERR_TIMING_TRANSITION', None)
    fields = {'binding_id', 'claim_sha256', 'from_sha256', 'to_sha256'}
    if transition is None and _APPROVED_TRANSITION is not None:
        exact = {
            'binding_id': binding['id'],
            'claim_sha256': revision(json.loads(binding['claim_json'])),
            'from_sha256': stored['sha256'],
            'to_sha256': current['sha256'],
        }
        if revision(exact) in {_APPROVED_TRANSITION, 'da299af886f21915de203090a62078bb290448f36984831ac3cbe8bed65552dd'}:
            transition = exact
    if not isinstance(transition, dict) or transition.keys() != fields:
        return None
    if (binding['game'] != 'err' or binding['id'] != transition['binding_id']
            or any(not isinstance(transition[key], str) or not re.fullmatch('[0-9a-f]{64}', transition[key])
                   for key in fields - {'binding_id'})):
        return None
    if (stored != {'game': 'err', 'version': '2.3.8.1', 'sha256': transition['from_sha256']}
            or current.get('version') not in {'2.3.9.1', '2.3.10.1'}
            or current != {'game': 'err', 'version': current['version'], 'sha256': transition['to_sha256']}
            or revision(json.loads(binding['claim_json'])) != transition['claim_sha256']):
        return None

    # Callers have verified ownership and the parent Journey. Recheck its
    # eligibility since this exception also applies during recovery.
    params = {'id': binding['source_id'], 'owner': binding['owner_id']}
    eligible = db.execute(text(
        'SELECT 1 FROM sl_collection_sessions WHERE id=:id AND user_id=:owner '
        'AND ended_at IS NULL AND COALESCE(is_hardcore,0)=0 '
        'AND COALESCE(is_archived,0)!=2 AND leaderboard_submitted_at IS NULL'
    ), params).scalar_one_or_none()
    if eligible is None:
        return None
    inspector = inspect(db.connection())
    if any(inspector.has_table(table) and db.execute(
            text(f'SELECT 1 FROM {table} WHERE session_id=:id LIMIT 1'), params).first()
            for table in ('sl_tournament_entries', 'sl_leaderboard_entries')):
        return None
    return 'timing_only'
