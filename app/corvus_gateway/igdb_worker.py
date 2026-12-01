"""Fixed provider worker. Secrets travel only over private stdin, never argv.

The parent imposes a wall-clock timeout, including DNS resolution. This worker
has no Django/database access, inherited configuration, or arbitrary URL input.
"""
import json
import sys
import time

import requests

ENDPOINTS={'games','genres','platforms','themes','game_modes','game_types','game_statuses','companies'}


def read_json(response, maximum):
    response.raise_for_status()
    body=bytearray()
    started=time.monotonic()
    for chunk in response.iter_content(32768):
        body.extend(chunk)
        if len(body)>maximum or time.monotonic()-started>6:
            raise ValueError('response bounds')
    return json.loads(body)


def fetch(payload):
    endpoint=payload['endpoint'];query=payload['query']
    if endpoint not in ENDPOINTS or not isinstance(query,str) or len(query)>16000:
        return {'error':'igdb_invalid_request'}
    # Fresh token stays inside the child. No credential-bearing output envelope.
    with requests.Session() as session:
        session.trust_env=False
        with session.post('https://id.twitch.tv/oauth2/token',data={
            'client_id':payload['client_id'],'client_secret':payload['client_secret'],
            'grant_type':'client_credentials'},timeout=(2,3),allow_redirects=False,stream=True) as response:
            if response.status_code!=200:return {'error':'igdb_auth_unavailable'}
            token=read_json(response,32768).get('access_token')
            if not isinstance(token,str) or not token:return {'error':'igdb_auth_unavailable'}
        with session.post('https://api.igdb.com/v4/'+endpoint,data=query.encode('utf-8'),
                headers={'Client-ID':payload['client_id'],'Authorization':'Bearer '+token,
                         'Accept':'application/json','Content-Type':'text/plain'},
                timeout=(2,3),allow_redirects=False,stream=True) as response:
            if response.status_code==429:return {'error':'igdb_rate_limited'}
            if response.status_code!=200:return {'error':'igdb_unavailable'}
            rows=read_json(response,2*1024*1024)
            if not isinstance(rows,list) or len(rows)>51 or any(not isinstance(row,dict) for row in rows):
                return {'error':'igdb_invalid_response'}
            return {'rows':rows}


if __name__=='__main__':
    try:
        raw=sys.stdin.buffer.read(32769)
        result=fetch(json.loads(raw)) if len(raw)<=32768 else {'error':'igdb_invalid_request'}
    except Exception:
        result={'error':'igdb_unavailable'}
    sys.stdout.write(json.dumps(result))
