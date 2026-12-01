"""Explicitly consented Desktop presence; no process scanning or implicit installation."""
import hashlib
import json
import os
import re
import time
from types import SimpleNamespace

from django.conf import settings
from sqlalchemy import BigInteger, Boolean, Column, MetaData, String, Table, Index, insert, select, text, update

from app.alfador_tracker.protocol import TrackerError
from app.alfador_tracker import schema as tracker_schema, service as tracker_service
from app.questlog_web.steam_presence import build_game_presence_embed, _format_duration, _member_of_destination

SCOPE = 'tracker:profile:read'
PERMISSION = 'desktop:presence:publish'
SCHEMA = 'questlog.desktop-presence.v1'
LEASE = 90
GRACE = 300
REFRESH = 60
GAMES = {
    'wow_retail': 'World of Warcraft — Retail',
    'wow_classic': 'World of Warcraft — Classic',
    'wow_forever': 'World of Warcraft — Forever',
}
metadata = MetaData()
consent = Table('web_desktop_presence_consent', metadata,
    Column('grant_id', String(64), primary_key=True),
    Column('owner_id', BigInteger, nullable=False),
    Column('enabled', Boolean, nullable=False),
    Column('updated_at', BigInteger, nullable=False),
    mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_bin')
state = Table('web_desktop_game_presence', metadata,
    Column('owner_id', BigInteger, primary_key=True),
    Column('grant_id', String(64), nullable=False),
    Column('game_key', String(32), nullable=False),
    Column('process_instance', String(32), nullable=False),
    Column('sequence', BigInteger, nullable=False),
    Column('request_digest', String(64), nullable=False),
    Column('started_at', BigInteger, nullable=False),
    Column('last_seen_at', BigInteger, nullable=False),
    Column('elapsed_seconds', BigInteger, nullable=False),
    Column('running', Boolean, nullable=False),
    Column('last_queued_at', BigInteger, nullable=False),
    Column('stop_reason', String(16), nullable=False),
    Index('ix_desktop_presence_running_seen','running','last_seen_at'),
    mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_bin')


def enabled():
    return getattr(settings, 'DESKTOP_GAME_PRESENCE_ENABLED', os.getenv('QUESTLOG_DESKTOP_PRESENCE_ENABLED') == '1') is True


def descriptor():
    return {'schema': SCHEMA, 'enabled': enabled(), 'required_scope': SCOPE,
            'publishing_permission': PERMISSION, 'separate_browser_consent': True, 'heartbeat_seconds': 30, 'lease_seconds': LEASE, 'resume_grace_seconds': GRACE,
            'card_refresh_seconds': REFRESH,
            'games': [{'key': key, 'name': name} for key, name in GAMES.items()],
            'accepts_owner_or_destination_selectors': False}


def validate(data):
    fields = {'schema', 'game_key', 'process_instance', 'sequence', 'running'}
    if not isinstance(data, dict) or set(data) != fields or data['schema'] != SCHEMA:
        raise TrackerError('invalid_request')
    if not isinstance(data['game_key'], str) or data['game_key'] not in GAMES:
        raise TrackerError('unsupported_game')
    if not isinstance(data['process_instance'], str) or not re.fullmatch('[a-f0-9]{32}', data['process_instance']):
        raise TrackerError('invalid_process_instance')
    if type(data['sequence']) is not int or not 1 <= data['sequence'] <= 2**53 - 1 or type(data['running']) is not bool:
        raise TrackerError('invalid_request')
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _user(db, owner):
    row = db.execute(text('SELECT id,username,display_name,discord_id,fluxer_id '
                          'FROM web_users WHERE id=:owner AND is_banned=0 AND is_disabled=0 AND email_verified=1'),
                     {'owner': owner}).mappings().first()
    if not row:
        raise TrackerError('invalid_token', status=401)
    # Steam aliases, ownership and private Journey data do not describe this source.
    return SimpleNamespace(**row, steam_username=None, allow_play_together_requests=False)


def _destination_allowed(platform, guild):
    try:
        configured = getattr(settings, 'DESKTOP_GAME_PRESENCE_GUILDS', None)
        if configured is None:configured = json.loads(os.getenv('QUESTLOG_DESKTOP_PRESENCE_GUILDS','{}'))
    except (ValueError,TypeError):
        return False
    if not isinstance(configured, dict) or platform not in ('discord', 'fluxer'):
        return False
    allowed = configured.get(platform, ())
    return isinstance(allowed, (list, tuple, set, frozenset)) and str(guild) in {str(value) for value in allowed}


def queue(db, user, value, now):
    """Only operator-approved guilds and verified current members can receive cards."""
    from app.questlog_web.models import WebCommunityBotConfig
    from app.fluxer_guild.models import WebFluxerGuildChannel
    configs = db.query(WebCommunityBotConfig).filter_by(event_type='game_presence', is_enabled=True).all()
    payload = build_game_presence_embed(user, GAMES[value['game_key']], None,
        igdb_game=SimpleNamespace(summary='', game_modes=['Massively Multiplayer'], cover_url=None),
        session_started_at=value['started_at'], session_ended_at=None if value['running'] else value['last_seen_at'],
        observed_at=now)
    for field in payload['fields']:
        if field['name'] == 'Session Time':
            field['value'] = ('Current session: ' if value['running'] else 'Last session: ') + _format_duration(value['elapsed_seconds'])
    payload.update(action='upsert_direct', message_key=(
        f"game_presence:{user.id}:desktop:{value['game_key']}:{value['process_instance']}:{value['started_at']}"))
    serialized = json.dumps(payload, separators=(',', ':'))
    count = 0
    for config in configs:
        platform = str(config.platform)
        if not config.channel_id or not _destination_allowed(platform, config.guild_id):
            continue
        if not _member_of_destination(db, user, platform, config.guild_id):
            continue
        # Fluxer channel ownership is checked again, not inferred from a configured ID.
        if platform == 'fluxer' and not db.query(WebFluxerGuildChannel).filter_by(
                guild_id=str(config.guild_id), channel_id=str(config.channel_id)).first():
            continue
        table = 'discord_pending_broadcasts' if platform == 'discord' else 'fluxer_pending_broadcasts'
        db.execute(text(f'INSERT INTO {table} (guild_id,channel_id,payload,created_at) VALUES (:guild,:channel,:payload,:now)'),
                   {'guild': str(config.guild_id), 'channel': str(config.channel_id), 'payload': serialized, 'now': now})
        count += 1
    return count


def consent_enabled(db, owner, grant):
    return bool(db.execute(select(consent.c.enabled).where(
        consent.c.owner_id == owner, consent.c.grant_id == grant)).scalar_one_or_none())


def read(db, principal):
    if SCOPE not in principal.scopes:
        raise TrackerError('insufficient_scope', status=403)
    row = db.execute(select(state).where(state.c.owner_id == principal.owner)).mappings().first()
    return {'schema': SCHEMA, 'next_sequence': row['sequence'] + 1 if row and row['grant_id'] == principal.grant else 1,
            'enabled': enabled(), 'sharing_enabled': consent_enabled(db,principal.owner,principal.grant),
            'consent_url': '/alfador-tracker/presence/'+principal.grant+'/'}


def ingest(db, principal, data, *, now=None):
    if not enabled():
        raise TrackerError('presence_disabled', status=403)
    if SCOPE not in principal.scopes:
        raise TrackerError('insufficient_scope', status=403)
    digest = validate(data)
    now = int(time.time()) if now is None else now
    # Lock the account first so concurrent first heartbeats cannot create two sessions.
    tracker_service.account(db, principal.owner, lock=True)
    if not consent_enabled(db,principal.owner,principal.grant):
        raise TrackerError('presence_consent_required',status=403)
    user = _user(db, principal.owner)
    current = db.execute(select(state).where(state.c.owner_id == principal.owner).with_for_update()).mappings().first()
    if current and current['grant_id'] == principal.grant:
        if data['sequence'] < current['sequence']:
            raise TrackerError('stale_presence', status=409)
        if data['sequence'] == current['sequence']:
            if digest != current['request_digest']:
                raise TrackerError('presence_sequence_conflict', status=409)
            return {'schema': SCHEMA, 'accepted': True, 'duplicate': True, 'queued': 0}
    elif current and current['running'] and now - current['last_seen_at'] <= LEASE:
        raise TrackerError('another_device_is_sharing', status=409)
    same = current and current['grant_id'] == principal.grant and current['game_key'] == data['game_key'] and current['process_instance'] == data['process_instance']
    if not data['running'] and (not same or (not current['running'] and current['stop_reason'] != 'lease')):
        raise TrackerError('no_matching_session', status=409)
    resumed = same and (current['running'] or current['stop_reason'] == 'lease') and (now - current['last_seen_at'] <= GRACE or not data['running'])
    value = dict(owner_id=principal.owner, grant_id=principal.grant,
                 game_key=data['game_key'], process_instance=data['process_instance'],
                 sequence=data['sequence'], request_digest=digest, started_at=now,
                 last_seen_at=now, elapsed_seconds=0, running=data['running'], last_queued_at=now,
                 stop_reason='' if data['running'] else 'stopped')
    queued = 0
    if resumed:
        value['started_at'] = current['started_at']
        gap = max(0, now - current['last_seen_at'])
        value['elapsed_seconds'] = current['elapsed_seconds'] + (gap if gap <= LEASE else 0)
        value['last_queued_at'] = current['last_queued_at']
    elif current and current['running']:
        finished = {**current, 'running': False}
        gap = max(0, now-current['last_seen_at'])
        if gap <= LEASE:
            finished['elapsed_seconds'] += gap
            finished['last_seen_at'] = now
        queued += queue(db, user, finished, now)
    if not resumed or not data['running'] or now - value['last_queued_at'] >= REFRESH:
        queued += queue(db, user, value, now)
        value['last_queued_at'] = now
    if current:
        db.execute(update(state).where(state.c.owner_id == principal.owner).values(**value))
    else:
        db.execute(insert(state).values(**value))
    return {'schema': SCHEMA, 'accepted': True, 'duplicate': False, 'queued': queued,
            'next_sequence': data['sequence'] + 1}


def expire(db, *, now=None):
    """Called by an explicit worker; stale clients cannot leave a card playing forever."""
    if not enabled():
        return 0
    now = int(time.time()) if now is None else now
    rows = db.execute(select(state).where(state.c.running == True,
        state.c.last_seen_at < now - LEASE).limit(500).with_for_update()).mappings().all()
    count = 0
    for row in rows:
        grant = db.execute(select(tracker_schema.grants).where(tracker_schema.grants.c.id == row['grant_id'])).mappings().first()
        try:
            if grant:tracker_service._valid_grant(db, grant, now=now)
        except TrackerError:
            grant = None
        authorized = (grant and grant['owner_id'] == row['owner_id'] and not grant['revoked_at']
                      and now < min(grant['idle_expires_at'], grant['absolute_expires_at'])
                      and SCOPE in grant['scopes'].split() and consent_enabled(db,row['owner_id'],row['grant_id']))
        if authorized:
            try:
                user = _user(db, row['owner_id'])
            except TrackerError:
                authorized = False
            if authorized:
                count += queue(db, user, {**row, 'running': False}, now)
        db.execute(update(state).where(state.c.owner_id == row['owner_id']).values(running=False, stop_reason='lease'))
    return count
