"""Closed static-reference library; broker.py owns actor and release authorization.

No grants, private journal ingestion, provider calls or game actions live here.
Installing this library does not enable the separate reference broker policy.
"""
import json
from .index import require, WorldError
from .schedule import next_start


def execute(catalog, request):
    require(isinstance(request,dict), 'invalid_world_request')
    fields = {
        'record': {'operation','kind','row_id'},
        'search': {'operation','kind','query','limit','offset'},
        'quest-work-reference': {'operation','work_id'},
        'target-reference': {'operation','kind','base_id'},
        'next-start': {'operation','utc_milliseconds','hhmm'},
    }
    operation = request.get('operation')
    require(isinstance(operation,str) and operation in fields and set(request) == fields[operation], 'invalid_world_request')
    try:
        encoded_size = len(json.dumps(request,allow_nan=False).encode())
    except (TypeError, ValueError, RecursionError):
        raise WorldError('invalid_world_request') from None
    require(encoded_size <= 4096, 'world_request_too_large')
    if operation == 'record':
        result = catalog.record(request['kind'],request['row_id'])
    elif operation == 'search':
        result = catalog.search(request['kind'],request['query'],limit=request['limit'],offset=request['offset'])
    elif operation == 'quest-work-reference':
        result = catalog.resolve_quest_work(request['work_id'])
    elif operation == 'target-reference':
        result = catalog.resolve_target(request['kind'],request['base_id'])
    else:
        result = next_start(request['utc_milliseconds'],request['hhmm'])
    require(len(json.dumps(result,allow_nan=False).encode()) <= 65536, 'world_result_too_large')
    return result
