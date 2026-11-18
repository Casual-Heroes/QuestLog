"""Staff-only recent website activity from existing successful page visits.

No new presence tracking, session enumeration, IPs or browsing history output.
The five-minute window is an estimate of activity, not a connection count.
"""
import time
from django.core.cache import cache
from sqlalchemy import text
from app.db import get_db_session

WINDOW_SECONDS=300
REFRESH_SECONDS=30
LIST_LIMIT=50
CACHE_KEY='admin:recent-website-members:v1'
FILTER=(" FROM web_page_views v JOIN web_users u ON u.id=v.user_id "
    "WHERE v.created_at>=:since AND v.created_at<=:now "
    "AND COALESCE(u.is_banned,0)=0 AND COALESCE(u.is_disabled,0)=0 "
    "AND v.section!='interaction' AND v.path NOT LIKE '/interaction/%' ")


def snapshot():
    try:
        result=cache.get(CACHE_KEY)
    except Exception:
        result=None
    if result is not None:
        return result
    now=int(time.time());params={'since':now-WINDOW_SECONDS,'now':now}
    with get_db_session() as db:
        count=int(db.execute(text('SELECT COUNT(DISTINCT v.user_id)'+FILTER),params).scalar() or 0)
        rows=db.execute(text('SELECT u.id,u.username,u.display_name,MAX(v.created_at) AS last_seen'+FILTER+
            'GROUP BY u.id,u.username,u.display_name ORDER BY last_seen DESC,u.id ASC LIMIT :limit'),
            {**params,'limit':LIST_LIMIT}).mappings().all()
    result={'available':True,'active_members':count,'window_seconds':WINDOW_SECONDS,
        'observed_at':now,'refresh_seconds':REFRESH_SECONDS,
        'basis':'successful_signed_in_website_page_visits',
        'members':[{'id':int(row['id']),'username':row['username'],
            'display_name':row['display_name'] or row['username'],'last_seen':int(row['last_seen'])} for row in rows],
        'list_limit':LIST_LIMIT,'truncated':count>len(rows)}
    try:
        cache.set(CACHE_KEY,result,timeout=15)
    except Exception:
        pass  # Cache outage must not block the staff dashboard.
    return result
