"""Read access for Soulslike Journey pages and browser overlays."""

import re
import secrets

from django.utils.crypto import constant_time_compare, salted_hmac
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError


OVERLAY_TABLE = 'sl_journey_overlay_access'
PUBLIC_REFERENCE = re.compile(r'public-([1-9][0-9]{0,18})')
OVERLAY_REFERENCE = re.compile(r'overlay-([1-9][0-9]{0,18})-([a-f0-9]{64})')


def ensure_overlay_schema(connection):
    connection.execute(text(f"""
        CREATE TABLE IF NOT EXISTS {OVERLAY_TABLE} (
            session_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,
            nonce CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL
        ) ENGINE=InnoDB
    """))


def overlay_reference(db, session_id):
    try:
        nonce = db.execute(text(
            f'SELECT nonce FROM {OVERLAY_TABLE} WHERE session_id=:session_id'
        ), {'session_id': session_id}).scalar()
    except ProgrammingError as exc:
        if getattr(exc.orig, 'args', ())[:1] != (1146,):
            raise
        return None
    if not nonce:
        return None
    signature = salted_hmac(
        'questlog.soulslike.overlay.v1', f'{session_id}:{nonce}', algorithm='sha256',
    ).hexdigest()
    return f'overlay-{session_id}-{signature}'


def replace_overlay_credential(db, session_id, *, revoke):
    if revoke:
        db.execute(text(
            f'DELETE FROM {OVERLAY_TABLE} WHERE session_id=:session_id'
        ), {'session_id': session_id})
    else:
        db.execute(text(f"""
            INSERT INTO {OVERLAY_TABLE} (session_id, nonce) VALUES (:session_id, :nonce)
            ON DUPLICATE KEY UPDATE nonce=:nonce
        """), {'session_id': session_id, 'nonce': secrets.token_hex(32)})


def resolve_journey_read(db, reference, uid, *, overlay_key=''):
    public = PUBLIC_REFERENCE.fullmatch(reference)
    if overlay_key and (not public or not OVERLAY_REFERENCE.fullmatch(overlay_key)):
        return None
    if public:
        lookup = 's.id=:reference'
        value = int(public[1])
    else:
        lookup = 's.session_token=:reference'
        value = reference
    row = db.execute(text(f"""
        SELECT s.id, s.session_token, s.user_id, s.is_public
        FROM sl_collection_sessions s
        JOIN web_users u ON u.id=s.user_id
        WHERE {lookup} AND COALESCE(s.is_archived, 0) != 2
          AND u.is_banned=0 AND u.is_disabled=0
    """), {'reference': value}).mappings().first()
    if row is None:
        return None
    if overlay_key:
        expected = overlay_reference(db, row['id'])
        if expected and constant_time_compare(expected, overlay_key):
            return row, 'overlay'
        return None
    if uid is not None and uid == row['user_id']:
        return row, 'owner'
    if row['is_public']:
        return row, 'public'
    return None



def overlay_boss_list(bosses):
    """Return the mortality overlay's display fields for each encounter."""
    return [
        {'name': boss['name'], 'region': boss['region'] or '',
         'tier': boss['tier'] or '', 'defeated': boss['defeated']}
        for boss in bosses
    ]
