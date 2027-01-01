"""Public community permalinks. No network requests or viewer-specific metadata."""
import re
import time
from datetime import datetime, timezone

from django.http import Http404
from sqlalchemy import func, or_

from app.questlog_web.models import WebCommunity, WebCommunityEvent, WebCommunityPost, WebUser, WebUserBlock

ORIGIN = "https://questlog.casual-heroes.com"


def public_community(community: WebCommunity) -> bool:
    return bool(community.is_active and not community.is_banned and community.allow_discovery
                and community.network_status not in ("denied", "banned"))


def event_source(db, rows, community: WebCommunity, item_id: int) -> WebCommunity:
    """Keep the event page and its RSVP requests on the owning platform."""
    from app.discovery_library.views_discovery import _community_group_ids

    if not public_community(community) or not 0 < item_id <= 2147483647:
        raise Http404
    source = rows.join(WebCommunityEvent, WebCommunityEvent.community_id == WebCommunity.id).filter(
        WebCommunity.id.in_(_community_group_ids(db, community)), WebCommunityEvent.id == item_id,
    ).first()
    if not source or not public_community(source):
        raise Http404
    return source


def share_target(db, community, kind: str, item_id: int, viewer, *, discussion: bool = False):
    """Narrow an existing public source to one item before applying pagination."""
    from .views_social import _visible_community_feed_query

    if not 0 < item_id <= 2147483647 or not public_community(community):
        return None
    if kind == "posts":
        from app.discovery_library.views_discovery import _community_group_ids

        model = WebCommunityPost
        author = model.author_id
        query = _visible_community_feed_query(db).with_entities(model).filter(
            model.community_id.in_(_community_group_ids(db, community)), model.id == item_id,
        )
    elif kind == "events":
        model = WebCommunityEvent
        author = model.created_by
        query = db.query(model).join(WebUser, WebUser.id == author).filter(
            model.community_id == community.id, model.id == item_id,
            model.is_cancelled.is_(False),
            WebUser.is_hidden.is_(False), WebUser.is_disabled.is_(False),
            WebUser.is_banned.is_(False), WebUser.allow_discovery.is_(True),
        )
        if not discussion:
            cutoff = int(time.time()) - 7200
            query = query.filter(or_(
                model.starts_at >= cutoff,
                model.starts_at + func.coalesce(model.duration_mins, 120) * 60 >= cutoff,
            ))
    else:
        return None
    if viewer:
        blocked = db.query(WebUserBlock).filter(or_(
            (WebUserBlock.blocker_id == viewer.id) & (WebUserBlock.blocked_id == author),
            (WebUserBlock.blocked_id == viewer.id) & (WebUserBlock.blocker_id == author),
        ))
        query = query.filter(~blocked.exists())
    item = query.first()
    if kind == "posts" and item:
        source = db.get(WebCommunity, item.community_id)
        if not source or not public_community(source):
            return None
        if item.event_id and not share_target(db, source, "events", item.event_id, viewer, discussion=True):
            return None
    return item


def include_focus(db, community, kind: str, request, items: list) -> None:
    value = request.GET.get("focus", "")
    if not re.fullmatch(r"[1-9][0-9]{0,9}", value):
        return
    item_id = int(value)
    if all(row.id != item_id for row in items):
        target = share_target(db, community, kind, item_id, request.web_user)
        if target:
            items.insert(0, target)


def preview(db, community, viewer, base: str, kind: str, item_id: int) -> dict:
    item = share_target(db, community, kind, item_id, viewer)
    if item is None:
        raise Http404
    if kind == "posts":
        if item.community_id != community.id:
            from app.questlog_web.views_pages import _community_public_url

            base = _community_public_url(db, db.get(WebCommunity, item.community_id))
        text = " ".join((item.content or "").split())
        title = (item.game_tag_name or text[:85] or "Wall post")
        description = text or "View this post on the community wall."
        image = item.media_url if item.media_type == "image" else None
    else:
        title = item.title
        start = datetime.fromtimestamp(item.starts_at, timezone.utc).strftime("%b %d, %Y at %H:%M UTC")
        description = f"{start} · {item.description or item.game_tag_name or 'Community event'}"
        image = None
    if not re.fullmatch(r"/media/uploads/(?:[\w-]+/)*[\w-]+\.(?:png|jpe?g|webp|gif)", image or "", re.I):
        image = None
    return {
        "url": f"{ORIGIN}{base}{kind}/{item.id}/",
        "title": f"{title} · {community.name}",
        "description": " ".join(description.split())[:250],
        "image": ORIGIN + (image or "/static/img/siteassets/ql-logo.png"),
        "alt": "Community post image" if image else "QuestLog",
        "format": "summary_large_image" if image else "summary",
    }
