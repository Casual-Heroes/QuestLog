"""An opt-in ERR catalog transition for an existing, unchanged lock claim."""

import json
import re

from django.conf import settings
from sqlalchemy import inspect, text


_APPROVED_LEGACY_TRANSITIONS = frozenset({
    '7c8a4f84df265d339401f473f2fd5cfd3e23cee47b9b8b585d7db676566b2b8a',
    'da299af886f21915de203090a62078bb290448f36984831ac3cbe8bed65552dd',
})
_APPROVED_23113_TRANSITION = '8f9ab2d68ad61b04f5d67b3d35d1c7c68a03bff40f7a0e6617fa3e757358293e'


def binding_release_mode(db, binding):
    from .enrollment import release
    from .reads import revision

    stored = json.loads(binding['release_json'])
    current = release(binding['game'])
    if stored == current:
        return 'current'

    transition = getattr(settings, 'ALFADOR_TRACKER_ERR_TIMING_TRANSITION', None)
    fields = {'binding_id', 'claim_sha256', 'from_sha256', 'to_sha256'}
    target_version = current.get('version')
    if transition is None:
        exact = {
            'binding_id': binding['id'],
            'claim_sha256': revision(json.loads(binding['claim_json'])),
            'from_sha256': stored['sha256'],
            'to_sha256': current['sha256'],
        }
        approved = (
            {_APPROVED_23113_TRANSITION} if target_version == '2.3.11.3'
            else _APPROVED_LEGACY_TRANSITIONS
        )
        if revision(exact) in approved:
            transition = exact
    if not isinstance(transition, dict) or transition.keys() != fields:
        return None
    if (binding['game'] != 'err' or binding['id'] != transition['binding_id']
            or any(not isinstance(transition[key], str) or not re.fullmatch('[0-9a-f]{64}', transition[key])
                   for key in fields - {'binding_id'})):
        return None
    if (stored != {'game': 'err', 'version': '2.3.8.1', 'sha256': transition['from_sha256']}
            or target_version not in {'2.3.9.1', '2.3.10.1', '2.3.11.3'}
            or current != {'game': 'err', 'version': target_version, 'sha256': transition['to_sha256']}
            or revision(json.loads(binding['claim_json'])) != transition['claim_sha256']):
        return None

    if target_version == '2.3.11.3' and revision(transition) != _APPROVED_23113_TRANSITION:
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
