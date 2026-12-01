"""Authorization policy for cross-platform Discord/Fluxer bridges.

A bridge crosses two independent security boundaries. Membership, platform
administrator status, bot ownership, or QuestLog staff access is not consent.
Activation requires independently authenticated owners for both endpoint
servers, and each selected channel must belong to the claimed server. Either
endpoint owner retains visibility and revocation rights.
"""

import json
import time
from sqlalchemy import text


TEXT_CHANNEL_TYPES = {0, 5}


def _id(value, max_length=32):
    value = str(value or '').strip()
    if not value or len(value) > max_length or not value.isdigit():
        return ''
    return value


def _json_list(value):
    try:
        parsed = json.loads(value or '[]')
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def discord_guild_access_row(db, guild_id):
    guild_id = _id(guild_id, 20)
    if not guild_id:
        return None
    return db.execute(text("""
        SELECT guild_id, owner_id, bot_present, left_at, guild_name,
               cached_channels
        FROM guilds
        WHERE guild_id = :guild_id
        LIMIT 1
    """), {'guild_id': int(guild_id)}).fetchone()


def fluxer_guild_access_row(db, guild_id):
    guild_id = _id(guild_id)
    if not guild_id:
        return None
    return db.execute(text("""
        SELECT guild_id, owner_id, bot_present, left_at, guild_name
        FROM web_fluxer_guild_settings
        WHERE guild_id = :guild_id
        LIMIT 1
    """), {'guild_id': guild_id}).fetchone()


def discord_identity_can_manage(row, discord_id, **_unused):
    discord_id = _id(discord_id, 50)
    if not row or not discord_id or not bool(row[2]) or row[3] is not None:
        return False
    return str(row[1] or '') == discord_id


def fluxer_identity_can_manage(row, fluxer_id, **_unused):
    fluxer_id = _id(fluxer_id, 50)
    if not row or not fluxer_id or not bool(row[2]) or row[3] is not None:
        return False
    return str(row[1] or '') == fluxer_id


def _identity_owns(row, identity_id):
    """Ownership check for visibility/revocation, independent of bot state."""
    identity_id = _id(identity_id, 50)
    return bool(row and identity_id and str(row[1] or '') == identity_id)


def discord_identity_owns(row, discord_id):
    return _identity_owns(row, discord_id)


def fluxer_identity_owns(row, fluxer_id):
    return _identity_owns(row, fluxer_id)


def _fresh_session_id(request, id_key, timestamp_key):
    session = getattr(request, 'session', {})
    identity_id = _id(session.get(id_key, ''), 50)
    try:
        age = int(time.time()) - int(session.get(timestamp_key, 0))
    except (TypeError, ValueError):
        return ''
    return identity_id if 0 <= age < 604800 else ''


def authenticated_discord_id(request):
    """Resolve a server-trusted Discord principal for this request."""
    web_user = getattr(request, 'web_user', None)
    linked_id = _id(getattr(web_user, 'discord_id', None), 50)
    if linked_id:
        return linked_id
    session_id = _fresh_session_id(
        request, 'discord_session_id', 'discord_session_ts',
    )
    if session_id:
        return session_id
    return _id(
        getattr(request, 'session', {}).get('discord_user', {}).get('id'), 50,
    )


def authenticated_fluxer_id(request):
    """Resolve a linked or fresh Fluxer OAuth principal for this request."""
    web_user = getattr(request, 'web_user', None)
    linked_id = _id(getattr(web_user, 'fluxer_id', None), 50)
    return linked_id or _fresh_session_id(
        request, 'fluxer_session_id', 'fluxer_session_ts',
    )


def discord_channel_belongs_to_guild(row, channel_id):
    channel_id = _id(channel_id)
    if not row or not channel_id:
        return False
    for channel in _json_list(row[5]):
        if not isinstance(channel, dict):
            continue
        try:
            channel_type = int(channel.get('type', 0))
        except (TypeError, ValueError):
            continue
        if str(channel.get('id') or '') == channel_id:
            return channel_type in TEXT_CHANNEL_TYPES
    return False


def fluxer_channel_belongs_to_guild(db, guild_id, channel_id):
    guild_id = _id(guild_id)
    channel_id = _id(channel_id)
    if not guild_id or not channel_id:
        return False
    row = db.execute(text("""
        SELECT channel_type
        FROM web_fluxer_guild_channels
        WHERE guild_id = :guild_id AND channel_id = :channel_id
        LIMIT 1
    """), {
        'guild_id': guild_id,
        'channel_id': channel_id,
    }).fetchone()
    return bool(row and int(row[0] or 0) in TEXT_CHANNEL_TYPES)


def authorized_discord_guilds(db, discord_id, **_unused):
    """Return only Discord guilds owned by the authenticated identity."""
    discord_id = _id(discord_id, 50)
    if not discord_id:
        return []
    rows = db.execute(text("""
        SELECT guild_id, owner_id, bot_present, left_at, guild_name,
               cached_channels
        FROM guilds
        WHERE owner_id = :owner_id AND bot_present = 1 AND left_at IS NULL
        ORDER BY guild_name
        LIMIT 500
    """), {'owner_id': int(discord_id)}).fetchall()
    result = []
    for row in rows:
        if not discord_identity_can_manage(row, discord_id):
            continue
        channels = []
        for channel in _json_list(row[5]):
            if not isinstance(channel, dict):
                continue
            try:
                channel_type = int(channel.get('type', 0))
            except (TypeError, ValueError):
                continue
            channel_id = _id(channel.get('id'))
            if channel_id and channel_type in TEXT_CHANNEL_TYPES:
                channels.append({
                    'value': channel_id,
                    'label': str(channel.get('name') or channel_id)[:200],
                })
        result.append({
            'id': str(row[0]),
            'name': str(row[4] or row[0]),
            'channels': channels,
        })
    return result


def authorized_fluxer_guilds(db, fluxer_id, **_unused):
    """Return only Fluxer guilds owned by the authenticated identity."""
    fluxer_id = _id(fluxer_id, 50)
    if not fluxer_id:
        return []
    rows = db.execute(text("""
        SELECT guild_id, owner_id, bot_present, left_at, guild_name
        FROM web_fluxer_guild_settings
        WHERE owner_id = :owner_id AND bot_present = 1 AND left_at IS NULL
        ORDER BY guild_name
        LIMIT 500
    """), {'owner_id': fluxer_id}).fetchall()
    result = []
    for row in rows:
        if not fluxer_identity_can_manage(row, fluxer_id):
            continue
        channel_rows = db.execute(text("""
            SELECT channel_id, channel_name
            FROM web_fluxer_guild_channels
            WHERE guild_id = :guild_id AND channel_type IN (0, 5)
            ORDER BY channel_name
        """), {'guild_id': str(row[0])}).fetchall()
        result.append({
            'id': str(row[0]),
            'name': str(row[4] or row[0]),
            'channels': [{
                'value': str(channel[0]),
                'label': str(channel[1] or channel[0]),
            } for channel in channel_rows],
        })
    return result


def validate_bridge_candidate(
    db, *, discord_id, fluxer_id, discord_guild_id, discord_channel_id,
    fluxer_guild_id, fluxer_channel_id, bridge_id=None, **_unused,
):
    """Validate both server boundaries and the complete bridge candidate."""
    values = {
        'discord_guild_id': _id(discord_guild_id, 20),
        'discord_channel_id': _id(discord_channel_id),
        'fluxer_guild_id': _id(fluxer_guild_id),
        'fluxer_channel_id': _id(fluxer_channel_id),
    }
    if not all(values.values()):
        return False, 'Both servers and both channels are required.'

    discord_row = discord_guild_access_row(db, values['discord_guild_id'])
    fluxer_row = fluxer_guild_access_row(db, values['fluxer_guild_id'])
    if not discord_identity_can_manage(discord_row, discord_id):
        return False, 'You must own the selected Discord server.'
    if not fluxer_identity_can_manage(fluxer_row, fluxer_id):
        return False, 'You must own the selected Fluxer server.'
    if not discord_channel_belongs_to_guild(
        discord_row, values['discord_channel_id'],
    ):
        return False, 'The selected Discord channel does not belong to that server.'
    if not fluxer_channel_belongs_to_guild(
        db, values['fluxer_guild_id'], values['fluxer_channel_id'],
    ):
        return False, 'The selected Fluxer channel does not belong to that server.'

    duplicate = db.execute(text("""
        SELECT id
        FROM web_bridge_configs
        WHERE enabled = 1 AND id != :bridge_id
          AND (discord_channel_id = :discord_channel_id
               OR fluxer_channel_id = :fluxer_channel_id)
        LIMIT 1
    """), {
        'bridge_id': int(bridge_id or 0),
        'discord_channel_id': values['discord_channel_id'],
        'fluxer_channel_id': values['fluxer_channel_id'],
    }).fetchone()
    if duplicate:
        return False, 'One of these channels already belongs to an active bridge.'
    return True, ''


def bridge_visible_to(db, bridge, *, discord_id='', fluxer_id=''):
    """Allow either endpoint owner to see and revoke an existing bridge."""
    return (
        discord_identity_owns(
            discord_guild_access_row(db, bridge.discord_guild_id), discord_id,
        )
        or fluxer_identity_owns(
            fluxer_guild_access_row(db, bridge.fluxer_guild_id), fluxer_id,
        )
    )


def bridge_endpoint_names(db, bridge, *, discord_id='', fluxer_id=''):
    """Label existing endpoints using only the viewer's owned server metadata."""
    names = {}
    if discord_id:
        discord = discord_guild_access_row(db, bridge.discord_guild_id)
        if discord_identity_owns(discord, discord_id):
            names['discord_guild_name'] = discord[4] or ''
            for channel in _json_list(discord[5]):
                if isinstance(channel, dict) and _id(channel.get('id')) == bridge.discord_channel_id:
                    names['discord_channel_name'] = str(channel.get('name') or '')
                    break
    if fluxer_id:
        fluxer = fluxer_guild_access_row(db, bridge.fluxer_guild_id)
        if fluxer_identity_owns(fluxer, fluxer_id):
            names['fluxer_guild_name'] = fluxer[4] or ''
            row = db.execute(text("""
                SELECT channel_name FROM web_fluxer_guild_channels
                WHERE guild_id = :guild_id AND channel_id = :channel_id
                LIMIT 1
            """), {
                'guild_id': bridge.fluxer_guild_id, 'channel_id': bridge.fluxer_channel_id,
            }).fetchone()
            if row:
                names['fluxer_channel_name'] = row[0] or ''
    return names
