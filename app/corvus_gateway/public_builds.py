"""Live, allowlisted public ER/ERR build projection; no owner capabilities."""

import hashlib
import json

from sqlalchemy import inspect, text

from app.db import get_db_session
from .registry import ER_BUILD_COLUMNS, ERR_BUILD_COLUMNS


SOURCES = {
    'elden_ring': ('sl_er_builds', ER_BUILD_COLUMNS),
    'err': ('sl_err_builds', ERR_BUILD_COLUMNS),
}


def enrich_public_build(game, row):
    """Resolve saved IDs using the existing game-fenced catalog authority.

    Retain stored fields unchanged. Resolution failures remain explicit instead
    of inventing empty slots or claiming a partially resolved build is complete.
    Call only after a fresh public visibility query selected this row.
    """
    from .views import _hydrate_analysis_equipment
    from app.questlog_web.soulslike_build_history import snapshot_from_row
    snapshot = snapshot_from_row(row, game)
    with get_db_session() as db:
        equipment = _hydrate_analysis_equipment(db, snapshot, game)
    evidence = {**row, 'equipment': equipment}
    # One identity covers the entire stored projection and resolved equipment,
    # independently of field, offset or page size. Source timestamps alone do
    # not establish identity: saves may change within one clock tick.
    payload = json.dumps({'schema': 'questlog.public-build-content.v1',
                          'game': game, 'evidence': evidence},
                         sort_keys=True, ensure_ascii=False,
                         separators=(',', ':'), allow_nan=False).encode()
    return {**evidence, 'record_digest': hashlib.sha256(payload).hexdigest()}


def public_build_rows(game, *, record_key=None):
    if game not in SOURCES:
        return []
    if record_key is not None:
        # IDs emitted by _record_key for these fixed build tables are canonical
        # positive integers. Invalid keys stay not-found, never a catalog scan.
        if (not isinstance(record_key, str) or not record_key.isascii()
                or not record_key.isdecimal() or len(record_key) > 20
                or not 0 < int(record_key) <= 2**63 - 1
                or str(int(record_key)) != record_key):
            return []
    table, allowed = SOURCES[game]
    with get_db_session() as db:
        available = {column['name'] for column in inspect(db.get_bind()).get_columns(table)}
        if not {'id', 'name', 'is_public', 'user_id'} <= available:
            raise ValueError('Public build source unavailable')
        # The registry is a fixed allowlist. Never select owner IDs or share,
        # session or authentication capabilities, even on a public record.
        columns = tuple(dict.fromkeys(
            column for column in allowed
            if column in available and 'token' not in column.lower()
            and column not in {'user_id', 'owner_user_id', 'owner_id'}
        ))
        projection = ', '.join(f'b.`{column}`' for column in columns)
        target = ' AND b.id=:build_id' if record_key is not None else ''
        rows = db.execute(text(
            f'SELECT {projection} FROM `{table}` b '
            'JOIN web_users u ON u.id=b.user_id '
            f'WHERE b.is_public=1 AND u.is_banned=0{target} ORDER BY b.id'
        ), {'build_id': int(record_key)} if record_key is not None else {}).mappings().all()
    # No cache: unpublishing and owner bans apply on the next request, including
    # direct record and lossless record-data reads, not just search.
    return [dict(row, type='builds', visibility='public',
                 available_build_fields=list(columns)) for row in rows]
