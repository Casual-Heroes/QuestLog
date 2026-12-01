"""Bounded 180-day public idempotency receipt retention; no player data deletion."""
import json
import os
import time
from sqlalchemy import delete,select,and_,or_
from . import schema


def prune(db,now):
    if not schema.ready(db):return {'public_start_schema_present':False}
    rows=db.execute(select(schema.starts.c.grant_id,schema.starts.c.request_key).where(
        schema.starts.c.created_at<now-180*86400).order_by(schema.starts.c.created_at).limit(200).with_for_update()).all()
    if rows:db.execute(delete(schema.starts).where(or_(*[and_(schema.starts.c.grant_id==g,schema.starts.c.request_key==k) for g,k in rows])))
    return {'public_start_receipts_pruned':len(rows),'retention_days':180}


if __name__=='__main__':
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
    import django
    django.setup()
    from app.alfador_tracker.database import session
    with session() as db:print(json.dumps(prune(db,int(time.time()))))
