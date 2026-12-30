"""Fixed metadata intake and opt-in private alerts. No artifact access/extraction/execution."""
import json
import time
from uuid import uuid4
from django.urls import reverse
from sqlalchemy import select,update,text
from app.alfador_tracker.database import session
from app.fluxer_guild.models import WebFluxerWebhookConfig
from . import store as s,transport


def poll():
    with session() as db:
        row=db.execute(select(s.policy).where(s.policy.c.id=='handoffs')).mappings().one()
        if not row['enabled']:return {'enabled':False,'imported':0}
        before=(row['generation'],row['position'])
    value=transport.fetch(*before)
    s.require(isinstance(value['generation'],str) and __import__('re').fullmatch('[0-9]{1,24}:[0-9]{1,24}',value['generation'])
        and type(value['position']) is int and 0<=value['position']<2**63,'invalid_source_cursor')
    s.require(value['generation']!=before[0] or value['position']>=before[1],'source_cursor_went_backwards')
    created=0;rejected=0
    with session() as db:
        row=db.execute(select(s.policy).where(s.policy.c.id=='handoffs').with_for_update()).mappings().one()
        if not row['enabled'] or (row['generation'],row['position'])!=before:return {'retry':'cursor_changed'}
        for line in value['lines']:
            try:
                event=s.decode(line)
                if isinstance(event,dict) and event.get('event')=='baseline_created':continue
                from . import supporting
                if isinstance(event,dict) and supporting.parent(event.get('path')):
                    # Keep the arrival audit, but do not ask the owner to install metadata.
                    s.validate_arrival(event);target=supporting.parent(event['path'])
                    s.audit(db,{'id':'source','revision':0,'plan_json':json.dumps({'path':event['path'],
                        'sha256':event['sha256'],'parent_path':target})},'supporting_metadata_received')
                    from . import context
                    if context.enabled(db):
                        found=db.execute(select(s.reviews).where(s.reviews.c.path==target,
                            s.reviews.c.status.notin_(['superseded','rejected'])) .with_for_update()).mappings().all()
                        for item in found:context.request_refresh(db,item)
                    continue
                # A bad metadata row is quarantined by count, never interpreted as instructions.
                with db.begin_nested():_,new=s.arrival(db,event)
                created+=int(new)
            except (s.Rejected,ValueError,TypeError):
                rejected+=1
                import hashlib
                s.audit(db,{'id':'source','revision':0,'plan_digest':hashlib.sha256(line.encode()).hexdigest()},'metadata_rejected')
        db.execute(update(s.policy).where(s.policy.c.id=='handoffs').values(generation=value['generation'],position=value['position'],
            last_poll_at=int(time.time()),rejected_total=row['rejected_total']+rejected))
    return {'enabled':True,'imported':created,'rejected_metadata_rows':rejected,'execution_authorized':False}


def embed(row: dict) -> dict:
    return {
        'title': 'Elric · Approval needed',
        'description': 'An exact handoff is ready for your decision.',
        'url': 'https://questlog.casual-heroes.com' + reverse(
            'alfador_web_handoff_review', kwargs={'identity': row['id']}
        ),
        'color': 0xFEE75C,
        'footer': 'Open Elric to review the action and target.',
        'fields': [],
        'allowed_mentions': {'parse': []},
        'message_key': 'handoff-review:' + row['id'],
    }


def send_discord(url,payload):
    from app.questlog_web.lfg_delivery import validate_community_webhook_url
    import requests
    if not validate_community_webhook_url(url,'discord'):return False
    value={key:payload[key] for key in ('title','description','url','color','fields')}
    value['footer']={'text':payload['footer']}
    try:
        with requests.Session() as client:
            client.trust_env=False
            # Never log URL/response/exception; no redirects or retries on uncertain receipts.
            response=client.post(url,json={'embeds':[value],'allowed_mentions':{'parse':[]}},
                timeout=(3,5),allow_redirects=False,stream=True)
            try:return 200<=response.status_code<300
            finally:response.close()
    except requests.RequestException:return False


def notices():
    from app.questlog_web.lfg_delivery import read_webhook_secret
    from questlog_dispatcher import state
    from . import execution
    sent=0
    for _ in range(5):
        now=int(time.time());lease=str(uuid4());url=None
        with session() as db:
            cfg=db.query(WebFluxerWebhookConfig).filter_by(event_type='handoff_review',is_enabled=True).first()
            if not cfg:return {'notices':sent,'configured':False}
            if not cfg.channel_id and not cfg.discord_webhook_url:return {'notices':sent,'configured':False}
            dispatcher = state.latest(db, 'dispatcher_policy', state.SEED, required=False)
            if not dispatcher or not dispatcher['enabled']:
                return {'notices': sent, 'configured': True}
            state.lock(db)
            dispatcher = state.policy(db)
            if not dispatcher['enabled'] or not s.authorized(db, dispatcher['owner_id'])['enabled']:
                return {'notices': sent, 'configured': True}
            actionable = {item['id']: item['revision'] for item in
                          execution.pending_owner_reviews(db, owner=dispatcher['owner_id'], since=now-86400)}
            if not actionable:
                return {'notices': sent, 'configured': True}
            rows=db.execute(select(s.reviews).where(s.reviews.c.id.in_(actionable),
                s.reviews.c.status.in_(['pending_review','ready']),
                s.reviews.c.created_at>=now-86400,s.reviews.c.notice_attempts<5,
                (s.reviews.c.notice_until.is_(None))|(s.reviews.c.notice_until<now)).order_by(s.reviews.c.created_at).limit(50)
                .with_for_update()).mappings().all()
            row=next((dict(row) for row in rows if row['revision']==actionable[row['id']] and (
                (cfg.channel_id and not row['fluxer_notified'])
                or (cfg.discord_webhook_url and not row['discord_notified']))),None)
            if row is None:return {'notices':sent,'configured':True}
            payload=embed(row)
            changes={'notice_attempts':row['notice_attempts']+1,'notice_until':now+90,'notice_lease':lease}
            if cfg.channel_id and not row['fluxer_notified']:
                db.execute(text('INSERT INTO fluxer_pending_broadcasts (guild_id,channel_id,payload,created_at) VALUES (:guild,:channel,:payload,:created)'),
                    {'guild':int(cfg.guild_id),'channel':int(cfg.channel_id),'payload':json.dumps(payload),'created':now})
                changes['fluxer_notified']=True;sent+=1
            if cfg.discord_webhook_url and not row['discord_notified']:url=read_webhook_secret(cfg.discord_webhook_url)
            db.execute(update(s.reviews).where(s.reviews.c.id==row['id']).values(**changes))
        if url:
            ok=send_discord(url,payload)
            with session() as db:
                db.execute(update(s.reviews).where(s.reviews.c.id==row['id'],s.reviews.c.notice_lease==lease).values(discord_notified=ok))
            sent+=int(ok)
    return {'notices':sent,'configured':True}
