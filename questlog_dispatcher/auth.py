"""Pinned per-worker Ed25519 requests. No cookies, AI tokens or shared secrets."""
import base64,hashlib,time
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.exceptions import InvalidSignature
from questlog_handoff_reviews import store as h
from . import state as s,wire as w,service

def message(worker_id,request_id,timestamp,body):
    return ('questlog.dispatcher.worker.v1\nPOST\n'+w.WORKER_PATH+'\n'+worker_id+'\n'+request_id+'\n'+str(timestamp)+'\n'+hashlib.sha256(body).hexdigest()).encode()

def authenticate(db,request,body):
    h.require(request.is_secure(),'dispatcher_https_required',403)
    h.require(not request.COOKIES and not request.headers.get('Origin') and not request.GET,'non_browser_worker_request_required',403)
    worker_id=w.identifier(request.headers.get('X-QuestLog-Worker-ID'))
    request_id=w.identifier(request.headers.get('X-QuestLog-Request-ID'))
    timestamp=request.headers.get('X-QuestLog-Timestamp','')
    h.require(timestamp.isascii() and timestamp.isdecimal() and len(timestamp)<=12,'invalid_request_timestamp',401)
    h.require(abs(int(time.time())-int(timestamp))<=60,'request_timestamp_outside_window',401)
    service.policy(db);worker=service.registered(db,worker_id)
    h.require(worker['enabled'],'worker_disabled',403)
    try:
        signature=base64.b64decode(request.headers.get('X-QuestLog-Signature',''),validate=True)
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(worker['public_key'])).verify(signature,message(worker_id,request_id,timestamp,body))
    except (ValueError,TypeError,InvalidSignature):raise h.Rejected('invalid_worker_signature',401) from None
    s.lock(db)
    fresh=service.registered(db,worker_id)
    h.require(fresh['enabled'] and fresh['public_key']==worker['public_key'],'worker_registration_changed',403)
    from sqlalchemy import select
    from uuid import uuid5,NAMESPACE_URL
    nonce_id=str(uuid5(NAMESPACE_URL,'dispatcher-nonce:'+worker_id+':'+request_id))
    h.require(not db.execute(select(h.events.c.id).where(h.events.c.id==nonce_id)).first(),'signed_request_replayed',409)
    s.event(db,worker_id,'dispatcher_nonce',{'body_sha256':hashlib.sha256(body).hexdigest(),'timestamp':int(timestamp)},
        'dispatcher-nonce:'+worker_id+':'+request_id)
    return worker_id
