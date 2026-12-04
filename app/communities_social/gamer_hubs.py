"""Game-specific QuestLog spaces backed by existing community records."""

import json

from django.core import signing
from django.urls import reverse
from django.utils.text import slugify
from sqlalchemy import Column, ForeignKey, Integer, String, case, func, inspect, or_
from sqlalchemy.exc import IntegrityError

from app.public_errors import PublicInputError
from app.questlog_web.models import Base, WebCommunity, WebCommunityMember


IGDB_SELECTION_SALT = "questlog.gamer-hub.igdb"
IGDB_SELECTION_MAX_AGE = 3600
MAX_HUB_GAMES = 20
HUB_LISTING_BLOCKED = ('denied', 'banned')


def igdb_choice(game):
    """Publish server-signed identity and art for an IGDB search result."""
    from app.questlog_web.game_artwork import normalize_game_artwork_url

    if not isinstance(game.id, int) or game.id <= 0 or not game.name:
        return None
    cover = normalize_game_artwork_url(game.cover_url)
    banner = normalize_game_artwork_url(game.banner_url, landscape=True)
    selection = signing.dumps({
        "id": game.id,
        "name": game.name,
        "cover": cover,
        "banner": banner,
    }, salt=IGDB_SELECTION_SALT)
    return {"name": game.name, "cover_url": cover, "release_year": game.release_year,
            "selection": selection}


def selected_igdb_game(selection):
    if not selection or len(selection) > 2500:
        raise ValueError("Choose a game from the search results.")
    try:
        return signing.loads(selection, salt=IGDB_SELECTION_SALT, max_age=IGDB_SELECTION_MAX_AGE)
    except signing.BadSignature:
        raise ValueError("Search again to refresh your game selection.") from None


def primary_hub_game(row):
    """The first stored game was selected when the hub was created."""
    games = json.loads(row.games or "[]")
    return games[0] if isinstance(games, list) and games and isinstance(games[0], str) else None


def hub_game_name(row, key):
    return primary_hub_game(row) if key.startswith("igdb:") else None


def hub_games_for_save(community, submitted):
    primary = primary_hub_game(community)
    if not primary:
        raise PublicInputError('This Player Hub has no saved main game.')
    if not isinstance(submitted, list):
        raise PublicInputError('Choose games from the game picker.')
    games = [primary]
    seen = {primary.casefold()}
    for value in submitted:
        name = value.strip() if isinstance(value, str) else ''
        if name and name.casefold() not in seen:
            games.append(name)
            seen.add(name.casefold())
        if len(games) >= MAX_HUB_GAMES:
            break
    return games


class GamerHub(Base):
    __tablename__ = 'web_gamer_hubs'

    community_id = Column(Integer, ForeignKey('web_communities.id', ondelete='CASCADE'), primary_key=True)
    parent_id = Column(Integer, ForeignKey('web_communities.id', ondelete='SET NULL'), nullable=True, index=True)
    game = Column(String(80), nullable=False, index=True)
    kind = Column(String(24), nullable=False)


class GamerHubSlug(Base):
    __tablename__ = 'web_gamer_hub_slugs'

    community_id = Column(Integer, ForeignKey('web_gamer_hubs.community_id', ondelete='CASCADE'), primary_key=True)
    slug = Column(String(120), nullable=False, unique=True)


def assign_hub_slug(db, hub_id, name):
    """Allocate a stable slug with a unique constraint as the concurrency guard."""
    existing = db.get(GamerHubSlug, hub_id)
    if existing:
        return existing.slug
    base = slugify(name)[:100].strip('-_')
    if not base:
        base = 'hub'
    suffix = 0 if base != 'create' and not base.isdigit() else 1
    while True:
        slug = base if suffix == 0 else f'{base}-{hub_id}'
        if suffix > 1:
            slug = f'{slug}-{suffix}'
        try:
            with db.begin_nested():
                db.add(GamerHubSlug(community_id=hub_id, slug=slug))
                db.flush()
            return slug
        except IntegrityError:
            existing = db.query(GamerHubSlug).filter_by(community_id=hub_id).with_for_update().first()
            if existing:
                return existing.slug
            if not db.query(GamerHubSlug).filter_by(slug=slug).with_for_update().first():
                raise
            suffix += 1


def hub_public_url(hub_id, slug=None):
    if slug:
        return reverse('gamer_hub_named_detail', kwargs={'slug': slug})
    return reverse('gamer_hub_detail', kwargs={'hub_id': hub_id})


def hub_url_for(db, hub_id):
    entry = db.get(GamerHubSlug, hub_id)
    return hub_public_url(hub_id, entry.slug if entry else None)


KINDS = {
    'hangout': 'Hangout',
    'free-company': 'Free Company',
    'guild': 'Guild',
    'clan': 'Clan',
    'raid-team': 'Raid Team',
}


def hub_table_available(db):
    return inspect(db.connection()).has_table(GamerHub.__tablename__)


def hub_for(db, community):
    from app.questlog_web.models import PlatformType

    if (getattr(community, 'platform', None) == PlatformType.OTHER and not community.platform_id
            and hub_table_available(db)):
        return db.get(GamerHub, community.id)
    return None


def community_discovery_games(db, community):
    """Match a Gamer Hub only by its canonical game in game discovery."""
    try:
        games = json.loads(community.games or '[]')
    except (ValueError, TypeError):
        return []
    if not isinstance(games, list):
        return []
    return games[:1] if hub_for(db, community) else games


def community_game_match(db, game):
    community_match = WebCommunity.games.icontains(game, autoescape=True)
    if not hub_table_available(db):
        return community_match
    hub_ids = db.query(GamerHub.community_id)
    matching_hubs = db.query(GamerHub.community_id).filter(GamerHub.game == game)
    valid_games = case((func.json_valid(WebCommunity.games), WebCommunity.games), else_='[]')
    primary_game = func.lower(func.replace(func.json_extract(valid_games, '$[0]'), '"', ''))
    return or_(
        WebCommunity.id.in_(matching_hubs),
        WebCommunity.id.in_(hub_ids) & (primary_game == game),
        WebCommunity.id.not_in(hub_ids) & community_match,
    )


def hub_cards(db, *, user_id=None, game=None, name=None, parent_id=None, include_public=True, limit=24):
    """Return public cards and, when applicable, the viewer's own linked hubs."""
    if not hub_table_available(db):
        return []
    query = db.query(GamerHub, WebCommunity, GamerHubSlug.slug).join(
        WebCommunity, WebCommunity.id == GamerHub.community_id,
    ).outerjoin(GamerHubSlug, GamerHubSlug.community_id == GamerHub.community_id).filter(WebCommunity.is_active.is_(True), WebCommunity.is_banned.is_(False))
    access = []
    if include_public:
        access.append(WebCommunity.allow_discovery.is_(True)
                      & WebCommunity.network_status.notin_(HUB_LISTING_BLOCKED))
    if user_id is not None:
        access.extend((
            WebCommunity.owner_id == user_id,
            WebCommunity.id.in_(db.query(WebCommunityMember.community_id).filter_by(user_id=user_id)),
        ))
    if not access:
        return []
    query = query.filter(or_(*access))
    if game is not None:
        query = query.filter(GamerHub.game == game)
    if name:
        query = query.filter(WebCommunity.name.icontains(name, autoescape=True))
    if parent_id is not None:
        query = query.filter(GamerHub.parent_id == parent_id)
    return [
        {'id': row.id, 'name': row.name, 'description': row.short_description,
         'url': hub_public_url(row.id, slug), 'game': hub.game, 'game_name': hub_game_name(row, hub.game), 'cover': row.icon_url, 'kind': KINDS[hub.kind], 'banner': row.banner_url}
        for hub, row, slug in query.order_by(WebCommunity.name, WebCommunity.id).limit(limit)
    ]


def for_parent(db, community, *, viewer_id=None):
    group_id = community.community_group_id or community.id
    return hub_cards(db, user_id=viewer_id, parent_id=group_id)
