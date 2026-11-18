"""Fixed Steam library transport, private-pipe input and hard timeout in parent."""
import json
import sys
import time

import requests


def fetch(payload):
    maximum=payload['maximum']
    if type(maximum) is not int or not 1<=maximum<=8*1024*1024:raise ValueError('bounds')
    started=time.monotonic()
    with requests.Session() as session:
        session.trust_env=False
        with session.get('https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/',
                params=payload['params'],timeout=(2,2),allow_redirects=False,
                headers={'Accept':'application/json','Accept-Encoding':'identity'},stream=True) as response:
            if response.headers.get('Content-Encoding','identity').lower() not in {'identity',''}:
                raise ValueError('encoding')
            body=bytearray()
            for chunk in response.iter_content(32768):
                body.extend(chunk)
                if len(body)>maximum or time.monotonic()-started>6:raise ValueError('bounds')
            # Transport only. The existing Steam adapter remains the authority
            # on private/empty libraries and error classification.
            return {'status':response.status_code,'body':body.decode('utf-8')}


if __name__=='__main__':
    try:
        raw=sys.stdin.buffer.read(32769)
        result=fetch(json.loads(raw)) if len(raw)<=32768 else {'error':True}
    except Exception:
        result={'error':True}
    sys.stdout.write(json.dumps(result))
