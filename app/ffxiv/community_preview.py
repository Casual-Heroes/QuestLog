"""Read-only FFXIV community previews built on the network feed and LFG roster."""

import logging
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from django.urls import reverse
from sqlalchemy import func, or_
from sqlalchemy.exc import SQLAlchemyError

from app.communities_social.views_social import public_game_post_preview
from app.db import get_db_session
from app.lfg.lfg_schema import FFXIV_GAME_NAMES, load_group_schema_snapshots
from app.lfg.lfg_service import list_forming_groups
from app.questlog_web.models import WebLFGMember, WebUserBlock

logger = logging.getLogger(__name__)

_GAME = 'Final Fantasy XIV Online'
_ROLE_LABELS = (
    ('tank', 'Tank', 'tanks_needed'), ('healer', 'Healer', 'healers_needed'),
    ('dps', 'DPS', 'dps_needed'), ('support', 'Support', 'support_needed'),
)


def blocked_player_ids(db, viewer):
    if not viewer:
        return set()
    return {
        blocked if blocker == viewer.id else blocker
        for blocker, blocked in db.query(WebUserBlock.blocker_id, WebUserBlock.blocked_id).filter(
            or_(WebUserBlock.blocker_id == viewer.id, WebUserBlock.blocked_id == viewer.id),
        )
    }


def _group_cards(db, groups):
    if not groups:
        return []
    group_ids = [group.id for group in groups]
    filled = {
        (group_id, role): count
        for group_id, role, count in db.query(
            WebLFGMember.group_id, WebLFGMember.role, func.count(),
        ).filter(
            WebLFGMember.group_id.in_(group_ids), WebLFGMember.status == 'joined',
        ).group_by(WebLFGMember.group_id, WebLFGMember.role)
    }
    snapshots = load_group_schema_snapshots(db, group_ids)
    cards = []
    for group in groups:
        cards.append({
            'title': group.title,
            'scheduled': datetime.fromtimestamp(group.scheduled_time, timezone.utc) if group.scheduled_time else None,
            'activity': (snapshots.get(group.id, {}).get('group_values') or {}).get('activity'),
            'openings': group.group_size - group.current_size,
            'roles': [
                {'label': label, 'count': count}
                for role, label, quota in _ROLE_LABELS
                if group.use_roles
                and (count := (getattr(group, quota) or 0)
                     - filled.get((group.id, role), 0)) > 0
            ],
            'url': reverse('questlog_web_lfg_detail_token', args=[group.share_token]) if group.share_token
            else reverse('questlog_web_lfg_detail', args=[group.id]),
        })
    return cards


def build_community_preview(viewer, *, limit):
    preview = {
        'groups_url': reverse('questlog_web_lfg_browse') + '?' + urlencode({'game': _GAME}),
        'posts_url': reverse('questlog_web_feed') + '?' + urlencode([('game', name) for name in FFXIV_GAME_NAMES]),
    }
    try:
        with get_db_session() as db:
            blocked_ids = blocked_player_ids(db, viewer)
            groups = list_forming_groups(
                db, game_names=FFXIV_GAME_NAMES, blocked_ids=blocked_ids, now=int(time.time()), limit=limit,
            )
            preview['groups'] = _group_cards(db, groups)
            preview['posts'] = public_game_post_preview(
                db, game_names=FFXIV_GAME_NAMES, viewer=viewer, blocked_ids=blocked_ids,
                limit=limit,
            )
    except SQLAlchemyError:
        logger.warning('FFXIV community preview could not be loaded', exc_info=True)
        preview['unavailable'] = True
    return preview
