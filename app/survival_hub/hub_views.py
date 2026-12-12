import logging
from urllib.parse import urlencode

from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie

from app.db import get_db_session
from app.questlog_web.helpers import add_web_user_context


logger = logging.getLogger(__name__)


# ============================================================================
# SURVIVAL HUB
# ============================================================================

@ensure_csrf_cookie
@add_web_user_context
def survival_hub(request):
    """Survival and hosted-games landing page.

    The hosted-game catalog is driven by the same SiteActivityGame records used
    by Hosted Games. Game-specific analytics live on each game's Realm page.
    """
    from app.models import SiteActivityGame
    from app.views import get_cached_instance_data

    hosted_games = []
    survival_activity_games = []
    try:
        with get_db_session() as db:
            db_games = (
                db.query(SiteActivityGame)
                .filter(
                    SiteActivityGame.is_active == True,
                    SiteActivityGame.display_on.in_(['hosted', 'both']),
                )
                .order_by(SiteActivityGame.sort_order)
                .all()
            )
            survival_activity_games = list(dict.fromkeys(
                game.display_name for game in db_games if game.display_name
            ))
            if 'Enshrouded' not in survival_activity_games:
                survival_activity_games.append('Enshrouded')

            # Never hold the initial HTML response open for AMP. Cached status
            # is enough for the first paint; the browser refreshes it after
            # load through the existing status endpoint.
            for game in db_games:
                if not game.amp_instance_id:
                    continue
                cached_status = get_cached_instance_data(game.amp_instance_id) or {}
                status_known = bool(cached_status)
                live_now = bool(cached_status.get('live_now', False))
                hosted_games.append({
                    'id': game.game_key,
                    'name': game.display_name,
                    'steam_appid': game.steam_appid,
                    'steam_header_url': game.steam_header_url,
                    'custom_img': game.custom_img,
                    'online': cached_status.get('online', '-'),
                    'max': cached_status.get('max', '-'),
                    'live_now': live_now,
                    'status_known': status_known,
                    'status_label': cached_status.get('status_label') or (
                        'Online' if live_now else 'Offline' if status_known
                        else 'Checking status'
                    ),
                })

    except Exception as e:
        logger.warning('survival_hub: hosted-game query failed: %s', e)
    return render(request, 'questlog_web/survival_hub.html', {
        'web_user': request.web_user,
        'active_page': 'survival_hub',
        'hosted_games': hosted_games,
        'activity_game_names': survival_activity_games,
        'activity_feed_url': '/feed/?' + urlencode(
            [('game', name) for name in survival_activity_games]
        ),
    })
