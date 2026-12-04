"""Directory for linked FFXIV characters with QuestLog profile discovery enabled."""

from sqlalchemy import case, func, or_

from app.ffxiv.models import WebFfxivCharacter
from app.questlog_web.models import WebUser, WebUserBlock

PAGE_SIZE = 18


def _discoverable_characters(db, viewer):
    query = db.query(WebFfxivCharacter).join(WebUser, WebUser.id == WebFfxivCharacter.user_id).filter(
        WebFfxivCharacter.is_primary.is_(True),
        WebUser.allow_discovery.is_(True),
        WebUser.is_hidden.is_(False),
        WebUser.is_banned.is_(False),
        WebUser.is_disabled.is_(False),
    )
    if viewer:
        blocked = db.query(case(
            (WebUserBlock.blocker_id == viewer.id, WebUserBlock.blocked_id),
            else_=WebUserBlock.blocker_id,
        )).filter(or_(WebUserBlock.blocked_id == viewer.id, WebUserBlock.blocker_id == viewer.id))
        query = query.filter(~WebFfxivCharacter.user_id.in_(blocked))
    return query


def directory_page(db, viewer, *, world, free_company, page):
    """Return each discoverable primary character once without exposing QuestLog identities."""
    query = _discoverable_characters(db, viewer).with_entities(
        WebFfxivCharacter.lodestone_id, func.min(WebFfxivCharacter.id).label('character_id'),
    )
    if world:
        query = query.filter(func.lower(WebFfxivCharacter.world) == world.casefold())
    if free_company:
        query = query.filter(WebFfxivCharacter.free_company.icontains(free_company, autoescape=True))
    unique = query.group_by(WebFfxivCharacter.lodestone_id).subquery()
    count = db.query(func.count()).select_from(unique).scalar()
    pages = max(1, (count + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    rows = db.query(WebFfxivCharacter).join(
        unique, unique.c.character_id == WebFfxivCharacter.id,
    ).order_by(WebFfxivCharacter.character_name, WebFfxivCharacter.id).offset(
        (page - 1) * PAGE_SIZE,
    ).limit(PAGE_SIZE).all()
    return [{
        'id': row.lodestone_id, 'name': row.character_name, 'world': row.world,
        'datacenter': row.datacenter, 'avatar': row.avatar_url, 'free_company': row.free_company,
    } for row in rows], page, pages


def search_directory(db, viewer, query, *, limit):
    """Search names and FCs using the linked-character directory's access rules."""
    chars = _discoverable_characters(db, viewer).filter(or_(
        WebFfxivCharacter.sync_status.is_(None), WebFfxivCharacter.sync_status != 'private',
    ))
    matched_ids = chars.filter(WebFfxivCharacter.character_name.icontains(query, autoescape=True)).with_entities(
        func.min(WebFfxivCharacter.id).label('character_id'),
    ).group_by(WebFfxivCharacter.lodestone_id).subquery()
    people = db.query(
        WebFfxivCharacter.lodestone_id, WebFfxivCharacter.character_name, WebFfxivCharacter.world,
    ).join(matched_ids, matched_ids.c.character_id == WebFfxivCharacter.id).order_by(
        case((func.lower(WebFfxivCharacter.character_name) == query.casefold(), 0), else_=1),
        WebFfxivCharacter.character_name, WebFfxivCharacter.id,
    ).limit(limit).all()
    companies = chars.filter(WebFfxivCharacter.free_company.icontains(query, autoescape=True)).with_entities(
        WebFfxivCharacter.free_company, WebFfxivCharacter.world,
    ).distinct().order_by(
        case((func.lower(WebFfxivCharacter.free_company) == query.casefold(), 0), else_=1),
        WebFfxivCharacter.free_company, WebFfxivCharacter.world,
    ).limit(limit).all()
    return people, companies
