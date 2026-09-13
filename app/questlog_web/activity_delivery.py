"""Destination adapters for canonical QuestLog activity.

Ledger writes and progression calculations must succeed independently of a
Discord/Fluxer/community destination. Adapters are best-effort consumers and
must never roll back the authoritative QuestLog award.
"""

import logging
import time

from sqlalchemy import text

from app.db import get_db_session
from .models import WebCommunity, WebUser


logger = logging.getLogger(__name__)


def deliver_xp_award_to_primary_community(user_id, xp_amount):
    """Best-effort delivery of an already-committed XP award."""
    if not xp_amount:
        return
    try:
        with get_db_session() as db:
            user = db.query(WebUser).filter_by(id=user_id).first()
            if not user or not user.primary_community_id:
                return

            community = db.query(WebCommunity).filter_by(
                id=user.primary_community_id,
                is_active=True,
                network_status='approved',
                site_xp_to_guild=True,
            ).first()
            if not community or not community.platform_id:
                return

            platform = (
                community.platform.value
                if hasattr(community.platform, 'value')
                else community.platform
            )
            if platform == 'fluxer' and user.fluxer_id:
                now = int(time.time())
                db.execute(text(
                    "INSERT INTO fluxer_member_xp "
                    "(guild_id, user_id, username, xp, level, message_count, "
                    "last_message_ts, first_seen, last_active) "
                    "VALUES (:gid, :uid, :uname, :xp, 1, 0, :now, :now, :now) "
                    "ON DUPLICATE KEY UPDATE xp = xp + :xp, last_active = :now"
                ), {
                    'gid': community.platform_id,
                    'uid': str(user.fluxer_id),
                    'uname': user.username,
                    'xp': xp_amount,
                    'now': now,
                })
                db.commit()
            elif platform == 'discord' and user.discord_id:
                db.execute(text(
                    "UPDATE guild_members SET xp = xp + :xp "
                    "WHERE guild_id = :gid AND user_id = :uid"
                ), {
                    'xp': xp_amount,
                    'gid': int(community.platform_id),
                    'uid': int(user.discord_id),
                })
                db.commit()
    except Exception as exc:
        logger.warning(
            'XP destination delivery failed for user %s: %s', user_id, exc
        )
