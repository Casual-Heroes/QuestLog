import logging
import re

from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from app.db import get_db_session
from app.questlog_web.helpers import add_web_user_context
from app.questlog_web.models import WebServerPoll, WebServerPollOption, WebServerPollVote


logger = logging.getLogger(__name__)


@add_web_user_context
def game_servers_ql(request):
    """Community-hosted game servers."""
    import asyncio
    from app.models import SiteActivityGame
    from app.views import fetch_instance_data

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    hosted_games = []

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

            amp_instance_names = [g.amp_instance_id for g in db_games if g.amp_instance_id]
            amp_data_map = {}
            if amp_instance_names:
                amp_results = loop.run_until_complete(asyncio.gather(
                    *(fetch_instance_data(name) for name in amp_instance_names),
                    return_exceptions=True
                ))
                amp_data_map = {g.get('id'): g for g in amp_results if isinstance(g, dict)}

            for db_game in db_games:
                game_dict = {
                    'id': db_game.game_key,
                    'name': db_game.display_name,
                    'description': db_game.description or '',
                    'steam_appid': db_game.steam_appid,
                    'steam_header_url': db_game.steam_header_url,
                    'custom_img': db_game.custom_img,
                    'steam_link': db_game.steam_link,
                    'discord_invite': db_game.discord_invite,
                    'link_label': db_game.link_label or 'View on Steam',
                    'online': '-',
                    'max': '-',
                    'live_now': False,
                }
                amp_data = amp_data_map.get(db_game.amp_instance_id)
                if amp_data:
                    game_dict.update({
                        'online': amp_data.get('online', '-'),
                        'max': amp_data.get('max', '-'),
                        'live_now': amp_data.get('live_now', False),
                        'ip': amp_data.get('ip', 'Unavailable'),
                        'connect_pw': amp_data.get('connect_pw', ''),
                        'status_label': amp_data.get('status_label', 'Unknown'),
                    })
                hosted_games.append(game_dict)
    except Exception as e:
        logger.error('game_servers_ql: failed to load servers: %s', e)

    # Fetch active server rotation poll
    active_poll = None
    try:
        with get_db_session() as db:
            poll = (
                db.query(WebServerPoll)
                .filter_by(is_active=True, is_ended=False)
                .first()
            )
            if poll:
                options = (
                    db.query(WebServerPollOption)
                    .filter_by(poll_id=poll.id)
                    .order_by(WebServerPollOption.sort_order, WebServerPollOption.id)
                    .all()
                )
                total_votes = sum(o.vote_count for o in options)
                user_vote_option_id = None
                if request.web_user:
                    uv = db.query(WebServerPollVote).filter_by(
                        poll_id=poll.id, user_id=request.web_user.id
                    ).first()
                    if uv:
                        user_vote_option_id = uv.option_id
                active_poll = {
                    'id': poll.id,
                    'title': poll.title,
                    'description': poll.description,
                    'show_results': poll.show_results_before_end,
                    'ends_at': poll.ends_at,
                    'total_votes': total_votes,
                    'user_vote_option_id': user_vote_option_id,
                    'options': [
                        {
                            'id': o.id,
                            'game_name': o.game_name,
                            'description': o.description,
                            'image_url': o.image_url,
                            'steam_appid': o.steam_appid,
                            'vote_count': o.vote_count,
                            'pct': round((o.vote_count / total_votes) * 100) if total_votes > 0 else 0,
                        }
                        for o in options
                    ],
                }
    except Exception as e:
        logger.error('game_servers_ql: failed to load poll: %s', e)

    context = {
        'web_user': request.web_user,
        'active_page': 'hosted_games',
        'games': hosted_games,
        'active_poll': active_poll,
    }
    return render(request, 'questlog_web/gameservers.html', context)


@require_http_methods(["GET"])
def api_gameservers_status(request):
    """Return live player counts and status for all game servers (polling endpoint)."""
    import asyncio
    from app.models import SiteActivityGame
    from app.views import fetch_instance_data
    from app.questlog_web.realm_status import palworld_rest_status

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    servers = []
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
            amp_names = [g.amp_instance_id for g in db_games if g.amp_instance_id]
            amp_data_map = {}
            if amp_names:
                results = loop.run_until_complete(asyncio.gather(
                    *(fetch_instance_data(n) for n in amp_names),
                    return_exceptions=True
                ))
                amp_data_map = {r.get('id'): r for r in results if isinstance(r, dict)}

            for db_game in db_games:
                amp = amp_data_map.get(db_game.amp_instance_id)
                identity = re.sub(
                    r'[^a-z0-9]', '',
                    f'{db_game.game_key or ""}{db_game.display_name or ""}{db_game.amp_instance_id or ""}'.lower(),
                )
                official_status = palworld_rest_status() if 'palworld' in identity or 'palpagos' in identity else None
                source = official_status or amp or {}
                servers.append({
                    'id': db_game.game_key,
                    'name': db_game.display_name,
                    'online': source.get('online') if source.get('online') is not None else '-',
                    'max': source.get('max') if source.get('max') is not None else '-',
                    'live_now': bool(
                        source.get('live_now', False)
                        or source.get('state') == 'online'
                    ),
                    'status_label': source.get('label') or source.get('status_label') or 'Unknown',
                    'source': source.get('source', 'amp' if amp else 'unavailable'),
                    'version': source.get('version') or '',
                    'uptime_seconds': source.get('uptime_seconds'),
                    'server_fps': source.get('server_fps'),
                })
    except Exception as e:
        logger.error('api_gameservers_status: %s', e)
        return JsonResponse({'error': 'failed'}, status=500)
    finally:
        loop.close()

    return JsonResponse({'servers': servers})


@require_http_methods(["GET"])
def api_gameservers_discover_strip(request):
    """Return only servers with show_on_discover_strip=True for the discover page pill bar."""
    import asyncio
    from app.models import SiteActivityGame
    from app.views import fetch_instance_data

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    servers = []
    try:
        with get_db_session() as db:
            db_games = (
                db.query(SiteActivityGame)
                .filter(
                    SiteActivityGame.is_active == True,
                    SiteActivityGame.show_on_discover_strip == True,
                    SiteActivityGame.game_type.in_(['amp', 'both']),
                )
                .order_by(SiteActivityGame.sort_order)
                .all()
            )
            amp_names = [g.amp_instance_id for g in db_games if g.amp_instance_id]
            amp_data_map = {}
            if amp_names:
                results = loop.run_until_complete(asyncio.gather(
                    *(fetch_instance_data(n) for n in amp_names),
                    return_exceptions=True
                ))
                amp_data_map = {r.get('id'): r for r in results if isinstance(r, dict)}

            for db_game in db_games:
                amp = amp_data_map.get(db_game.amp_instance_id)
                online = amp.get('online', '-') if amp else '-'
                servers.append({
                    'name': db_game.display_name,
                    'online': online if amp else None,
                    'max': amp.get('max', '-') if amp else None,
                    'live_now': bool(amp and amp.get('live_now', False)),
                    'has_amp': bool(db_game.amp_instance_id),
                })
    except Exception as e:
        logger.error('api_gameservers_discover_strip: %s', e)
    finally:
        loop.close()

    return JsonResponse({'servers': servers})
