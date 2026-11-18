"""Metadata accompanies a primary handoff; it is not another install request."""
from sqlalchemy import and_,select
from . import store as s

SUFFIXES=('.review.json','.intent.json','.handoff.json','.sha256')

def parent(path):
    if not isinstance(path,str):return None
    original=path
    for _ in range(4):
        suffix=next((part for part in SUFFIXES if path.endswith(part)),None)
        if suffix is None:break
        path=path[:-len(suffix)]
    return path if path and path!=original else None

def visible():
    return and_(s.reviews.c.status!='receipt_recorded',*[~s.reviews.c.path.endswith(suffix) for suffix in SUFFIXES])

def attach(db,rows):
    candidates=[row['path']+suffix for row in rows for suffix in SUFFIXES]
    metadata=db.execute(select(s.reviews.c.id,s.reviews.c.path,s.reviews.c.sha256,s.reviews.c.status)
        .where(s.reviews.c.path.in_(candidates)).limit(1000)).mappings().all() if candidates else []
    for row in rows:
        row['supporting_metadata']=[dict(item) for item in metadata if parent(item['path'])==row['path']]
    return rows
