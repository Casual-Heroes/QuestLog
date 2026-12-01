"""Read-only Triple Triad registration from the owner's verified Tracker binding."""
import json
import time

from sqlalchemy import column, inspect, select, table

from app.ffxiv import collection_catalog
from . import companion_tracking, schema, service

DOMAIN = 'triple_triad_cards'
sessions = table('sl_collection_sessions', column('id'), column('user_id'), column('game'), column('is_archived'))


def catalog_cards():
    with collection_catalog.open_catalog() as catalog:
        return [
            {**collection_catalog.list_entry(row), 'stars': json.loads(row['payload']).get('stars')}
            for row in catalog.execute(
                "SELECT id, name, payload FROM collectibles WHERE category='cards' ORDER BY id"
            )
        ]


def linked_sources(db, owner, source_id=None):
    if not (inspect(db.connection()).has_table(schema.journeys.name) and companion_tracking.available(db)):
        return []
    sources = schema.journeys
    query = select(sources).join(sessions, sources.c.source_id == sessions.c.id).where(
        sources.c.owner_id == owner, sessions.c.user_id == owner, sessions.c.game == 'ffxiv',
        sessions.c.is_archived.is_distinct_from(2), sources.c.character_commitment.is_not(None),
        sources.c.grant_id.is_not(None),
    )
    if source_id is not None:
        query = query.where(sources.c.source_id == source_id)
    now = int(time.time())
    return [
        row for row in db.execute(query.order_by(sources.c.character_label, sources.c.source_id)).mappings()
        if service.source_authorized(db, row, now, also_required=(service.PLAY_PROGRESS_SCOPE,))
        and companion_tracking.approved(db, row, DOMAIN) is not None
    ]


def registered_ids(db, source):
    positives = companion_tracking.positives
    return set(db.execute(select(positives.c.record_id).filter_by(
        journey_id=source['id'], domain=DOMAIN, **companion_tracking.binding(source)
    )).scalars()) & companion_tracking.cards().keys()
