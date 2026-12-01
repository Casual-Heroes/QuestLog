"""Exact additive status-read schemas; existing OpenAPI 1.3 is unchanged."""
from .protocol import SCOPES
from .status import ROOT


def obj(properties):
    return {'type': 'object', 'additionalProperties': False,
        'required': list(properties), 'properties': properties}


def document():
    string = {'type': 'string'}
    nullable_string = {'type': ['string', 'null']}
    count = {'type': 'integer', 'minimum': 0}
    nullable_count = {'type': ['integer', 'null'], 'minimum': 0}
    boolean = {'type': 'boolean'}
    nullable_boolean = {'type': ['boolean', 'null']}
    identity = {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{22,80}$'}
    digest = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
    timestamp = {'type': ['string', 'null'], 'format': 'date-time'}
    link = {'anyOf': [obj({'id': {'type': ['string', 'null']}, 'revision': digest}), {'type': 'null'}]}
    fields = {
        'schema': {'const': 'questlog.alfador-tracker.status.v1'}, 'journey_id': identity,
        'game': {'enum': ['elden_ring', 'err']}, 'data_release': string, 'progress_revision': digest,
        'observed_at': timestamp, 'linked_build': link, 'total_deaths': nullable_count,
        'defeated_bosses': {**nullable_count, 'description': 'Unique exact stored defeated encounter keys, excluding superseded legacy clears. Explicit false defeats override old timestamps. Null for missing clear identity or contradictory duplicate states.'},
        'overall_deaths_per_boss': {'type': ['number', 'null'], 'minimum': 0,
            'description': 'Server-authoritative total_deaths / defeated_bosses, rounded to one decimal. Includes imported/corrected totals; no invented history. Null for zero/unknown denominator or unknown total. Zero deaths with positive denominator returns 0. Not an alias for legacy true_death_rate (boss-attributed numerator).'},
        'deaths_per_boss': {'type': 'object', 'additionalProperties': count},
        'current_boss_key': nullable_string, 'current_boss_deaths': nullable_count,
        'boss_deaths_total': count, 'non_boss_deaths_total': nullable_count, 'death_breakdown_valid': boolean,
        **{key: nullable_count for key in ('run_duration_sec', 'lifetime_playtime_sec', 'session_sec',
            'streak_sec', 'longest_life_sec', 'session_deaths')},
        **{key: {'type': ['number', 'null'], 'minimum': 0,
            'description': 'Server-authoritative deaths/hour using only its matching actual-play clock. Null when clock is zero/unknown or count unknown. Available after one played second; no 600-second gate. Desktop must not recompute.'}
            for key in ('session_deaths_per_hour', 'run_deaths_per_hour')},
        'state': {'enum': ['running', 'paused', 'ended', 'idle']}, 'timer_command': {'enum': ['run', 'hold']},
        'rebase': {'const': 'replace_with_each_authoritative_snapshot'},
        **{key: timestamp for key in ('sitting_epoch', 'life_epoch', 'paused_at')},
        'listener_connected': boolean, 'sitting_boundary_expired': boolean, 'grace_remaining_sec': count,
        'fury': obj({'percentage': nullable_count, 'name': nullable_string, 'is_hollow': nullable_boolean,
            'hollow_streak': nullable_count, 'time_in_hollow_sec': nullable_count, 'hollow_entered_at': timestamp,
            'epoch': {'type': 'null'}, 'authority': {'const': 'persisted_server_state'},
            'decay': {'const': 'no_client_time_decay'}}),
        'history': obj({'retained_events': count, 'totals_without_retained_events': nullable_count,
            'coverage': {'const': 'retained_only_not_proof_of_complete_history'},
            'historical_counters_available': {'const': False}}),
        'sections': obj({key: obj({'count': count, 'url': string}) for key in ('deaths', 'bosses', 'collections')})}
    common = {'id': {'type': 'string', 'pattern': '^[a-f0-9]{40}$'}}
    items = {
        'deaths': obj({**common, 'boss_key': nullable_string, 'boss_name': nullable_string,
            'area_name': nullable_string, 'died_at': timestamp, 'life_duration_sec': nullable_count,
            'recorded_counters': {'type': 'null'}}),
        'bosses': obj({**common, 'boss_key': nullable_string, 'name': nullable_string,
            'is_defeated': boolean, 'defeated_at': timestamp}),
        'collections': obj({**common, 'canonical_id': nullable_string, 'category': nullable_string,
            'name': nullable_string, 'collected': nullable_boolean, 'collected_at': timestamp,
            'provenance': nullable_string, 'planned_build_revision': {'type': ['string', 'null']},
            'equipped_state': {'const': 'not_implied'}})}
    pages = {}
    for section, item in items.items():
        pages[section] = obj({'schema': {'const': 'questlog.alfador-tracker.status-page.v1'},
            'journey_id': identity, 'game': {'enum': ['elden_ring', 'err']}, 'section': {'const': section},
            'progress_revision': digest, 'observed_at': timestamp,
            'items': {'type': 'array', 'maxItems': 50, 'items': item}, 'next_cursor': nullable_string,
            'total_retained': count, 'complete': boolean,
            'missing_rows': {'const': 'unknown_not_false'},
            'removed_items': {'const': 'no_tombstone_history_available'}})
    paths = {}
    for section, schema in [('summary', obj(fields)), *pages.items()]:
        path = ROOT+'me/journeys/{journey_id}/status/'+('' if section=='summary' else section+'/')
        paths[path] = {'get': {'operationId': 'trackerStatus'+section.title(),
            'security': [{'IndependentBearer': []}], 'x-required-scope': SCOPES[2],
            'parameters': [{'in': 'path', 'name': 'journey_id', 'required': True, 'schema': identity},
                {'in': 'query', 'name': 'expected_revision', 'schema': digest},
                *([] if section=='summary' else [
                    {'in': 'query', 'name': 'limit', 'schema': {'type': 'integer', 'minimum': 1, 'maximum': 50, 'default': 25}},
                    {'in': 'query', 'name': 'cursor', 'schema': {'type': 'string', 'maxLength': 2048}}])],
            'responses': {'200': {'description': 'Owner-only read snapshot; Cache-Control: no-store.',
                'content': {'application/json': {'schema': schema}}},
                **{str(code): {'description': message} for code, message in (
                    (400, 'Invalid query/cursor.'), (401, 'Expired/revoked/wrong credential.'),
                    (403, 'Missing journey-read consent.'), (404, 'Missing/foreign/deleted journey.'),
                    (409, 'Snapshot changed. Discard all pages and restart from summary.'),
                    (429, 'Read budget exceeded.'), (503, 'Unavailable, deadline or bounded snapshot capacity.'))}}}}
    return {'openapi': '3.1.0', 'info': {'title': 'Independent Tracker status reads', 'version': '1.1.0'},
        'paths': paths, 'components': {'securitySchemes': {'IndependentBearer': {'type': 'http', 'scheme': 'bearer'}}}}
