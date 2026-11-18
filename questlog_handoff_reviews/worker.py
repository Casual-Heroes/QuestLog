"""Fixed metadata intake and opt-in private alerts. No artifact access/extraction/execution."""
import json
import time
from uuid import uuid4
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


def embed(row,details=None):
    result={'title':'New handoff needs your review','description':row['path'].rsplit('/',1)[-1],
        'url':'https://questlog.casual-heroes.com/admin/?tab=handoff-reviews&handoff='+row['id'],
        'color':0xFEE75C,'footer':'Approval only in QuestLog Admin; no automatic execution',
        'fields':[{'name':'SHA-256','value':row['sha256']},{'name':'Source','value':'Server B watcher (SSH transport)'}],
        'allowed_mentions':{'parse':[]},'message_key':'handoff-review:'+row['id']}
    if details:
        def plain(value,limit):
            value=str(value or '')[:limit].replace('@','@\u200b').replace('`',"'").replace('https://','https:/ /').replace('http://','http:/ /')
            for symbol in ('[',']','(',')','*','_','~','|','>'):value=value.replace(symbol,'\\'+symbol)
            return value
        description=details.get('description') or {}
        result['title']=plain(description.get('title') or details.get('document_title') or result['title'],200)
        result['description']=plain(description.get('summary') or result['description'],500)
        result['fields'].extend([{'name':'From (declared)','value':plain(description.get('publisher') or details.get('declared_publisher') or 'Not supplied',100)},
            {'name':'Purpose','value':'Evidence / no installation requested' if details['kind'] in ('receipt','report','documentation') else 'Review action and missing details in Admin'}])
    return result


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
    sent=0
    for _ in range(5):
        now=int(time.time());lease=str(uuid4());url=None
        with session() as db:
            cfg=db.query(WebFluxerWebhookConfig).filter_by(event_type='handoff_review',is_enabled=True).first()
            if not cfg:return {'notices':sent,'configured':False}
            if not cfg.channel_id and not cfg.discord_webhook_url:return {'notices':sent,'configured':False}
            rows=db.execute(select(s.reviews).where(s.reviews.c.status.in_(['pending_review','ready']),
                s.reviews.c.created_at>=now-86400,s.reviews.c.notice_attempts<5,
                (s.reviews.c.notice_until.is_(None))|(s.reviews.c.notice_until<now)).order_by(s.reviews.c.created_at).limit(50)
                .with_for_update()).mappings().all()
            row=next((dict(row) for row in rows if (cfg.channel_id and not row['fluxer_notified'])
                or (cfg.discord_webhook_url and not row['discord_notified'])),None)
            if row is None:return {'notices':sent,'configured':True}
            from . import context
            details=context.latest(db,[row['id']]).get(row['id']) if context.enabled(db) else None
            payload=embed(row,details)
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
