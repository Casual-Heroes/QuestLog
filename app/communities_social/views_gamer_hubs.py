"""Gamer Hubs directory, creation, and listings."""

import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.urls import reverse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django_ratelimit.core import is_ratelimited
from sqlalchemy.exc import SQLAlchemyError

from app.public_errors import PublicInputError
from app.communities_social.gamer_hubs import (
    GamerHub, GamerHubSlug, HUB_LISTING_BLOCKED, KINDS, MAX_HUB_GAMES, assign_hub_slug, for_parent,
    hub_cards, hub_game_name,
    hub_games_for_save, hub_table_available, hub_url_for, selected_igdb_game,
)
from app.db import get_db_session
from app.questlog_web.helpers import add_web_user_context, process_uploaded_image, safe_int, web_verified_required
from app.questlog_web.models import PlatformType, WebCommunity, WebCommunityEvent, WebCommunityMember

SHORT_INVITE_HOSTS = {'discord.gg', 'fluxer.gg', 'stt.gg', 'stoat.gg', 'rootapp.gg', 'root.gg'}
INVITE_PATH_HOSTS = {'discord.com', 'fluxer.app', 'stoat.chat', 'stoat.gg', 'rootapp.gg', 'root.gg'}
INVITE_CODE = r'[A-Za-z0-9_-]{2,100}'
PROFILE_LINKS = {'website_url': 'Website', 'twitch_url': 'Twitch', 'youtube_url': 'YouTube', 'twitter_url': 'Twitter/X'}
HUB_TAGS = (
    'Multi-game community', 'Casual', 'Competitive', 'PvE', 'PvP', 'Raiding', 'Social',
    'Content Creators', 'eSports', 'Beginners Welcome', 'Adults Only (18+)',
    'LGBTQ+ Friendly', 'Family Friendly', 'Active LFG', 'Regular Events',
)
GUILD_CHOICES = {
    'ffxiv': 'Final Fantasy XIV', 'wow': 'World of Warcraft', 'gw2': 'Guild Wars 2',
    'lost_ark': 'Lost Ark', 'bdo': 'Black Desert Online', 'swtor': 'SWTOR',
    'destiny2': 'Destiny 2', 'division2': 'The Division 2', 'helldivers2': 'Helldivers 2',
    'warframe': 'Warframe', 'dayz': 'DayZ', 'rust': 'Rust', 'ark': 'ARK: Survival Evolved',
    'sevendays': '7 Days to Die', 'palworld': 'Palworld', 'valheim': 'Valheim', 'other': 'Other',
}
_https_url = URLValidator(schemes=['https'])


def _game_catalog():
    from app.questlog_web.landing_context import build_landing_game_capabilities

    return build_landing_game_capabilities()


def _game_choices():
    return {key: capability.get('name') or capability.get('label') or capability.get('title') or key
            for key, capability in _game_catalog().items()}


def _invite(value):
    if not value:
        return None
    if len(value) > 500 or '\\' in value or any(c.isspace() or ord(c) < 33 for c in value):
        raise PublicInputError('Enter a valid HTTPS invite link.')
    try:
        url = urlsplit(value)
        host = (url.hostname or '').lower().removeprefix('www.')
        port = url.port
    except ValueError:
        raise PublicInputError('Enter a valid HTTPS invite link.') from None
    short_link = host in SHORT_INVITE_HOSTS and re.fullmatch(r'/' + INVITE_CODE + r'/?', url.path)
    invite_path = host in INVITE_PATH_HOSTS and re.fullmatch(r'/invite/' + INVITE_CODE + r'/?', url.path)
    if (url.scheme != 'https' or url.username is not None or url.password is not None
            or port not in (None, 443) or url.query or url.fragment or not (short_link or invite_path)):
        raise PublicInputError('Enter a Discord, Fluxer, Stoat, or Root HTTPS invite link.')
    return value


def _additional_games(selections):
    if len(selections) >= MAX_HUB_GAMES:
        raise ValueError(f'Choose up to {MAX_HUB_GAMES} games including the main game.')
    return [(selection, selected_igdb_game(selection)['name']) for selection in selections]


def _profile(values, choices):
    from app.discovery_library.views_discovery import _validate_social_url, _validate_voice_link

    description = values.get('description', '').strip()
    guild_name = values.get('guild_game_name', '').strip()
    if len(description) > 10000 or len(guild_name) > 200:
        raise ValueError('Keep the full description within 10,000 characters and the guild name within 200.')
    member_count = safe_int(values.get('member_count') or '0', default=None)
    if member_count is None or not 0 <= member_count <= 2147483647:
        raise ValueError('Enter a valid member count of zero or more.')
    tags = list(dict.fromkeys(choices.get('tags', [])))
    guild_games = list(dict.fromkeys(choices.get('guild_game', [])))
    if len(tags) > 8 or any(tag not in HUB_TAGS for tag in tags):
        raise ValueError('Choose up to eight tags from the list.')
    if any(game not in GUILD_CHOICES for game in guild_games):
        raise ValueError('Choose guild games from the list.')
    fields = dict(description=description or None, guild_game_name=guild_name or None,
                  member_count=member_count, tags=json.dumps(tags),
                  guild_game=json.dumps(guild_games) if guild_games else None,
                  allow_joins=values.get('allow_joins', 'yes') == 'yes')
    for key, label in PROFILE_LINKS.items():
        value = values.get(key, '').strip()
        validator = _validate_voice_link if key == 'website_url' else _validate_social_url
        if value:
            try:
                _https_url(value)
                if len(value) > 500 or not validator(value) or urlsplit(value).username is not None:
                    raise ValidationError('Invalid link')
            except (ValueError, ValidationError):
                raise ValueError(f'Enter a valid HTTPS link for {label}.') from None
        fields[key] = value or None
    return fields


def _create(db, owner, values, games, *, choices=None, icon=None):
    name = values.get('name', '').strip()
    game = values.get('game', '')
    selection = values.get('igdb_game', '')
    kind = values.get('kind') or 'hangout'
    about = values.get('about', '').strip()
    if not name or len(name) > 100 or len(about) > 500:
        raise ValueError('Enter a hub name of up to 100 characters and an About of up to 500 characters.')
    if kind not in KINDS:
        raise ValueError('Choose a hub type.')
    cover = banner = None
    if selection:
        result = selected_igdb_game(selection)
        game_name = result['name']
        names = {label.casefold(): key for key, label in games.items()}
        names['final fantasy xiv online'] = 'ffxiv'
        game = names.get(game_name.casefold(), f"igdb:{result['id']}")
        game_name = games.get(game, game_name)
        cover, banner = result['cover'], result['banner']
    elif game in games:
        game_name = games[game]
    else:
        raise ValueError('Choose a game from the search results.')
    invite = _invite(values.get('invite_url', '').strip())
    choices = choices or {}
    profile = _profile(values, choices)
    additional = _additional_games(choices.get('additional_game', []))
    parent_id = None
    supplied_parent = values.get('parent')
    if supplied_parent:
        parent = db.query(WebCommunity).filter_by(id=safe_int(supplied_parent, 0),
            owner_id=owner, is_active=True, is_banned=False).with_for_update().first()
        if not parent or db.get(GamerHub, parent.id):
            raise Http404
        parent_id = parent.community_group_id or parent.id
    now = int(time.time())
    row = WebCommunity(name=name, short_description=about or None, games=json.dumps([game_name]),
                       icon_url=cover, banner_url=banner,
                       platform=PlatformType.OTHER, owner_id=owner, invite_url=invite,
                       allow_discovery=False, is_active=True, network_status='none',
                       created_at=now, updated_at=now, **profile)
    row.games = json.dumps(hub_games_for_save(row, [name for _, name in additional]))
    db.add(row)
    db.flush()
    db.add(GamerHub(community_id=row.id, parent_id=parent_id, game=game, kind=kind))
    db.add(WebCommunityMember(user_id=owner, community_id=row.id, role='owner', joined_at=now))
    db.flush()
    assign_hub_slug(db, row.id, name)
    if icon is not None:
        upload = process_uploaded_image(icon, dest_subdir='community_icons',
                                        max_size_bytes=2 * 1024 * 1024, max_gif_size=2 * 1024 * 1024)
        row.icon_url = upload['image_url']
    return row.id


def _game_banner(key, catalog):
    if key == 'ffxiv':
        return static('ffxiv/art/loading-10.webp')
    return catalog.get(key, {}).get('banner_url')


def _labels(cards):
    catalog = _game_catalog()
    for card in cards:
        game = catalog.get(card['game'], {})
        card['game_name'] = card['game_name'] or game.get('name') or game.get('title') or card['game']
        card['cover'] = card['cover'] or game.get('cover_url')
        card['banner'] = card['banner'] or _game_banner(card['game'], catalog)
    return cards


def read_hubs(**kwargs):
    try:
        with get_db_session() as db:
            return _labels(hub_cards(db, **kwargs))
    except SQLAlchemyError:
        return []


@require_GET
@add_web_user_context
def directory(request):
    game = request.GET.get('game', '')
    search = request.GET.get('q', '').strip()[:100]
    games = _game_choices()
    if game and game not in games and not re.fullmatch(r'igdb:[1-9][0-9]{0,15}', game):
        raise Http404
    viewer = request.web_user
    public_hubs = read_hubs(game=game or None, name=search)
    for hub in public_hubs:
        games.setdefault(hub['game'], hub['game_name'])
    if game.startswith('igdb:'):
        games.setdefault(game, 'Selected game')
    return render(request, 'questlog_web/gamer_hubs.html', {
        'web_user': viewer, 'active_page': 'gamer_hubs', 'games': games, 'selected_game': game,
        'search': search, 'public_hubs': public_hubs,
        'my_hubs': read_hubs(user_id=viewer.id, game=game or None, include_public=False) if viewer else [],
    })


@web_verified_required
@require_http_methods(['GET', 'POST'])
@add_web_user_context
def create(request):
    games = _game_choices()
    values = request.POST if request.method == 'POST' else request.GET
    choices = {key: values.getlist(key) for key in ('tags', 'guild_game', 'additional_game')}
    parent_id = values.get('parent', '')
    parent_name = ''
    error = ''
    with get_db_session() as db:
        if not hub_table_available(db):
            return HttpResponse('Player Hub creation is temporarily unavailable.', status=503)
        if parent_id:
            parent = db.query(WebCommunity).filter_by(id=safe_int(parent_id, 0),
                owner_id=request.web_user.id, is_active=True, is_banned=False).first()
            if not parent or db.get(GamerHub, parent.id):
                raise Http404
            parent_name = parent.name
        if request.method == 'POST':
            try:
                icon = request.FILES.get('icon')
                if icon is not None and is_ratelimited(
                    request, group='player-hub-create-icon', key='ip', rate='10/h', method='POST', increment=True,
                ):
                    return HttpResponse('Too many hub icon uploads. Try again later.', status=429)
                hub_id = _create(db, request.web_user.id, values, games, choices=choices,
                                 icon=icon)
                return redirect(hub_url_for(db, hub_id))
            except ValueError as exc:
                db.rollback()
                error = str(exc)
    selected_game = None
    if values.get('igdb_game'):
        try:
            selected_game = selected_igdb_game(values['igdb_game'])
        except ValueError:
            pass
    additional_games = []
    for selection in choices['additional_game'][:MAX_HUB_GAMES - 1]:
        try:
            additional_games.extend(_additional_games([selection]))
        except ValueError:
            continue
    return render(request, 'questlog_web/gamer_hub_create.html', {
        'web_user': request.web_user, 'active_page': 'gamer_hubs', 'games': games, 'kinds': KINDS,
        'values': values, 'selected_game': selected_game, 'parent_id': parent_id, 'parent_name': parent_name, 'error': error,
        'profile_links': [(key, label, values.get(key, '')) for key, label in PROFILE_LINKS.items()],
        'guild_choices': GUILD_CHOICES, 'hub_tags': HUB_TAGS, 'choices': choices,
        'additional_games': additional_games, 'max_hub_games': MAX_HUB_GAMES,
    }, status=400 if error else 200)


@require_GET
@add_web_user_context
def detail(request, hub_id=None, slug=None, *, kind=None, item_id=None):
    with get_db_session() as db:
        if not hub_table_available(db):
            raise Http404
        entry = db.query(GamerHubSlug).filter_by(slug=slug).first() if slug else db.get(GamerHubSlug, hub_id)
        if slug and not entry:
            raise Http404
        hub_id = entry.community_id if entry else hub_id
        hub = db.get(GamerHub, hub_id)
        row = db.query(WebCommunity).filter_by(id=hub_id, is_active=True, is_banned=False).first() if hub else None
        if row is None:
            raise Http404
        if slug is None and entry:
            target = reverse('gamer_hub_named_detail', kwargs={'slug': entry.slug}, query=request.GET)
            if kind:
                target = reverse(f'named_hub_share_{kind}', kwargs={'slug': entry.slug, 'item_id': item_id})
            return redirect(target, permanent=True)
        parent = None
        if hub.parent_id is not None:
            parent = db.query(WebCommunity).filter(
                (WebCommunity.id == hub.parent_id) | (WebCommunity.community_group_id == hub.parent_id),
                WebCommunity.is_active.is_(True), WebCommunity.is_banned.is_(False),
            ).order_by(WebCommunity.is_primary.desc(), WebCommunity.id).first()
        is_owner = bool(request.web_user and request.web_user.id == row.owner_id)
        try:
            invite = _invite(row.invite_url) if row.allow_joins or is_owner else None
        except ValueError:
            invite = None
        context = {
            'web_user': request.web_user, 'active_page': 'gamer_hubs', 'community_id': row.id,
            'community_slug': '', 'is_gamer_hub': True, 'hub_name': row.name,
            'hub_game': hub_game_name(row, hub.game) or _game_choices().get(hub.game, hub.game),
            'hub_game_key': hub.game, 'hub_kind': KINDS[hub.kind],
            'hub_owner': is_owner,
            'hub_listed': row.allow_discovery,
            'hub_listing_blocked': row.network_status in HUB_LISTING_BLOCKED,
            'hub_banner': row.banner_url or _game_banner(hub.game, _game_catalog()),
            'hub_invite': invite,
            'parent_id': parent.id if parent else None,
            'parent_name': parent.name if parent else None,
        }
        if kind:
            from app.communities_social.share_paths import preview
            base = reverse('gamer_hub_named_detail', kwargs={'slug': slug}) if slug else reverse('gamer_hub_detail', kwargs={'hub_id': hub_id})
            context['share_card'] = preview(db, row, request.web_user, base, kind, item_id)
    return render(request, 'questlog_web/community_detail.html', context)


@web_verified_required
@require_POST
def submit_discovery(request, hub_id):
    with get_db_session() as db:
        hub = db.get(GamerHub, hub_id) if hub_table_available(db) else None
        row = db.query(WebCommunity).filter_by(id=hub_id, owner_id=request.web_user.id,
            is_active=True, is_banned=False).with_for_update().first() if hub else None
        if row is None:
            raise Http404
        if row.network_status in HUB_LISTING_BLOCKED:
            return HttpResponseForbidden('A moderator has hidden this Player Hub.')
        row.allow_discovery = True
        if row.network_status == 'pending':
            row.network_status = 'none'
        row.updated_at = int(time.time())
        return redirect(hub_url_for(db, hub_id))


def parent_hub_context(db, parent, viewer):
    """Display the viewer's hubs and feature events from published hubs."""
    hubs = _labels(for_parent(db, parent, viewer_id=viewer.id if viewer else None))
    public_hubs = {hub['id']: hub for hub in for_parent(db, parent)}
    events = []
    if public_hubs:
        upcoming = db.query(WebCommunityEvent).filter(
            WebCommunityEvent.community_id.in_(public_hubs),
            WebCommunityEvent.is_cancelled.is_(False),
            WebCommunityEvent.starts_at >= int(time.time()),
        ).order_by(WebCommunityEvent.starts_at, WebCommunityEvent.id).limit(5)
        events = [
            {'id': event.id, 'hub_id': event.community_id, 'hub_name': public_hubs[event.community_id]['name'],
             'url': public_hubs[event.community_id]['url'],
             'name': event.title, 'starts_at': datetime.fromtimestamp(event.starts_at, timezone.utc)}
            for event in upcoming
        ]
    return {'gamer_hubs': hubs, 'gamer_hub_events': events}
