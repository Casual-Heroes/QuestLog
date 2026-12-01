"""Fixed-origin worker RPC helper. Private keys are supplied by local secure storage."""
import base64,json,time
from uuid import uuid4
import requests
from . import auth,wire

ORIGIN='https://questlog.casual-heroes.com'

def call(worker_id,private_key,operation,payload,operation_id=None):
    wire.identifier(worker_id);operation_id=operation_id or str(uuid4());wire.identifier(operation_id)
    body=json.dumps({'version':wire.VERSION,'operation':operation,'operation_id':operation_id,'payload':payload},
        sort_keys=True,separators=(',',':')).encode()
    if len(body)>16000:raise ValueError('bounded_dispatcher_request_required')
    request_id=str(uuid4());timestamp=str(int(time.time()))
    signature=base64.b64encode(private_key.sign(auth.message(worker_id,request_id,timestamp,body))).decode()
    headers={'Content-Type':'application/json','Accept':'application/json',
        'User-Agent':'QuestLogDispatcher/1.0 (reference worker)',
        'X-QuestLog-Worker-ID':worker_id,'X-QuestLog-Request-ID':request_id,'X-QuestLog-Timestamp':timestamp,
        'X-QuestLog-Signature':signature}
    with requests.Session() as transport:
        transport.trust_env=False
        response=transport.post(ORIGIN+wire.WORKER_PATH,data=body,headers=headers,timeout=(3,12),allow_redirects=False,stream=True)
        try:
            raw=bytearray()
            for chunk in response.iter_content(8192):
                raw.extend(chunk)
                if len(raw)>65536:raise ValueError('dispatcher_reply_too_large')
            from questlog_handoff_reviews.store import decode
            value=decode(raw)
            if not response.ok:raise ValueError(value.get('error','dispatcher_request_rejected'))
            if value.get('version')!=wire.VERSION:raise ValueError('dispatcher_version_mismatch')
            return value
        finally:response.close()
