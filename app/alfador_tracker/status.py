"""Independent owner-only Tracker reads. Never call capability-token status routes.

Use a separate repeatable-read transaction: the authentication pool otherwise uses
READ COMMITTED. No row locks, heartbeat, resource allocation or gameplay writes.
"""
from contextlib import contextmanager
import time

from django.core import signing
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import reads
from .protocol import SCOPES, TrackerError, identifier, purpose_hash
from app.questlog_web.soulslike_boss_catalog import boss_was_defeated, boss_is_superseded

ROOT = '/api/v1/alfador-tracker/'
MAX_ROWS = 20000
SESSION_FIELDS = (*reads.JOURNEY_COLUMNS, 'session_death_count', 'lifetime_playtime_sec',
    'app_streak_sec', 'longest_life_sec', 'current_life_start', 'session_start_ts',
    'listener_last_ping', 'listener_game_running', 'game_stopped_at', 'session_paused_at',
    'last_attempted_boss', 'last_attempted_boss_key', 'rage_pct', 'rage_name',
    'hollow_streak', 'hollow_entered_at', 'time_in_hollow_sec')
CHILDREN = {
    'deaths': ('sl_death_events', ('id', 'boss_name', 'boss_key', 'area_name', 'died_at', 'life_duration_sec')),
    'bosses': ('sl_session_bosses', ('id', 'boss_key', 'boss_name', 'is_defeated', 'defeated_at')),
    'collections': ('sl_collection_item_status', ('id', 'item_name', 'item_type', 'is_collected',
        'collected_at', 'collection_method')),
}


@contextmanager
def snapshot_transaction(db):
    bind = db.get_bind()
    isolation = 'REPEATABLE READ' if bind.dialect.name in ('mysql', 'mariadb') else 'SERIALIZABLE'
    with bind.connect().execution_options(isolation_level=isolation) as connection:
        with Session(connection) as reader:
            yield reader
            # Always rollback this read snapshot, never commit gameplay state.
            reader.rollback()


def descriptor(enabled, registered):
    return {'schema': 'questlog.alfador-tracker.status-manifest.v1', 'enabled': bool(enabled),
        'required_scope': SCOPES[2], 'scope_registered': SCOPES[2] in registered,
        'supported_games': ['elden_ring', 'err'], 'writes': False,
        'status_url_template': ROOT+'me/journeys/{id}/status/',
        'page_url_template': ROOT+'me/journeys/{id}/status/{section}/',
        'openapi_url': ROOT+'status-openapi/', 'minimum_poll_seconds': 30,
        'rate_eligibility_seconds': 1, 'maximum_page_size': 50,
        'maximum_snapshot_rows_per_section': MAX_ROWS,
        'consistency': 'repeatable_read_and_revision_bound_pages',
        'activation_evidence': 'runtime_registration_only_not_acceptance_receipt',
        'status_contract_version': '1.1.0',
        'overall_deaths_per_boss': {
            'field': 'overall_deaths_per_boss', 'numerator': 'total_deaths_including_imports_and_corrections',
            'denominator': 'defeated_bosses', 'rounding_decimal_places': 1,
            'zero_denominator': 'null', 'unknown_input': 'null',
            'legacy_true_death_rate_alias': False}}


def number(value):
    return reads._count(value, 999999999999)


def overall_death_metric(total, bosses):
    """Overall deaths/current clears, not the legacy boss-attributed metric.

    One clear per exact stored encounter key; ignore superseded legacy clears.
    Ambiguous duplicate states or a clear without an identity are unknown.
    """
    states = {}
    for boss in bosses:
        key = boss['boss_key']
        defeated = boss_was_defeated(boss['is_defeated'], boss['defeated_at'])
        if not key:
            if defeated:
                return None, None
            continue
        if key in states and states[key]!=defeated:
            return None, None
        states[key] = defeated
    cleared = {key for key, defeated in states.items() if defeated}
    denominator = sum(not boss_is_superseded(key, cleared) for key in cleared)
    return denominator, round(total/denominator, 1) if total is not None and denominator else None


def clocks(row, now):
    """Server-owned clocks and rates, available after any positive played time."""
    if row.get('_native_clocks') is not None and row['ended_at'] is None:
        result=dict(row['_native_clocks'])
        result['sitting_epoch']=reads.timestamp(result.pop('sitting_epoch_ms')/1000)
        result['life_epoch']=reads.timestamp(result.pop('life_epoch_ms')/1000)
        result['paused_at']=reads.timestamp(row['session_paused_at'])
        result['run_deaths_per_hour']=(round(number(row['death_count'])*3600/result['run_duration_sec'],1)
            if result['run_duration_sec'] and number(row['death_count']) is not None else None)
        return result
    active = row['ended_at'] is None
    paused = bool(row['is_paused'])
    ping = row['listener_last_ping']
    connected = bool(ping and 0 <= now-int(ping) <= 10)
    running = bool(active and connected and row['listener_game_running'] and not paused)
    start, life = row['session_start_ts'], row['current_life_start']
    manual = bool(active and not paused and row['timing_mode']=='manual' and start and not connected)
    live = max(0, now-int(ping)) if running else 0
    manual_delta = max(0, now-int(start)) if manual else 0
    persisted = number(row['listener_session_sec'])
    session_sec = (persisted if paused else
        persisted+live if running and persisted is not None else
        persisted+manual_delta if manual and persisted is not None else 0)
    boundary = row['game_stopped_at'] or (ping if row['listener_game_running'] else None)
    expired = bool(boundary and now-int(boundary)>300)
    session_deaths = 0 if expired else number(row['session_death_count'])
    lifetime = number(row['lifetime_playtime_sec'])
    if lifetime is not None:
        lifetime += live if running else manual_delta
    streak = number(row['app_streak_sec'])
    if streak is not None:
        streak = streak+live if running else streak+max(0, now-int(life)) if manual and life else streak if paused else 0
    longest = number(row['longest_life_sec'])
    if longest is not None and streak is not None:
        longest = max(longest, streak)
    def rate(deaths, seconds):
        return round(deaths*3600/seconds, 1) if deaths is not None and seconds is not None and seconds>0 else None
    return {'run_duration_sec': lifetime, 'lifetime_playtime_sec': lifetime,
        'session_sec': session_sec, 'streak_sec': streak, 'longest_life_sec': longest,
        'session_deaths': session_deaths,
        'session_deaths_per_hour': rate(session_deaths, session_sec),
        'run_deaths_per_hour': rate(number(row['death_count']), lifetime),
        'state': 'ended' if not active else 'paused' if paused else 'running' if running or manual else 'idle',
        'timer_command': 'run' if running or manual else 'hold',
        'rebase': 'replace_with_each_authoritative_snapshot',
        'sitting_epoch': reads.timestamp(start), 'life_epoch': reads.timestamp(life),
        'paused_at': reads.timestamp(row['session_paused_at']),
        'listener_connected': connected, 'sitting_boundary_expired': expired,
        'grace_remaining_sec': max(0, 300-(now-int(boundary))) if active and connected and not running and boundary else 0}


def _load(db, owner, public):
    mapping = reads._resource(db, owner, 'journey', public)
    row = db.execute(text('SELECT '+','.join(SESSION_FIELDS)+' FROM sl_collection_sessions '
        'WHERE id=:id AND user_id=:owner AND COALESCE(is_archived,0)!=2'),
        {'id': mapping['source_id'], 'owner': owner}).mappings().first()
    if not row or reads._journey_game(row)!=mapping['game']:
        raise TrackerError('not_found', status=404)
    row = dict(row)
    children = {}
    for key, (table, fields) in CHILDREN.items():
        # Every child read joins its owned parent. No caller-selected SQL names.
        children[key] = [dict(value) for value in db.execute(text('SELECT '+
            ','.join('c.'+field for field in fields)+f' FROM {table} c '
            'JOIN sl_collection_sessions j ON j.id=c.session_id '
            'WHERE j.id=:id AND j.user_id=:owner AND COALESCE(j.is_archived,0)!=2 '
            'ORDER BY c.id LIMIT :cap'),
            {'id': row['id'], 'owner': owner, 'cap': MAX_ROWS+1}).mappings()]
        if len(children[key])>MAX_ROWS:
            raise TrackerError('snapshot_capacity_exceeded', status=503)
    linked = None
    if row['build_id'] is not None:
        exists = db.execute(text(f'SELECT id FROM {reads.TABLES[mapping["game"]]} '
            'WHERE id=:id AND user_id=:owner'), {'id': row['build_id'], 'owner': owner}).scalar_one_or_none()
        if exists is not None:
            build = reads._build(db, owner, mapping['game'], exists)
            public_build = db.execute(text('SELECT id FROM web_alfador_tracker_resources WHERE owner_id=:owner '
                "AND kind='build' AND game=:game AND source_id=:id"),
                {'owner': owner, 'game': mapping['game'], 'id': exists}).scalar_one_or_none()
            linked = {'id': public_build,
                'revision': reads.revision({'game': mapping['game'], 'version': reads.data_version(mapping['game']), 'saved': build})}
    release = reads.data_version(mapping['game'])
    rev = reads.revision({'row': row, 'children': children, 'linked_build': linked, 'release': release})
    from .gameplay_bridge import native_clocks
    row['_native_clocks']=native_clocks(db,owner,row['id'],int(time.time()))
    return row, children, linked, release, rev


def _identity(owner, public, kind, source):
    return purpose_hash('tracker-status:'+str(owner)+':'+public+':'+kind, source)[:40]


def project(row, children, linked, release, rev, owner, public, now):
    time_state = clocks(row, now)
    events, bosses = children['deaths'], children['bosses']
    by_boss = {}
    for event in events:
        if event['boss_key']:
            by_boss[event['boss_key']] = by_boss.get(event['boss_key'], 0)+1
    focus = row['last_attempted_boss_key']
    available = [b for b in bosses if not boss_was_defeated(b['is_defeated'], b['defeated_at'])]
    if not focus and row['last_attempted_boss']:
        matches = [b for b in available if b['boss_name']==row['last_attempted_boss']]
        focus = matches[0]['boss_key'] if len(matches)==1 else None
    if focus not in {b['boss_key'] for b in available}:
        focus = None
    boss_deaths = sum(e['boss_name'] is not None for e in events)
    total = number(row['death_count'])
    defeated_count, overall_rate = overall_death_metric(total, bosses)
    fury = number(row['rage_pct'])
    hollow_time = number(row['time_in_hollow_sec'])
    if hollow_time is not None and fury is not None and fury>=100 and row['hollow_entered_at'] and row['ended_at'] is None:
        hollow_time += max(0, now-int(row['hollow_entered_at']))
    return {'schema': 'questlog.alfador-tracker.status.v1', 'journey_id': public,
        'game': reads._journey_game(row), 'data_release': release, 'progress_revision': rev,
        'observed_at': reads.timestamp(now), 'linked_build': linked,
        'total_deaths': total, 'deaths_per_boss': by_boss,
        'defeated_bosses': defeated_count, 'overall_deaths_per_boss': overall_rate,
        'current_boss_key': focus, 'current_boss_deaths': by_boss.get(focus, 0) if focus else None,
        'boss_deaths_total': boss_deaths,
        'non_boss_deaths_total': max(0, total-boss_deaths) if total is not None else None,
        'death_breakdown_valid': total is not None and boss_deaths<=total,
        **time_state,
        'fury': {'percentage': fury, 'name': row['rage_name'],
            'is_hollow': fury>=100 if fury is not None else None,
            'hollow_streak': number(row['hollow_streak']), 'time_in_hollow_sec': hollow_time,
            'hollow_entered_at': reads.timestamp(row['hollow_entered_at']),
            'epoch': None, 'authority': 'persisted_server_state', 'decay': 'no_client_time_decay'},
        'history': {'retained_events': len(events),
            'totals_without_retained_events': max(0, total-len(events)) if total is not None else None,
            'coverage': 'retained_only_not_proof_of_complete_history', 'historical_counters_available': False},
        'sections': {key: {'count': len(value), 'url': ROOT+f'me/journeys/{public}/status/{key}/'}
            for key, value in children.items()}}


def _page(query, owner, public, section, rev):
    raw = query.get('limit', '25')
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdecimal() or not 1<=int(raw)<=50:
        raise TrackerError('invalid_request')
    offset = 0
    if query.get('cursor'):
        try:
            if len(query['cursor'])>2048:
                raise ValueError()
            data = signing.loads(query['cursor'], salt='tracker-status-v1', max_age=300)
            if data['binding']!=purpose_hash('status-page', f'{owner}:{public}:{section}'):
                raise ValueError()
            if data['revision']!=rev:
                raise TrackerError('snapshot_changed', status=409)
            offset = data['offset']
            if type(offset) is not int or not 0<=offset<=MAX_ROWS:
                raise ValueError()
        except (signing.BadSignature, KeyError, ValueError, TypeError) as exc:
            if isinstance(exc, TrackerError):
                raise
            raise TrackerError('invalid_cursor') from None
    return int(raw), offset


def read(db, owner, public, section, query):
    identifier(public)
    if section not in ('summary', *CHILDREN):
        raise TrackerError('not_found', status=404)
    with snapshot_transaction(db) as reader:
        row, children, linked, release, rev = _load(reader, owner, public)
        expected = query.get('expected_revision')
        if expected is not None and expected!=rev:
            raise TrackerError('snapshot_changed', status=409)
        now = int(time.time())
        if section=='summary':
            return project(row, children, linked, release, rev, owner, public, now)
        limit, offset = _page(query, owner, public, section, rev)
        source = children[section]
        items = []
        for value in source[offset:offset+limit]:
            stable = _identity(owner, public, section, value['id'])
            if section=='deaths':
                items.append({'id': stable, 'boss_key': value['boss_key'], 'boss_name': value['boss_name'],
                    'area_name': value['area_name'], 'died_at': reads.timestamp(value['died_at']),
                    'life_duration_sec': number(value['life_duration_sec']), 'recorded_counters': None})
            elif section=='bosses':
                items.append({'id': stable, 'boss_key': value['boss_key'], 'name': value['boss_name'],
                    'is_defeated': boss_was_defeated(value['is_defeated'], value['defeated_at']),
                    'defeated_at': reads.timestamp(value['defeated_at'])})
            else:
                category = {'weapon': 'weapons', 'talisman': 'talismans', 'spell': 'goods'}.get(value['item_type'], value['item_type'])
                item = reads._item(reads._journey_game(row), category, name=value['item_name']) if category in (
                    'weapons', 'armor', 'talismans', 'goods', 'spirits', 'tears', 'curios', 'runeforging') else None
                items.append({'id': stable, 'canonical_id': item['id'] if item and item['resolution']=='resolved' else None,
                    'category': value['item_type'], 'name': value['item_name'],
                    'collected': bool(value['is_collected']) if value['is_collected'] in (0, 1) else None,
                    'collected_at': reads.timestamp(value['collected_at']),
                    'provenance': value['collection_method'], 'planned_build_revision': linked['revision'] if linked else None,
                    'equipped_state': 'not_implied'})
        cursor = signing.dumps({'binding': purpose_hash('status-page', f'{owner}:{public}:{section}'),
            'revision': rev, 'offset': offset+limit}, salt='tracker-status-v1', compress=True) if offset+limit<len(source) else None
        return {'schema': 'questlog.alfador-tracker.status-page.v1', 'journey_id': public,
            'game': reads._journey_game(row), 'section': section, 'progress_revision': rev,
            'observed_at': reads.timestamp(now), 'items': items, 'next_cursor': cursor,
            'total_retained': len(source), 'complete': cursor is None,
            'missing_rows': 'unknown_not_false', 'removed_items': 'no_tombstone_history_available'}
