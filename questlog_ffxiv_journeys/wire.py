"""Closed native ingress schemas. The existing local add-on v2 is not widened."""
from . import service as c, state


def obj(properties, optional=()):
    return {'type': 'object', 'additionalProperties': False, 'properties': properties,
            'required': [key for key in properties if key not in optional]}


def document():
    integer = {'type': 'integer', 'minimum': 0, 'maximum': 2**53-1}
    positive = {**integer, 'minimum': 1}
    nullable = lambda value: {'anyOf': [value, {'type': 'null'}]}
    identity = {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{22,64}$'}
    generation = {'type': 'string', 'pattern': '^[a-f0-9]{32}$'}
    stamp = integer
    operation = {'type': 'string', 'format': 'uuid'}
    base = {'expected_revision': positive, 'operation_id': operation}
    context = obj({key: nullable(positive) for key in ('job_id', 'level', 'synced_level', 'territory_id', 'duty_id', 'world_id')})
    events = []
    for kind in state.KINDS:
        props = {'kind': {'const': kind}, 'generation': generation, 'sequence': positive, 'observed_at': stamp}
        if kind == 'context':
            props.update(context=context, life={'enum': ['alive', 'dead', 'unknown']})
        elif kind.startswith('duty_'):
            props['duty_id'] = positive
        events.append(obj(props))
    watch_row = obj({'achievement_id': positive, 'current': nullable(integer), 'target': nullable(integer),
                     'completed': {'type': ['boolean', 'null']}})
    snapshot_base = {**base, 'snapshot_id': identity}
    snapshots = [obj({**snapshot_base, 'action': {'const': 'begin'}, 'generation': generation,
                     'observed_at': stamp, 'complete': {'type': 'boolean'}}),
                 obj({**snapshot_base, 'action': {'const': 'chunk'}, 'chunk_index': integer,
                      'rows': {'type': 'array', 'minItems': 1, 'maxItems': 64, 'items': watch_row}}),
                 obj({**snapshot_base, 'action': {'const': 'commit'}, 'expected_chunks': integer, 'expected_rows': integer})]
    duty = obj({'duty_id': positive, 'played_seconds': integer, 'personal_deaths': integer,
                'reported_wipes': integer, 'completed': {'type': 'boolean'}, 'live': {'type': 'boolean'}})
    projection = obj({'status': {'enum': ['tracking', 'paused', 'ended']}, 'generation': nullable(generation),
        'sequence': integer, 'source_observed_at': nullable(stamp), 'lease_until': stamp, 'accounted_at': stamp,
        'played_seconds': integer, 'session_seconds': integer, 'total_deaths': integer, 'session_deaths': integer,
        'life': {'enum': ['alive', 'dead', 'unknown']}, 'context': nullable(context), 'duty': nullable(duty),
        'coverage': {'const': 'partial'}, 'last_observed_at': stamp, 'session_baseline_snapshot': nullable(identity),
        'fresh': {'type': 'boolean'}, 'session_deaths_per_hour': {'type': ['number', 'null']},
        'run_deaths_per_hour': {'type': ['number', 'null']}})
    journey = obj({'schema': {'const': 'questlog.ffxiv-journey.v1'}, 'id': identity, 'game': {'const': 'ffxiv'},
        'name': {'type': 'string', 'maxLength': 100}, 'character_label': {'type': 'string', 'maxLength': 80},
        'revision': positive, 'linked': {'type': 'boolean'}, 'server_now': stamp,
        'selected_achievements': {'type': 'array', 'maxItems': 3, 'uniqueItems': True, 'items': positive},
        'active_watchlist': nullable(identity), 'state': projection,
        'evidence': {'const': 'client_reported_not_independent_game_attestation'},
        'competitive_or_xp_authority': {'const': False}})
    watch_page = obj({'schema': {'const': 'questlog.ffxiv-watchlist.v1'}, 'snapshot_id': nullable(identity),
        'results': {'type': 'array', 'maxItems': 100, 'items': obj({**watch_row['properties'],
            'remaining': nullable(integer), 'name': {'type': ['string', 'null']}, 'reward': {'type': ['string', 'null']},
            'catalog_release': {'type': ['string', 'null']}})},
        'revision': positive, 'count': nullable(integer), 'offset': integer, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100},
        'completeness': {'enum': ['complete', 'unavailable']}, 'observed_at': nullable(stamp), 'fresh': {'type': 'boolean'},
        'selected_achievement_ids': {'type': 'array', 'maxItems': 3, 'items': positive}})
    goal = obj({'achievement_id': positive, 'name': {'type': ['string', 'null']}, 'reward': {'type': ['string', 'null']},
        'watched': {'type': ['boolean', 'null']}, 'current': nullable(integer), 'target': nullable(integer),
        'completed': {'type': ['boolean', 'null']}, 'remaining': nullable(integer), 'observed_at': nullable(stamp),
        'session_progress': {'type': ['integer', 'null']}, 'fresh': {'type': 'boolean'}, 'requires_attention': {'type': 'boolean'}})
    schemas = {'Journey': journey, 'EventRequest': obj({**base, 'event': {'oneOf': events}}),
        'ControlRequest': obj({**base, 'action': {'enum': ['start', 'resume', 'pause', 'end_session']}, 'generation': nullable(generation)}),
        'SelectGoalsRequest': obj({**base, 'achievement_ids': {'type': 'array', 'maxItems': 3, 'uniqueItems': True, 'items': positive}}),
        'SnapshotRequest': {'oneOf': snapshots}, 'WatchPage': watch_page,
        'Goals': obj({'schema': {'const': 'questlog.ffxiv-goals.v1'}, 'revision': positive,
                      'results': {'type': 'array', 'maxItems': 3, 'items': goal}}),
        'LinkRequest': obj({'name': {'type': 'string', 'minLength': 1, 'maxLength': 100},
            'character_label': {'type': 'string', 'minLength': 1, 'maxLength': 80},
            'character_commitment': {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}, 'journey_id': nullable(identity)}),
        'LinkStarted': obj({'id': identity, 'status': {'const': 'pending'}, 'expires_at': stamp,
                           'review_url': {'type': 'string', 'pattern': '^/alfador-tracker/ffxiv/links/[A-Za-z0-9_-]+/$'}}),
        'LinkStatus': obj({'id': identity, 'status': {'enum': ['pending', 'approved', 'denied', 'expired']},
                          'journey_id': nullable(identity), 'expires_at': stamp}),
        'JourneyList': obj({'results': {'type': 'array', 'maxItems': 100, 'items': journey}, 'offset': integer, 'limit': positive}),
        'Operation': obj({'schema': {'const': 'questlog.ffxiv-operation.v1'}, 'operation_id': operation,
            'applied_revision': positive, 'current_revision': positive, 'accepted': {'const': True}, 'recorded_at': stamp}),
        'Error': obj({'error': {'type': 'string', 'pattern': '^[a-z0-9_]{1,80}$'},
                      'error_description': {'type': 'string'}, 'request_id': identity})}
    schemas['Manifest'] = obj({'schema': {'const': 'questlog.ffxiv-journeys-manifest.v1'},
        'version': {'const': '1.0.0'}, 'game': {'const': 'ffxiv'}, 'enabled': {'type': 'boolean'},
        'schema_installed': {'type': 'boolean'}, 'root': {'const': c.ROOT}, 'openapi_url': {'const': c.ROOT+'openapi/'},
        'browser_url': {'const': '/ffxiv/journeys/'}, 'minimum_poll_seconds': {'const': 2},
        'source_lease_seconds': {'const': 10}, 'maximum_chunk_rows': {'const': 64}, 'maximum_request_bytes': {'const': 16384},
        'maximum_page_rows': {'const': 100}, 'selected_achievement_limit': {'const': 3}, 'source_watchlist_limit': {'const': None},
        'explicit_character_browser_link_required': {'const': True}, 'ai_credentials_accepted': {'const': False},
        'independent_game_attestation': {'const': False}, 'xp_or_competitive_updates': {'const': False},
        'watchlist_producer_compatibility_verified': {'const': False},
        'required_scopes': {'type': 'array', 'items': {'type': 'string'}}, 'sse_supported': {'const': False},
        'delivery': {'const': 'revision_bound_polling'}})
    ref = lambda name: {'$ref': '#/components/schemas/'+name}
    def operation(response, scope, request=None, paged=False):
        result = {'security': [{'trackerBearer': []}], 'x-required-scopes': ['tracker:journeys:read', scope],
            'responses': {'200': {'description': 'Owner-bound result. Private/no-store.',
                'content': {'application/json': {'schema': ref(response)}}}}}
        for code in (400,401,403,404,409,413,429,503):
            result['responses'][str(code)] = {'description': 'Fixed safe error; never retry a mutation with a new operation ID blindly.',
                'content': {'application/json': {'schema': ref('Error')}}}
        if request:
            result['requestBody'] = {'required': True, 'content': {'application/json': {'schema': ref(request)}}}
        if paged:
            result['parameters'] = [{'in': 'query', 'name': key, 'schema': integer} for key in ('offset','limit')]
        return result
    paths = {c.ROOT+'journeys/': {'get': operation('JourneyList', 'tracker:journeys:read', paged=True)},
        c.ROOT+'links/': {'post': operation('LinkStarted', 'tracker:enroll:write', 'LinkRequest')},
        c.ROOT+'links/{link_id}/': {'get': operation('LinkStatus', 'tracker:enroll:write')}}
    paths[c.ROOT+'manifest/'] = {'get': {'responses': {'200': {'description': 'Source candidate discovery; consult enabled and producer compatibility separately.',
        'content': {'application/json': {'schema': ref('Manifest')}}}}}}
    paths[c.ROOT+'openapi/'] = {'get': {'responses': {'200': {'description': 'This versioned OpenAPI document.'}}}}
    target = c.ROOT+'journeys/{journey_id}/'
    paths[target] = {'get': operation('Journey', 'tracker:journeys:read')}
    paths[target+'goals/'] = {'get': operation('Goals', 'tracker:journeys:read')}
    paths[target+'operations/{operation_id}/'] = {'get': operation('Operation', 'tracker:journeys:read')}
    paths[target+'watchlist/'] = {'get': operation('WatchPage', 'tracker:journeys:read', paged=True)}
    paths[target+'watchlist/']['get']['parameters'].append({'in': 'query', 'name': 'expected_revision', 'schema': positive})
    for suffix, request in (('control', 'ControlRequest'), ('events', 'EventRequest'), ('select-goals', 'SelectGoalsRequest'), ('watchlist-snapshots', 'SnapshotRequest')):
        paths[target+suffix+'/'] = {'post': operation('Journey', 'tracker:timing', request)}
        if suffix in ('select-goals', 'watchlist-snapshots'):
            paths[target+suffix+'/']['post']['x-required-scopes'].append('tracker:progress')
    paths[target+'events/']['post']['x-kind-specific-scopes'] = {
        'player_died': 'tracker:deaths', 'alive_again': 'tracker:deaths',
        **{kind: 'tracker:progress' for kind in state.KINDS if kind.startswith('duty_')}}
    for path, item in paths.items():
        for key in ('journey_id','link_id','operation_id'):
            if '{'+key+'}' in path:
                item.setdefault('parameters', []).append({'in': 'path', 'name': key, 'required': True,
                    'schema': {'type': 'string', 'format': 'uuid'} if key == 'operation_id' else identity})
    return {'openapi': '3.1.0', 'info': {'title': 'QuestLog FFXIV Journeys candidate', 'version': '1.0.0'},
        'paths': paths, 'components': {'schemas': schemas, 'securitySchemes': {'trackerBearer': {'type': 'http', 'scheme': 'bearer', 'bearerFormat': 'opaque independent Tracker access'}}},
        'x-source-compatibility': 'watchlist producer is proposed until addon publishes compatible fixtures',
        'x-no-ai-writes': True, 'x-browser-link-required': True, 'x-no-game-writes': True}
