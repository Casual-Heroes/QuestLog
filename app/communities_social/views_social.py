# QuestLog Web - social features

import re
import json
import time
import random
import logging

from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit
from sqlalchemy import or_, func, text

from app.questlog_web.models import (
    WebUser, WebFollow, WebPost, WebPostEdit, WebPostImage, WebLike,
    WebComment, WebCommentLike, WebNotification, WebUserBlock,
    WebFoundGame, WebCreatorProfile,
    WebGiveaway, WebGiveawayEntry,
    WebLFGGroup, WebLFGMember, WebCommunity, WebCommunityMember,
    WebCommunityPost, WebCommunityPostImage, WebCommunityEvent,
    WebPlayTogetherRequest,
)
from app.db import get_db_session
from app.questlog_web.game_artwork import normalize_game_artwork_url
from app.questlog_web.fluxer_webhooks import (
    notify_new_post as _fluxer_new_post,
    notify_new_post_discord as _discord_new_post,
    notify_post_edit as _fluxer_post_edit,
    notify_post_edit_discord as _discord_post_edit,
    notify_post_delete as _fluxer_post_delete,
    notify_post_delete_discord as _discord_post_delete,
    notify_new_comment as _fluxer_new_comment,
    notify_new_comment_discord as _discord_new_comment,
)
from app.questlog_web.models import WebBroadcastUser
from app.questlog_web.helpers import (
    web_login_required, web_verified_required, add_web_user_context,
    check_banned, check_posting_timeout,
    is_blocked, create_notification,
    sanitize_text, parse_embed_url, reconstruct_embed_url, _is_valid_giphy_url,
    serialize_user_brief, serialize_post, award_hero_points, award_legacy, safe_int, EXCLUDED_USER_IDS,
    fetch_link_preview, generate_post_public_id,
    public_game_label,
)
from app.questlog_web.legacy_rewards import post_character_limit, post_image_limit
from app.questlog_web.content_moderation import reject_executable_markup

logger = logging.getLogger(__name__)

_FEED_PREFERENCE_FIELDS = (
    'feed_show_posts',
    'feed_show_lfg',
    'feed_show_community',
)
_LFG_FEED_WINDOW_SECONDS = 7 * 86400


def _active_lfg_feed_group_ids(db):
    cutoff = int(time.time()) - _LFG_FEED_WINDOW_SECONDS
    return db.query(WebLFGGroup.id).filter(
        WebLFGGroup.status.in_(['open', 'full', 'started']),
        func.coalesce(
            WebLFGGroup.feed_published_at,
            WebLFGGroup.created_at,
        ) >= cutoff,
    )


def _apply_lfg_feed_visibility(query, db, model):
    if model is WebPost:
        return query.filter(or_(
            WebPost.post_type != 'lfg_group',
            WebPost.lfg_group_id.in_(_active_lfg_feed_group_ids(db)),
        ))
    return query.filter(or_(
        model.lfg_group_id.is_(None),
        model.lfg_group_id.in_(_active_lfg_feed_group_ids(db)),
    ))


def _feed_preferences(user):
    """Return the durable feed-type preferences, defaulting safely to all on."""
    return {
        field: getattr(user, field, None) is not False
        for field in _FEED_PREFERENCE_FIELDS
    }


def _filter_regular_feed_query(query, preferences):
    """Apply the member-post/LFG split to a WebPost query."""
    show_posts = preferences['feed_show_posts']
    show_lfg = preferences['feed_show_lfg']
    if show_posts and show_lfg:
        return query
    if show_lfg:
        return query.filter(WebPost.post_type == 'lfg_group')
    if show_posts:
        return query.filter(WebPost.post_type != 'lfg_group')
    return query.filter(WebPost.id.is_(None))


def _chronological_post_order(posts):
    """Order regular and community posts as one newest-first feed."""
    return sorted(
        posts,
        key=lambda post: (
            post.created_at or 0,
            type(post).__name__,
            post.id,
        ),
        reverse=True,
    )


def _community_feed_slug(name):
    return re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')


def _community_feed_url(db, community):
    from app.communities_social.gamer_hubs import hub_for, hub_url_for

    if db is not None and hub_for(db, community):
        return hub_url_for(db, community.id)
    return f'/communities/{_community_feed_slug(community.name)}/'


def _community_feed_links(content):
    """Extract safe links from the full wall post, including links after its excerpt."""
    links = []
    for match in re.findall(r'https?://[^\s<>"\']+', content or ''):
        link = match.rstrip('.,;:!?)\]}')
        if link and link not in links:
            links.append(link[:1000])
    return links


def _community_feed_image_map(db, posts):
    post_ids = [post.id for post in posts]
    if not post_ids:
        return {}
    image_map = {}
    rows = db.query(WebCommunityPostImage).filter(
        WebCommunityPostImage.post_id.in_(post_ids),
    ).order_by(
        WebCommunityPostImage.post_id,
        WebCommunityPostImage.sort_order,
    ).all()
    for image in rows:
        image_map.setdefault(image.post_id, []).append({
            'id': image.id,
            'image_url': image.image_url,
            'thumbnail_url': image.thumbnail_url or image.image_url,
            'sort_order': image.sort_order or 0,
            'width': image.width,
            'height': image.height,
        })
    return image_map


def _serialize_community_feed_post(
    post, community, current_user_id=None, *, image_map=None,
    following_ids=None, lfg_group=None, db=None,
):
    """Adapt a canonical wall post for the shared feed card renderer."""
    links = _community_feed_links(post.content)
    embed_platform = None
    embed_id = None
    embed_url = None
    for link in links:
        embed_platform, embed_id = parse_embed_url(link)
        if embed_platform and embed_id:
            embed_url = reconstruct_embed_url(embed_platform, embed_id)
            break

    author_data = serialize_user_brief(post.author) if post.author else None
    if author_data:
        author_data['_following'] = bool(
            following_ids is not None
            and post.author_id in following_ids
        )

    images = list((image_map or {}).get(post.id, []))
    if post.media_type == 'image' and post.media_url and not images:
        images = [{
            'id': None,
            'image_url': post.media_url,
            'thumbnail_url': post.media_url,
            'sort_order': 0,
            'width': None,
            'height': None,
        }]

    community_url = _community_feed_url(db, community)
    wall_url = f'{community_url}#post-{post.id}'
    return {
        'id': f'community-{post.id}',
        'source_id': post.id,
        'source_type': 'community_wall',
        'public_id': None,
        'author': author_data,
        # A community-feed card is another view of the canonical wall post.
        # Preserve its complete Markdown and line structure exactly.
        'content': post.content or '',
        'excerpt_truncated': False,
        'post_type': post.media_type or 'text',
        'media_url': (
            post.media_url if post.media_type == 'gif' else embed_url
        ),
        'thumbnail_url': None,
        'embed_platform': embed_platform,
        'embed_id': embed_id,
        'external_links': links,
        'game_tag_id': None,
        'game_tag_name': public_game_label(post.game_tag_name),
        'game_tag_steam_id': post.game_tag_steam_id,
        'game_tag_cover_url': (
            'https://cdn.cloudflare.steamstatic.com/steam/apps/'
            f'{post.game_tag_steam_id}/library_600x900.jpg'
            if post.game_tag_steam_id else None
        ),
        'is_pinned': False,
        'edited_at': None,
        'edit_count': 0,
        'link_preview': None,
        'like_count': post.like_count or 0,
        'comment_count': post.reply_count or 0,
        'repost_count': 0,
        'created_at': post.created_at,
        'updated_at': post.updated_at,
        'images': images,
        'liked_by_me': False,
        'community': {
            'id': community.id,
            'name': community.name,
            'icon_url': community.icon_url or '',
            'url': community_url,
            'overview_url': community_url,
        },
        'wall_url': wall_url,
        'lfg_group': lfg_group,
    }


def _community_lfg_feed_map(db, posts, viewer=None):
    group_ids = {
        post.lfg_group_id for post in posts if post.lfg_group_id
    }
    if not group_ids:
        return {}
    from app.questlog_web.lfg_service import build_group_post_payload_map
    groups = db.query(WebLFGGroup).filter(WebLFGGroup.id.in_(group_ids)).all()
    return build_group_post_payload_map(db, groups, viewer=viewer)


def _regular_lfg_feed_map(db, posts, viewer=None):
    group_ids = {post.lfg_group_id for post in posts if post.lfg_group_id}
    if not group_ids:
        return {}
    from app.questlog_web.lfg_service import build_group_post_payload_map
    groups = db.query(WebLFGGroup).filter(WebLFGGroup.id.in_(group_ids)).all()
    return build_group_post_payload_map(db, groups, viewer=viewer)


def public_regular_feed_query(db, game_filters=()):
    """Share network post visibility between discovery feeds and game hubs."""
    # Always exclude posts from banned, disabled, hidden, or
    # non-discoverable authors. Keep this aligned with trending counts.
    hidden_ids = [u.id for u in db.query(WebUser.id).filter(
        (WebUser.is_banned == True) |
        (WebUser.is_disabled == True) |
        (WebUser.is_hidden == True) |
        (WebUser.allow_discovery == False)
    ).all()]
    query = db.query(WebPost).filter(
        WebPost.is_deleted == False,
        WebPost.is_hidden == False,
    )
    if hidden_ids:
        query = query.filter(~WebPost.author_id.in_(hidden_ids))
    if game_filters:
        query = query.filter(func.lower(WebPost.game_tag_name).in_(
            [name.casefold() for name in game_filters]
        ))
    return query


def _visible_community_feed_query(
    db, *, blocked_ids=None, author_ids=None, game_filters=None,
):
    """Canonical top-level wall posts safe to surface in public feeds."""
    query = db.query(WebCommunityPost, WebCommunity).join(
        WebCommunity,
        WebCommunity.id == WebCommunityPost.community_id,
    ).join(
        WebUser,
        WebUser.id == WebCommunityPost.author_id,
    ).filter(
        WebCommunityPost.is_deleted == False,
        WebCommunityPost.parent_id == None,
        WebCommunity.is_active == True,
        WebCommunity.is_banned == False,
        WebCommunity.allow_discovery == True,
        WebUser.is_banned == False,
        WebUser.is_disabled == False,
        WebUser.is_hidden == False,
        WebUser.allow_discovery == True,
    )
    query = _apply_lfg_feed_visibility(query, db, WebCommunityPost)
    if blocked_ids:
        query = query.filter(~WebCommunityPost.author_id.in_(blocked_ids))
    if author_ids is not None:
        query = query.filter(WebCommunityPost.author_id.in_(author_ids))
    if game_filters:
        query = query.filter(func.lower(WebCommunityPost.game_tag_name).in_(
            [name.casefold() for name in game_filters]
        ))
    return query


def public_game_post_preview(db, *, game_names, viewer, blocked_ids, limit):
    """Return short public feed cards backed by the original post permalinks."""
    preferences = _feed_preferences(viewer)
    regular = _filter_regular_feed_query(public_regular_feed_query(db, game_names), preferences)
    regular = regular.join(WebUser, WebUser.id == WebPost.author_id).filter(
        ~WebPost.post_type.in_(('member_joined', 'lfg_group')),
        WebPost.lfg_group_id.is_(None),
        WebPost.public_id.isnot(None),
        WebPost.public_id != '',
    )
    if blocked_ids:
        regular = regular.filter(~WebPost.author_id.in_(blocked_ids))
    rows = []
    for post, author in regular.add_entity(WebUser).order_by(
        WebPost.created_at.desc(), WebPost.id.desc(),
    ).limit(limit):
        rows.append({
            'author': author.display_name or author.username,
            'excerpt': post.content or '',
            'created_at': post.created_at,
            'url': reverse('questlog_web_post_detail', args=[post.public_id]),
        })

    if preferences['feed_show_community']:
        community_posts = _visible_community_feed_query(
            db, blocked_ids=blocked_ids, game_filters=game_names,
        )
        community_posts = community_posts.filter(WebCommunityPost.lfg_group_id.is_(None))
        for post, community in community_posts.order_by(
            WebCommunityPost.created_at.desc(), WebCommunityPost.id.desc(),
        ).limit(limit):
            rows.append({
                'author': community.name,
                'excerpt': post.content or '',
                'created_at': post.created_at,
                'url': f'{_community_feed_url(db, community)}#post-{post.id}',
            })

    return sorted(rows, key=lambda row: row['created_at'], reverse=True)[:limit]


# =============================================================================
# BLOCK API
# =============================================================================

@web_verified_required
@require_http_methods(["POST", "DELETE"])
@ratelimit(key='ip', rate='30/h', method='POST', block=True)
@ratelimit(key='ip', rate='30/h', method='DELETE', block=True)
def api_block(request, user_id):
    """POST: Block a user. DELETE: Unblock."""
    banned = check_banned(request)
    if banned:
        return banned

    if user_id == request.web_user.id:
        return JsonResponse({'error': 'Cannot block yourself'}, status=400)

    with get_db_session() as db:
        target = db.query(WebUser).filter_by(id=user_id).first()
        if not target:
            return JsonResponse({'error': 'User not found'}, status=404)

        if target.is_admin:
            return JsonResponse({'error': 'Cannot block administrators'}, status=403)

        if request.method == 'POST':
            existing = db.query(WebUserBlock).filter_by(
                blocker_id=request.web_user.id, blocked_id=user_id
            ).first()
            if existing:
                return JsonResponse({'success': True, 'is_blocked': True})

            block = WebUserBlock(
                blocker_id=request.web_user.id,
                blocked_id=user_id,
                created_at=int(time.time()),
            )
            db.add(block)

            # Remove any follow relationships in both directions
            follows_removed = 0
            follow1 = db.query(WebFollow).filter_by(
                follower_id=request.web_user.id, following_id=user_id
            ).first()
            if follow1:
                db.delete(follow1)
                follows_removed += 1
                me = db.query(WebUser).filter_by(id=request.web_user.id).first()
                if me and me.following_count > 0:
                    me.following_count -= 1
                if target.follower_count > 0:
                    target.follower_count -= 1

            follow2 = db.query(WebFollow).filter_by(
                follower_id=user_id, following_id=request.web_user.id
            ).first()
            if follow2:
                db.delete(follow2)
                follows_removed += 1
                me = db.query(WebUser).filter_by(id=request.web_user.id).first()
                if me and me.follower_count > 0:
                    me.follower_count -= 1
                if target.following_count > 0:
                    target.following_count -= 1

            db.commit()
            return JsonResponse({'success': True, 'is_blocked': True})

        else:  # DELETE
            block = db.query(WebUserBlock).filter_by(
                blocker_id=request.web_user.id, blocked_id=user_id
            ).first()
            if block:
                db.delete(block)
                db.commit()
            return JsonResponse({'success': True, 'is_blocked': False})


@web_login_required
def api_block_list(request):
    """GET: List users the current user has blocked."""
    with get_db_session() as db:
        blocks = db.query(WebUserBlock).filter_by(
            blocker_id=request.web_user.id
        ).order_by(WebUserBlock.created_at.desc()).all()

        blocked_ids = [b.blocked_id for b in blocks]
        users = {}
        if blocked_ids:
            for u in db.query(WebUser).filter(WebUser.id.in_(blocked_ids)).all():
                users[u.id] = u

        data = []
        for b in blocks:
            u = users.get(b.blocked_id)
            if u:
                d = serialize_user_brief(u)
                d['blocked_at'] = b.created_at
                data.append(d)

    return JsonResponse({'blocked_users': data})


# =============================================================================
# FOLLOW API
# =============================================================================

@web_verified_required
@require_http_methods(["POST", "DELETE"])
@ratelimit(key='ip', rate='60/h', method='POST', block=True)
@ratelimit(key='ip', rate='60/h', method='DELETE', block=True)
def api_follow(request, user_id):
    """POST: Follow a user. DELETE: Unfollow."""
    banned = check_banned(request)
    if banned:
        return banned

    if user_id == request.web_user.id:
        return JsonResponse({'error': 'Cannot follow yourself'}, status=400)

    with get_db_session() as db:
        target = db.query(WebUser).filter_by(id=user_id).with_for_update().first()
        if not target:
            return JsonResponse({'error': 'User not found'}, status=404)

        if is_blocked(db, request.web_user.id, user_id):
            return JsonResponse({'error': 'Cannot follow this user'}, status=403)

        if request.method == 'POST':
            existing = db.query(WebFollow).filter_by(
                follower_id=request.web_user.id, following_id=user_id
            ).first()
            if existing:
                is_mutual = db.query(WebFollow).filter_by(
                    follower_id=user_id, following_id=request.web_user.id
                ).first() is not None
                return JsonResponse({
                    'success': True, 'is_following': True, 'is_mutual': is_mutual
                })

            follow = WebFollow(
                follower_id=request.web_user.id,
                following_id=user_id,
                created_at=int(time.time()),
            )
            db.add(follow)

            me = db.query(WebUser).filter_by(id=request.web_user.id).with_for_update().first()
            if me:
                me.following_count = (me.following_count or 0) + 1
            target.follower_count = (target.follower_count or 0) + 1

            create_notification(
                db, user_id=user_id, actor_id=request.web_user.id,
                notification_type='follow', target_type='user',
                target_id=request.web_user.id,
                message=f'{request.web_user.display_name or request.web_user.username} followed you'
            )

            db.commit()

            award_hero_points(request.web_user.id, 'follow', ref_id=str(user_id))
            award_legacy(user_id, 'gained_follower', ref_id=str(request.web_user.id))

            is_mutual = db.query(WebFollow).filter_by(
                follower_id=user_id, following_id=request.web_user.id
            ).first() is not None
            return JsonResponse({
                'success': True, 'is_following': True, 'is_mutual': is_mutual
            })

        else:  # DELETE
            follow = db.query(WebFollow).filter_by(
                follower_id=request.web_user.id, following_id=user_id
            ).first()
            if follow:
                db.delete(follow)
                me = db.query(WebUser).filter_by(id=request.web_user.id).with_for_update().first()
                if me and me.following_count and me.following_count > 0:
                    me.following_count -= 1
                if target.follower_count and target.follower_count > 0:
                    target.follower_count -= 1
                db.commit()
            return JsonResponse({
                'success': True, 'is_following': False, 'is_mutual': False
            })


@ratelimit(key='ip', rate='60/m', block=True)
@add_web_user_context
def api_followers(request, user_id):
    """GET: List followers of a user. Paginated."""
    page = safe_int(request.GET.get('page', 1), default=1, min_val=1)
    per_page = safe_int(request.GET.get('per_page', 20), default=20, min_val=1, max_val=50)
    offset = (page - 1) * per_page

    with get_db_session() as db:
        blocked_ids = set()
        if request.web_user:
            blocks = db.query(WebUserBlock).filter(
                or_(
                    WebUserBlock.blocker_id == request.web_user.id,
                    WebUserBlock.blocked_id == request.web_user.id,
                )
            ).all()
            for b in blocks:
                blocked_ids.add(b.blocker_id if b.blocked_id == request.web_user.id else b.blocked_id)

        query = db.query(WebFollow).filter_by(following_id=user_id)
        if blocked_ids:
            query = query.filter(~WebFollow.follower_id.in_(blocked_ids))

        total = query.count()
        follows = query.order_by(WebFollow.created_at.desc()).offset(offset).limit(per_page).all()

        follower_ids = [f.follower_id for f in follows]
        users = {}
        if follower_ids:
            for u in db.query(WebUser).filter(
                WebUser.id.in_(follower_ids),
                WebUser.is_hidden == False,
            ).all():
                users[u.id] = u

        # Find which of these followers the viewer also follows back
        my_following = set()
        if request.web_user and follower_ids:
            my_follows = db.query(WebFollow.following_id).filter(
                WebFollow.follower_id == request.web_user.id,
                WebFollow.following_id.in_(follower_ids)
            ).all()
            my_following = {f[0] for f in my_follows}

        data = []
        for f in follows:
            u = users.get(f.follower_id)
            if u:
                d = serialize_user_brief(u)
                d['is_following'] = f.follower_id in my_following
                d['followed_at'] = f.created_at
                data.append(d)

    return JsonResponse({'followers': data, 'total': total, 'page': page})


@ratelimit(key='ip', rate='60/m', block=True)
@add_web_user_context
def api_following(request, user_id):
    """GET: List who a user is following. Paginated."""
    page = safe_int(request.GET.get('page', 1), default=1, min_val=1)
    per_page = safe_int(request.GET.get('per_page', 20), default=20, min_val=1, max_val=50)
    offset = (page - 1) * per_page

    with get_db_session() as db:
        blocked_ids = set()
        if request.web_user:
            blocks = db.query(WebUserBlock).filter(
                or_(
                    WebUserBlock.blocker_id == request.web_user.id,
                    WebUserBlock.blocked_id == request.web_user.id,
                )
            ).all()
            for b in blocks:
                blocked_ids.add(b.blocker_id if b.blocked_id == request.web_user.id else b.blocked_id)

        query = db.query(WebFollow).filter_by(follower_id=user_id)
        if blocked_ids:
            query = query.filter(~WebFollow.following_id.in_(blocked_ids))

        total = query.count()
        follows = query.order_by(WebFollow.created_at.desc()).offset(offset).limit(per_page).all()

        following_ids = [f.following_id for f in follows]
        users = {}
        if following_ids:
            for u in db.query(WebUser).filter(
                WebUser.id.in_(following_ids),
                WebUser.is_hidden == False,
            ).all():
                users[u.id] = u

        # Mark which of these accounts follow the user back (mutual)
        follows_back = set()
        if following_ids:
            reverse = db.query(WebFollow.follower_id).filter(
                WebFollow.following_id == user_id,
                WebFollow.follower_id.in_(following_ids)
            ).all()
            follows_back = {f[0] for f in reverse}

        data = []
        for f in follows:
            u = users.get(f.following_id)
            if u:
                d = serialize_user_brief(u)
                d['is_following_back'] = f.following_id in follows_back
                d['followed_at'] = f.created_at
                data.append(d)

    return JsonResponse({'following': data, 'total': total, 'page': page})


@web_login_required
def api_follow_status(request, user_id):
    """GET: Check follow status between current user and target."""
    with get_db_session() as db:
        is_following = db.query(WebFollow).filter_by(
            follower_id=request.web_user.id, following_id=user_id
        ).first() is not None

        is_followed_by = db.query(WebFollow).filter_by(
            follower_id=user_id, following_id=request.web_user.id
        ).first() is not None

        blocked = is_blocked(db, request.web_user.id, user_id)

    return JsonResponse({
        'is_following': is_following,
        'is_followed_by': is_followed_by,
        'is_mutual': is_following and is_followed_by,
        'is_blocked': blocked,
    })


# =============================================================================
# POST API
# =============================================================================

@web_login_required
@require_http_methods(["GET", "POST"])
@ratelimit(key='ip', rate='10/h', method='POST', block=True)
@ratelimit(key='ip', rate='60/h', method='POST', block=True)
def api_posts(request):
    """GET: Feed posts (login required). POST: Create post (verified only)."""
    if request.method == 'GET':
        return _get_feed_posts(request)
    # POST requires verified account
    from app.questlog_web.helpers import require_verified
    gate = require_verified(request)
    if gate: return gate

    banned = check_banned(request)
    if banned:
        return banned

    timeout = check_posting_timeout(request)
    if timeout:
        return timeout

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    raw_content = data.get('content', '')
    rejected = reject_executable_markup(
        request, raw_content, surface='social post',
    )
    if rejected:
        return rejected

    char_limit = post_character_limit(request.web_user)
    content = sanitize_text(raw_content, max_length=char_limit)
    post_type = data.get('post_type', 'text')
    if post_type not in ('text', 'image', 'video_embed', 'game_tag', 'gif'):
        return JsonResponse({'error': 'Invalid post type'}, status=400)

    # Must have content or media
    media_urls = data.get('media_urls', [])
    embed_url = data.get('embed_url', '')
    gif_url = data.get('gif_url', '')
    game_tag_id = data.get('game_tag_id')
    game_tag_name_input = sanitize_text(
        data.get('game_tag_name', ''), max_length=100
    ).strip()
    game_tag_name_input = public_game_label(game_tag_name_input)
    game_tag_steam_id = data.get('game_tag_steam_id')

    if not content and not media_urls and not embed_url and not gif_url:
        return JsonResponse({'error': 'Post must have content or media'}, status=400)

    try:
        with get_db_session() as db:
            now = int(time.time())
            post = WebPost(
                author_id=request.web_user.id,
                public_id=generate_post_public_id(),
                content=content,
                post_type=post_type,
                created_at=now,
                updated_at=now,
            )

            # GIFs must come from GIPHY's CDN - reject anything else
            if post_type == 'gif' and gif_url:
                if not _is_valid_giphy_url(gif_url):
                    return JsonResponse({'error': 'Invalid GIF source'}, status=400)
                thumb = data.get('gif_thumbnail', gif_url)
                if thumb and not _is_valid_giphy_url(thumb):
                    thumb = gif_url
                post.media_url = gif_url
                post.thumbnail_url = thumb

            # Handle explicit video embed
            if post_type == 'video_embed' and embed_url:
                platform, vid_id = parse_embed_url(embed_url)
                if not platform:
                    return JsonResponse({'error': 'Invalid or unsupported video URL'}, status=400)
                post.embed_platform = platform
                post.embed_id = vid_id
                post.media_url = embed_url.strip()

            # Auto-detect video URLs in text content (for text/game_tag posts)
            if post_type in ('text', 'game_tag') and content and not post.embed_platform:
                urls = re.findall(r'https?://[^\s<]+', content)
                for url in urls:
                    platform, vid_id = parse_embed_url(url)
                    if platform:
                        post.embed_platform = platform
                        post.embed_id = vid_id
                        post.media_url = reconstruct_embed_url(platform, vid_id)
                        if post_type == 'text':
                            post.post_type = 'video_embed'
                        break

            # Fetch link preview for first non-video URL in text posts
            if post_type in ('text', 'game_tag') and content and not post.embed_platform:
                urls = re.findall(r'https?://[^\s<]+', content)
                for preview_url in urls:
                    preview = fetch_link_preview(preview_url)
                    if preview:
                        post.link_preview = json.dumps(preview)
                        break

            # Handle game tag (supports both WebFoundGame IDs and IGDB IDs)
            if game_tag_id:
                # game_tag_id from frontend is an IGDB ID - ONLY look up by igdb_id
                # Never fall back to internal DB id - IGDB IDs collide with our auto-increment IDs
                game = db.query(WebFoundGame).filter_by(igdb_id=int(game_tag_id)).first()
                if game:
                    post.game_tag_id = game.id
                    post.game_tag_name = game.name
                    post.game_tag_steam_id = game.steam_app_id
                elif game_tag_name_input:
                    # IGDB game - only store the name (no FK since IGDB ID isn't in web_found_games)
                    post.game_tag_name = sanitize_text(game_tag_name_input, max_length=100)
                    if game_tag_steam_id:
                        post.game_tag_steam_id = safe_int(game_tag_steam_id, default=None)
                if post.game_tag_name and (not post_type or post_type == 'text'):
                    post.post_type = 'game_tag'
            elif game_tag_name_input:
                # Product surfaces can open the shared composer with a known
                # game context even when that game has no IGDB row yet. This
                # keeps new QuestLog-supported games from needing social-only
                # database plumbing before players can post about them.
                post.game_tag_name = game_tag_name_input
                if game_tag_steam_id:
                    post.game_tag_steam_id = safe_int(
                        game_tag_steam_id, default=None
                    )
                if not post_type or post_type == 'text':
                    post.post_type = 'game_tag'

            db.add(post)
            db.flush()  # Get post.id

            # media_urls are pre-uploaded via /api/upload/image/ - just store the references
            max_images = post_image_limit(request.web_user)
            if media_urls and post_type == 'image':
                for i, img_data in enumerate(media_urls[:max_images]):
                    if isinstance(img_data, dict) and img_data.get('image_url'):
                        post_image = WebPostImage(
                            post_id=post.id,
                            image_url=img_data['image_url'],
                            thumbnail_url=img_data.get('thumbnail_url', img_data['image_url']),
                            sort_order=i,
                            file_size=img_data.get('file_size', 0),
                            width=img_data.get('width'),
                            height=img_data.get('height'),
                            created_at=now,
                        )
                        db.add(post_image)
                        if i == 0:
                            post.media_url = img_data['image_url']
                            post.thumbnail_url = img_data.get('thumbnail_url', img_data['image_url'])

            user = db.query(WebUser).filter_by(id=request.web_user.id).first()
            if user:
                user.post_count = (user.post_count or 0) + 1
                user.last_post_at = now

            db.commit()
            award_hero_points(request.web_user.id, 'post', ref_id=str(post.id))

            # Refetch to populate relationships (author, images)
            post = db.query(WebPost).filter_by(id=post.id).first()
            post_data = serialize_post(post, request.web_user.id, db)

            # Fan out new post to Fluxer + Discord for all users
            _post_url = f"https://questlog.casual-heroes.com/post/{post.public_id}/"
            _image_url = post.images[0].image_url if post.images else None
            _fluxer_new_post(
                username=request.web_user.username,
                game=post.game_tag_name or '',
                content=post.content or '',
                post_url=_post_url,
                image_url=_image_url,
                post_id=post.id,
            )
            _discord_new_post(
                username=request.web_user.username,
                game=post.game_tag_name or '',
                content=post.content or '',
                post_url=_post_url,
                image_url=_image_url,
                post_id=post.id,
            )

        return JsonResponse({'success': True, 'post': post_data}, status=201)
    except Exception as e:
        logger.error(f"Post creation error: {e}", exc_info=True)
        return JsonResponse({'error': 'Failed to create post. Please try again.'}, status=500)


def _get_feed_posts(request):
    """Get followed-user posts plus their discoverable community wall posts."""
    page = safe_int(request.GET.get('page', 1), default=1, min_val=1)
    per_page = safe_int(request.GET.get('per_page', 20), default=20, min_val=1, max_val=50)
    offset = (page - 1) * per_page

    with get_db_session() as db:
        preferences = _feed_preferences(request.web_user)
        following = db.query(WebFollow.following_id).filter_by(
            follower_id=request.web_user.id
        ).all()
        following_ids = [f[0] for f in following]
        following_ids.append(request.web_user.id)  # Include own posts
        following_ids_set = frozenset(following_ids)

        blocked_ids = set()
        blocks = db.query(WebUserBlock).filter(
            or_(
                WebUserBlock.blocker_id == request.web_user.id,
                WebUserBlock.blocked_id == request.web_user.id,
            )
        ).all()
        for b in blocks:
            blocked_ids.add(b.blocker_id if b.blocked_id == request.web_user.id else b.blocked_id)

        query = db.query(WebPost).filter(
            WebPost.author_id.in_(following_ids),
            WebPost.is_deleted == False,
            WebPost.is_hidden == False,
            WebPost.post_type != 'member_joined',
        )
        query = _apply_lfg_feed_visibility(query, db, WebPost)
        query = _filter_regular_feed_query(query, preferences)
        if blocked_ids:
            query = query.filter(~WebPost.author_id.in_(blocked_ids))

        community_query = None
        if preferences['feed_show_community']:
            community_query = _visible_community_feed_query(
                db,
                blocked_ids=blocked_ids,
                author_ids=following_ids,
            )
        total = query.count() + (community_query.count() if community_query is not None else 0)
        candidate_limit = offset + per_page
        posts = query.order_by(
            WebPost.is_pinned.desc(),
            WebPost.created_at.desc(),
        ).limit(candidate_limit).all()
        community_rows = []
        if community_query is not None:
            community_rows = community_query.order_by(
                WebCommunityPost.created_at.desc(),
            ).limit(candidate_limit).all()
        community_by_post_id = {
            post.id: community for post, community in community_rows
        }
        combined = list(posts) + [post for post, _ in community_rows]
        combined.sort(
            key=lambda post: (
                1 if isinstance(post, WebPost) and post.is_pinned else 0,
                post.created_at or 0,
                type(post).__name__,
                post.id,
            ),
            reverse=True,
        )
        selected = combined[offset:offset + per_page]
        community_posts = [
            post for post in selected
            if isinstance(post, WebCommunityPost)
        ]
        image_map = _community_feed_image_map(db, community_posts)
        lfg_map = _community_lfg_feed_map(db, community_posts, request.web_user)
        regular_lfg_map = _regular_lfg_feed_map(db, posts, request.web_user)
        data = []
        for post in selected:
            if isinstance(post, WebCommunityPost):
                data.append(_serialize_community_feed_post(
                    post,
                    community_by_post_id[post.id],
                    request.web_user.id,
                    image_map=image_map,
                    following_ids=following_ids_set,
                    lfg_group=lfg_map.get(post.lfg_group_id),
                    db=db,
                ))
            else:
                serialized = serialize_post(
                    post,
                    request.web_user.id,
                    db,
                    following_ids=following_ids_set,
                )
                if post.lfg_group_id in regular_lfg_map:
                    serialized['link_preview'] = regular_lfg_map[post.lfg_group_id]
                data.append(serialized)

    return JsonResponse({
        'posts': data, 'total': total, 'page': page,
        'has_more': (offset + per_page) < total,
        'preferences': preferences,
    })


@web_login_required
@require_http_methods(["GET", "PUT"])
@ratelimit(key='user', rate='60/m', method='PUT', block=True)
def api_feed_preferences(request):
    """Read or update the signed-in member's durable feed composition."""
    if request.method == 'GET':
        return JsonResponse({'preferences': _feed_preferences(request.web_user)})

    try:
        data = json.loads(request.body or b'{}')
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    supplied = {key: data[key] for key in _FEED_PREFERENCE_FIELDS if key in data}
    if not supplied:
        return JsonResponse({'error': 'Choose at least one feed setting to update.'}, status=400)
    if any(type(value) is not bool for value in supplied.values()):
        return JsonResponse({'error': 'Feed settings must be true or false.'}, status=400)

    current = _feed_preferences(request.web_user)
    current.update(supplied)
    if not any(current.values()):
        return JsonResponse({'error': 'Keep at least one feed type turned on.'}, status=400)

    with get_db_session() as db:
        user = db.query(WebUser).filter_by(id=request.web_user.id).first()
        if not user:
            return JsonResponse({'error': 'User not found'}, status=404)
        for field, value in current.items():
            setattr(user, field, value)
        user.updated_at = int(time.time())
        db.commit()

    return JsonResponse({'success': True, 'preferences': current})


@web_verified_required
@add_web_user_context
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='20/h', method='POST', block=True)
def api_post_pin(request, post_id):
    """POST: Toggle pin on a post. Author can pin their own (profile pin). Admin can pin to site-wide feed."""
    with get_db_session() as db:
        post = db.query(WebPost).filter_by(id=post_id, is_deleted=False).first()
        if not post:
            return JsonResponse({'error': 'Post not found'}, status=404)

        is_author = post.author_id == request.web_user.id
        is_admin = bool(request.web_user.is_admin)

        if not is_author and not is_admin:
            return JsonResponse({'error': 'Not authorized'}, status=403)
        if post.post_type == 'member_joined' and not is_admin:
            return JsonResponse({'error': 'Welcome activity cannot be pinned'}, status=403)

        # If author (non-admin) is pinning: unpin any other post they have pinned first (one pin per profile)
        if is_author and not is_admin and not post.is_pinned:
            db.query(WebPost).filter(
                WebPost.author_id == request.web_user.id,
                WebPost.is_pinned == True,
            ).update({'is_pinned': False}, synchronize_session=False)

        post.is_pinned = not post.is_pinned
        post.updated_at = int(time.time())
        db.commit()
        return JsonResponse({'success': True, 'is_pinned': post.is_pinned})


@ratelimit(key='user_or_ip', rate='30/h', method='PUT', block=True)
@ratelimit(key='user_or_ip', rate='30/h', method='DELETE', block=True)
@add_web_user_context
@require_http_methods(["GET", "PUT", "DELETE"])
def api_post_detail(request, post_id):
    """GET: Single post (public). PUT: Edit (author/admin). DELETE: Soft-delete."""
    if request.method in ('PUT', 'DELETE') and not request.web_user:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    with get_db_session() as db:
        post = db.query(WebPost).filter_by(id=post_id).first()
        if not post or post.is_deleted:
            return JsonResponse({'error': 'Post not found'}, status=404)

        if request.method == 'GET':
            if post.is_hidden and (not request.web_user or not request.web_user.is_admin):
                return JsonResponse({'error': 'Post not found'}, status=404)
            if request.web_user and is_blocked(db, request.web_user.id, post.author_id):
                return JsonResponse({'error': 'Post not found'}, status=404)
            data = serialize_post(
                post, request.web_user.id if request.web_user else None, db
            )
            return JsonResponse({'post': data})

        # PUT/DELETE require auth
        if not request.web_user:
            return JsonResponse({'error': 'Authentication required'}, status=401)

        banned = check_banned(request)
        if banned:
            return banned

        is_author = post.author_id == request.web_user.id
        is_admin = request.web_user.is_admin

        if not is_author and not is_admin:
            return JsonResponse({'error': 'Not authorized'}, status=403)
        if post.post_type == 'member_joined' and not is_admin:
            return JsonResponse({'error': 'Join activity cannot be changed'}, status=403)

        if request.method == 'PUT':
            try:
                data = json.loads(request.body)
            except (json.JSONDecodeError, ValueError):
                return JsonResponse({'error': 'Invalid JSON'}, status=400)
            rejected = reject_executable_markup(
                request, data.get('content', ''), surface='post edit',
            )
            if rejected:
                return rejected
            if 'content' in data:
                post.content = sanitize_text(data['content'], max_length=2000)
            if 'game_tag_id' in data:
                game = db.query(WebFoundGame).filter_by(id=data['game_tag_id']).first()
                if game:
                    post.game_tag_id = game.id
                    post.game_tag_name = game.name
            post.updated_at = int(time.time())
            db.commit()
            return JsonResponse({'success': True, 'post': serialize_post(post, request.web_user.id, db)})

        else:  # DELETE
            _delete_post_id = post.id
            post.is_deleted = True
            post.updated_at = int(time.time())
            user = db.query(WebUser).filter_by(id=post.author_id).first()
            if (
                post.post_type != 'member_joined'
                and user
                and user.post_count
                and user.post_count > 0
            ):
                user.post_count -= 1
            db.commit()
            # Delete broadcast messages on Fluxer + Discord
            _fluxer_post_delete(_delete_post_id)
            _discord_post_delete(_delete_post_id)
            return JsonResponse({'success': True})


@add_web_user_context
def api_user_posts(request, user_id):
    """GET: All posts by a specific user. Paginated."""
    page = safe_int(request.GET.get('page', 1), default=1, min_val=1)
    per_page = safe_int(request.GET.get('per_page', 20), default=20, min_val=1, max_val=50)
    offset = (page - 1) * per_page

    with get_db_session() as db:
        target_user = db.query(WebUser).filter_by(id=user_id).first()
        if not target_user or target_user.is_banned or target_user.is_disabled:
            return JsonResponse({'posts': [], 'total': 0, 'page': page, 'has_more': False})

        if request.web_user and is_blocked(db, request.web_user.id, user_id):
            return JsonResponse({'posts': [], 'total': 0, 'page': page, 'has_more': False})

        query = db.query(WebPost).filter(
            WebPost.author_id == user_id,
            WebPost.is_deleted == False,
            WebPost.is_hidden == False,
            WebPost.post_type != 'member_joined',
        )
        query = _apply_lfg_feed_visibility(query, db, WebPost)
        total = query.count()
        posts = query.order_by(WebPost.is_pinned.desc(), WebPost.created_at.desc()).offset(offset).limit(per_page).all()

        current_uid = request.web_user.id if request.web_user else None
        lfg_map = _regular_lfg_feed_map(db, posts, request.web_user)
        data = []
        for post in posts:
            serialized = serialize_post(post, current_uid, db)
            if post.lfg_group_id in lfg_map:
                serialized['link_preview'] = lfg_map[post.lfg_group_id]
            data.append(serialized)

    return JsonResponse({
        'posts': data, 'total': total, 'page': page,
        'has_more': (offset + per_page) < total,
    })


@add_web_user_context
@require_http_methods(["GET"])
@ratelimit(key='ip', rate='60/m', method='GET', block=True)
def api_global_posts(request):
    """GET: Recent public posts from all users (global discovery feed).
    No auth required - shows all non-deleted, non-hidden public posts.
    Respects blocks for logged-in users."""
    page = safe_int(request.GET.get('page', 1), default=1, min_val=1)
    per_page = safe_int(request.GET.get('per_page', 20), default=20, min_val=1, max_val=50)
    offset = (page - 1) * per_page
    game_filters = []
    for raw_game in request.GET.getlist('game'):
        game_name = sanitize_text(raw_game, max_length=100).strip()
        if game_name and game_name.casefold() not in {
            name.casefold() for name in game_filters
        }:
            game_filters.append(game_name)
        if len(game_filters) >= 30:
            break
    game_filter = game_filters[0] if len(game_filters) == 1 else ''
    feed_mode = (request.GET.get('mode') or 'for_you').strip().lower()

    with get_db_session() as db:
        preferences = _feed_preferences(request.web_user) if request.web_user else {
            field: True for field in _FEED_PREFERENCE_FIELDS
        }
        query = public_regular_feed_query(db, game_filters)
        if feed_mode in ('new_players', 'newcomers'):
            query = query.join(WebUser, WebUser.id == WebPost.author_id).filter(
                WebPost.post_type == 'member_joined',
                WebUser.is_banned == False,
                WebUser.is_disabled == False,
                WebUser.is_hidden == False,
                WebUser.allow_discovery == True,
                WebUser.email_verified == True,
            )
        else:
            query = query.filter(WebPost.post_type != 'member_joined')
            query = _filter_regular_feed_query(query, preferences)
            query = _apply_lfg_feed_visibility(query, db, WebPost)

        following_id_values = []
        blocked_ids = set()
        if request.web_user:
            blocks = db.query(WebUserBlock).filter(
                or_(
                    WebUserBlock.blocker_id == request.web_user.id,
                    WebUserBlock.blocked_id == request.web_user.id,
                )
            ).all()
            for b in blocks:
                blocked_ids.add(b.blocker_id if b.blocked_id == request.web_user.id else b.blocked_id)
            if blocked_ids:
                query = query.filter(~WebPost.author_id.in_(blocked_ids))
            following_id_values = [
                row[0] for row in db.query(WebFollow.following_id).filter_by(
                    follower_id=request.web_user.id
                ).all()
            ]

        include_community_posts = (
            feed_mode not in ('new_players', 'newcomers')
            and preferences['feed_show_community']
        )
        community_query = None
        if include_community_posts:
            community_query = _visible_community_feed_query(
                db,
                blocked_ids=blocked_ids,
                game_filters=game_filters,
            )
        community_by_post_id = {}

        # Every mode pages through the complete visible archive. Fetch only
        # enough candidates to merge the requested page; never load the full
        # history into memory merely to support continuous scrolling.
        if not include_community_posts:
            total = query.count()
            posts = query.order_by(
                WebPost.is_pinned.desc(),
                WebPost.created_at.desc(),
            ).offset(offset).limit(per_page).all()
        else:
            total = query.count() + community_query.count()
            candidate_limit = offset + per_page
            regular_posts = query.order_by(
                WebPost.is_pinned.desc(),
                WebPost.created_at.desc(),
            ).limit(candidate_limit).all()
            community_rows = community_query.order_by(
                WebCommunityPost.created_at.desc(),
            ).limit(candidate_limit).all()
            community_by_post_id = {
                post.id: community for post, community in community_rows
            }
            combined = regular_posts + [
                post for post, _ in community_rows
            ]
            combined.sort(
                key=lambda post: (
                    1 if (
                        isinstance(post, WebPost) and post.is_pinned
                    ) else 0,
                    post.created_at or 0,
                    type(post).__name__,
                    post.id,
                ),
                reverse=True,
            )
            posts = combined[offset:offset + per_page]

        current_uid = request.web_user.id if request.web_user else None
        global_following_ids = None
        if request.web_user:
            global_following_ids = frozenset(following_id_values) | {request.web_user.id}
        community_posts = [
            post for post in posts
            if isinstance(post, WebCommunityPost)
        ]
        image_map = _community_feed_image_map(db, community_posts)
        lfg_map = _community_lfg_feed_map(db, community_posts, request.web_user)
        regular_posts = [post for post in posts if isinstance(post, WebPost)]
        regular_lfg_map = _regular_lfg_feed_map(db, regular_posts, request.web_user)
        data = []
        for post in posts:
            if isinstance(post, WebCommunityPost):
                data.append(_serialize_community_feed_post(
                    post,
                    community_by_post_id[post.id],
                    current_uid,
                    image_map=image_map,
                    following_ids=global_following_ids,
                    lfg_group=lfg_map.get(post.lfg_group_id),
                    db=db,
                ))
            else:
                serialized = serialize_post(
                    post,
                    current_uid,
                    db,
                    following_ids=global_following_ids,
                )
                if post.lfg_group_id in regular_lfg_map:
                    serialized['link_preview'] = regular_lfg_map[post.lfg_group_id]
                data.append(serialized)

    return JsonResponse({
        'posts': data, 'total': total, 'page': page,
        'has_more': (offset + per_page) < total,
        'preferences': preferences,
    })


@add_web_user_context
@require_http_methods(["GET"])
def api_recent_activity(request):
    """GET: Rich platform activity data for the home page.
    Returns stats, trending games, suggested gamers, and activity ticker."""
    try:
        return _get_recent_activity(request)
    except Exception:
        logger.error('api_recent_activity error', exc_info=True)
        return JsonResponse({
            'total_users': 0, 'total_posts': 0, 'posts_today': 0,
            'active_posters_today': 0, 'suggested_gamers': [],
            'new_members': [], 'trending_games': [], 'ticker': [],
            'error': 'An error occurred',
        })


def _get_recent_activity(request):
    """Internal: fetch activity data."""
    with get_db_session() as db:
        now = int(time.time())
        day_ago = now - 86400
        week_ago = now - 604800

        total_users = db.query(WebUser).filter(
            WebUser.is_banned == False,
            WebUser.is_disabled == False,
            WebUser.is_hidden == False,
            WebUser.email_verified == True,
        ).count()

        # Exclude posts from banned/disabled authors in all counts
        banned_author_ids = [
            row[0] for row in db.query(WebUser.id).filter(
                (WebUser.is_banned == True) | (WebUser.is_disabled == True)
            ).all()
        ]
        post_base = db.query(WebPost).filter(
            WebPost.is_deleted == False,
            WebPost.post_type != 'member_joined',
        )
        if banned_author_ids:
            post_base = post_base.filter(~WebPost.author_id.in_(banned_author_ids))

        total_posts = post_base.count()
        posts_today = post_base.filter(WebPost.created_at >= day_ago).count()
        active_posters_q = post_base.filter(
            WebPost.created_at >= day_ago
        ).with_entities(WebPost.author_id).distinct().count()

        current_uid = request.web_user.id if request.web_user else None
        following_ids = []
        if current_uid:
            following_ids = [f[0] for f in db.query(WebFollow.following_id).filter_by(
                follower_id=current_uid
            ).all()]
            following_ids.append(current_uid)

        suggested_q = db.query(WebUser).filter(
            WebUser.is_banned == False,
            WebUser.is_disabled == False,
            WebUser.is_hidden == False,
            WebUser.email_verified == True,
            WebUser.allow_discovery == True,
            ~WebUser.id.in_(EXCLUDED_USER_IDS),
        )
        if following_ids:
            suggested_q = suggested_q.filter(~WebUser.id.in_(following_ids))
        if current_uid:
            blocked_ids = set()
            blocks = db.query(WebUserBlock).filter(
                or_(
                    WebUserBlock.blocker_id == current_uid,
                    WebUserBlock.blocked_id == current_uid,
                )
            ).all()
            for b in blocks:
                blocked_ids.add(b.blocker_id if b.blocked_id == current_uid else b.blocked_id)
            if blocked_ids:
                suggested_q = suggested_q.filter(~WebUser.id.in_(blocked_ids))

        # Random 3 for the feed sidebar "Who to Follow" widget
        suggested_users = suggested_q.order_by(func.rand()).limit(3).all()

        # Batch-fetch creator profiles to avoid N+1
        suggested_ids = [u.id for u in suggested_users]
        cp_map = {}
        if suggested_ids:
            cps = db.query(WebCreatorProfile).filter(
                WebCreatorProfile.user_id.in_(suggested_ids)
            ).all()
            cp_map = {cp.user_id: cp for cp in cps}

        suggested_data = []
        for u in suggested_users:
            cp = cp_map.get(u.id)
            raw_ps = u.playstyle or ''
            ps_list = (
                json.loads(raw_ps) if raw_ps.startswith('[')
                else ([raw_ps] if raw_ps else [])
            )
            suggested_data.append({
                'id': u.id,
                'username': u.username,
                'display_name': u.display_name or u.username,
                'avatar_url': u.avatar_url or '',
                'bio': (u.bio or '')[:120],
                'post_count': u.post_count or 0,
                'follower_count': u.follower_count or 0,
                'playstyle': ps_list,
                'gaming_platforms': json.loads(u.gaming_platforms) if u.gaming_platforms else [],
                'favorite_genres': json.loads(u.favorite_genres) if u.favorite_genres else [],
                'twitch_username': u.twitch_username or '',
                'youtube_channel_name': u.youtube_channel_name or '',
                'twitter_url': (cp.twitter_url or '') if cp else '',
                'bluesky_url': (cp.bluesky_url or '') if cp else '',
                'tiktok_url': (cp.tiktok_url or '') if cp else '',
                'instagram_url': (cp.instagram_url or '') if cp else '',
                'website_url': (cp.website_url or '') if cp else '',
                'web_level': u.web_level or 1,
            })

        # New members this week - used as sidebar fallback when no suggested users
        new_members_q = db.query(WebUser).filter(
            WebUser.created_at >= week_ago,
            WebUser.is_banned == False,
            WebUser.is_disabled == False,
            WebUser.is_hidden == False,
            WebUser.email_verified == True,
            WebUser.allow_discovery == True,
            ~WebUser.id.in_(EXCLUDED_USER_IDS),
        )
        if current_uid:
            new_members_q = new_members_q.filter(~WebUser.id.in_(following_ids))
        new_members = new_members_q.order_by(func.rand()).limit(6).all()
        new_members_data = [{
            'id': u.id,
            'username': u.username,
            'display_name': u.display_name or u.username,
            'avatar_url': u.avatar_url or '',
            'bio': (u.bio or '')[:80],
            'playstyle': (
                json.loads(u.playstyle) if u.playstyle and u.playstyle.startswith('[')
                else ([u.playstyle] if u.playstyle else [])
            ),
            'favorite_genres': json.loads(u.favorite_genres) if u.favorite_genres else [],
            'gaming_platforms': json.loads(u.gaming_platforms) if u.gaming_platforms else [],
            'twitch_username': u.twitch_username or '',
            'youtube_channel_name': u.youtube_channel_name or '',
            'follower_count': u.follower_count or 0,
        } for u in new_members]

        # --- Trending games: based on member activity with recency weighting ---
        # Recency windows: last 7 days counts 3x, last 30 days counts 1.5x, all-time counts 1x
        seven_days_ago = now - (7 * 86400)
        thirty_days_ago = now - (30 * 86400)

        # Signal 1: active LFG groups (4x - highest intent, actively recruiting)
        # LFG groups are always current (open/full/started) so no time decay needed
        lfg_rows = db.execute(text("""
            SELECT game_name, MAX(game_image_url) as img, MAX(game_id) as gid, COUNT(*) as cnt
            FROM web_lfg_groups
            WHERE status IN ('open','full','started') AND allow_network_discovery = 1
            GROUP BY game_name
            ORDER BY cnt DESC
            LIMIT 30
        """)).fetchall()

        # Signal 2: members who marked a game "play_together" (3x - wants to group up)
        pt_rows = db.execute(text("""
            SELECT g.name, MAX(g.steam_app_id) as steam_id,
                   MAX(fg.cover_url) as igdb_cover, COUNT(*) as cnt
            FROM web_user_games g
            JOIN web_users u ON u.id = g.web_user_id
            LEFT JOIN web_found_games fg ON fg.steam_app_id = g.steam_app_id
            WHERE g.status = 'play_together'
              AND u.is_banned = 0 AND u.is_disabled = 0
            GROUP BY g.name
            ORDER BY cnt DESC
            LIMIT 30
        """)).fetchall()

        # Signal 3: posts tagged with a game in last 30 days (4x recent, 2x older)
        post_rows_recent = db.execute(text("""
            SELECT p.game_tag_name, MAX(p.game_tag_steam_id) as steam_id,
                   MAX(COALESCE(fg.header_url, fg.cover_url)) as cached_artwork,
                   COUNT(*) as cnt
            FROM web_posts p
            JOIN web_users u ON u.id = p.author_id
            LEFT JOIN web_found_games fg ON fg.steam_app_id = p.game_tag_steam_id
            WHERE p.game_tag_name IS NOT NULL AND p.game_tag_name != ''
              AND p.is_deleted = 0 AND p.is_hidden = 0
              AND p.post_type != 'member_joined'
              AND u.is_banned = 0 AND u.is_disabled = 0
              AND u.is_hidden = 0 AND u.allow_discovery = 1
              AND p.created_at >= :since
            GROUP BY p.game_tag_name
            ORDER BY cnt DESC
            LIMIT 30
        """), {'since': seven_days_ago}).fetchall()

        post_rows_older = db.execute(text("""
            SELECT p.game_tag_name, MAX(p.game_tag_steam_id) as steam_id,
                   MAX(fg.cover_url) as igdb_cover, COUNT(*) as cnt
            FROM web_posts p
            JOIN web_users u ON u.id = p.author_id
            LEFT JOIN web_found_games fg ON fg.steam_app_id = p.game_tag_steam_id
            WHERE p.game_tag_name IS NOT NULL AND p.game_tag_name != ''
              AND p.is_deleted = 0 AND p.is_hidden = 0
              AND p.post_type != 'member_joined'
              AND u.is_banned = 0 AND u.is_disabled = 0
              AND u.is_hidden = 0 AND u.allow_discovery = 1
              AND p.created_at >= :since AND p.created_at < :recent
            GROUP BY p.game_tag_name
            ORDER BY cnt DESC
            LIMIT 30
        """), {'since': thirty_days_ago, 'recent': seven_days_ago}).fetchall()

        # The displayed post count links to a game's complete filtered feed, so
        # count that same complete visible set. The recent rows above remain the
        # freshness signals used to rank trending games.
        post_rows_all = db.execute(text("""
            SELECT p.game_tag_name, MAX(p.game_tag_steam_id) as steam_id,
                   MAX(fg.cover_url) as igdb_cover, COUNT(*) as cnt
            FROM web_posts p
            JOIN web_users u ON u.id = p.author_id
            LEFT JOIN web_found_games fg ON fg.steam_app_id = p.game_tag_steam_id
            WHERE p.game_tag_name IS NOT NULL AND p.game_tag_name != ''
              AND p.is_deleted = 0 AND p.is_hidden = 0
              AND p.post_type != 'member_joined'
              AND u.is_banned = 0 AND u.is_disabled = 0
              AND u.is_hidden = 0 AND u.allow_discovery = 1
            GROUP BY p.game_tag_name
            ORDER BY cnt DESC
            LIMIT 100
        """)).fetchall()

        # Signal 4: library ownership (0.5x - static, just a tiebreaker now)
        lib_rows = db.execute(text("""
            SELECT g.name, MAX(g.steam_app_id) as steam_id,
                   MAX(COALESCE(fg.header_url, fg.cover_url)) as cached_artwork,
                   COUNT(*) as cnt
            FROM web_user_games g
            JOIN web_users u ON u.id = g.web_user_id
            LEFT JOIN web_found_games fg ON fg.steam_app_id = g.steam_app_id
            WHERE u.is_banned = 0 AND u.is_disabled = 0
            GROUP BY g.name
            ORDER BY cnt DESC
            LIMIT 50
        """)).fetchall()

        def _resolve_cover(cached_artwork, steam_id):
            return normalize_game_artwork_url(
                cached_artwork,
                steam_id,
                landscape=True,
            ) or None

        trending_map = {}  # normalized name -> {name, cover_url, score, players}

        def _ensure(key, name, cover):
            if key not in trending_map:
                trending_map[key] = {
                    'name': name,
                    'cover_url': cover,
                    'post_count': 0,
                    'member_count': 0,
                    'lfg_count': 0,
                    'score': 0.0,
                }
            elif cover and not trending_map[key]['cover_url']:
                trending_map[key]['cover_url'] = cover

        # Score using raw weighted counts - NOT normalized against max.
        # This means 1 post this week genuinely outranks 5 library entries from months ago.
        # Weights per event:
        #   Active LFG group   = 10 pts  (live intent, someone is recruiting RIGHT NOW)
        #   Post this week     = 8  pts  (fresh discussion)
        #   Play Together flag = 5  pts  (wants to group up)
        #   Post last month    = 3  pts  (recent but not hot)
        #   Library ownership  = 0.5 pts (static tiebreaker only)

        # LFG - 10pts per active group
        for row in lfg_rows:
            name, img, gid, cnt = row[0], row[1], row[2], row[3]
            key = name.strip().lower()
            cover = _resolve_cover(img, gid if str(gid or '').isdigit() else None)
            _ensure(key, name, cover)
            trending_map[key]['score'] += 10.0 * cnt
            trending_map[key]['lfg_count'] = max(trending_map[key]['lfg_count'], cnt)

        def _add_signal_raw(rows, pts_per, count_field=None):
            for row in rows:
                name, steam_id, igdb_cover, cnt = row[0], row[1], row[2], row[3]
                if not name:
                    continue
                key = name.strip().lower()
                _ensure(key, name, _resolve_cover(igdb_cover, steam_id))
                trending_map[key]['score'] += pts_per * cnt
                if count_field:
                    trending_map[key][count_field] = trending_map[key].get(count_field, 0) + cnt

        _add_signal_raw(post_rows_recent, 8.0)                  # posted this week
        _add_signal_raw(pt_rows,          5.0, 'member_count')  # wants to play together
        _add_signal_raw(post_rows_older,  3.0)                  # posted last month
        _add_signal_raw(lib_rows,         0.5, 'member_count')  # owns it (tiebreaker)
        _add_signal_raw(post_rows_all,     0.0, 'post_count')    # full linked feed count

        trending_games = sorted(trending_map.values(), key=lambda x: x['score'], reverse=True)[:8]

        ticker = []
        two_days_ago = now - 172800

        # Helper: check if a user has opted out of a specific ticker category
        def ticker_allowed(user, pref_attr):
            return bool(getattr(user, pref_attr, True))

        def _user_ok(u):
            return u and not u.is_banned and not u.is_disabled and u.allow_discovery

        # Posts
        recent_posts = db.query(WebPost).filter(
            WebPost.is_deleted == False,
            WebPost.is_hidden == False,
            WebPost.post_type != 'member_joined',
            WebPost.created_at >= two_days_ago,
        ).order_by(WebPost.created_at.desc()).limit(10).all()
        for p in recent_posts:
            author = p.author
            if _user_ok(author) and ticker_allowed(author, 'ticker_show_posts'):
                msg = "posted"
                if p.game_tag_name:
                    msg += f" about {p.game_tag_name}"
                elif p.post_type == 'video_embed':
                    msg += " a video"
                elif p.post_type == 'image':
                    msg += " a photo"
                ticker.append({
                    'type': 'post',
                    'username': author.username,
                    'display_name': author.display_name or author.username,
                    'avatar_url': author.avatar_url or '',
                    'message': msg,
                    'timestamp': p.created_at,
                    'post_id': p.id,
                    'post_url': f"/ql/post/{p.public_id}/" if p.public_id else None,
                })

        # Follows
        recent_follows = db.query(WebFollow).filter(
            WebFollow.created_at >= two_days_ago,
        ).order_by(WebFollow.created_at.desc()).limit(10).all()
        for f in recent_follows:
            follower = db.query(WebUser).filter_by(id=f.follower_id).first()
            followed = db.query(WebUser).filter_by(id=f.following_id).first()
            if (_user_ok(follower) and _user_ok(followed)
                    and ticker_allowed(follower, 'ticker_show_follows')):
                ticker.append({
                    'type': 'follow',
                    'username': follower.username,
                    'display_name': follower.display_name or follower.username,
                    'avatar_url': follower.avatar_url or '',
                    'message': f"followed {followed.display_name or followed.username}",
                    'timestamp': f.created_at,
                })

        # New signups
        recent_signups = db.query(WebUser).filter(
            WebUser.created_at >= day_ago,
            WebUser.is_banned == False,
            WebUser.is_disabled == False,
            WebUser.is_hidden == False,
            WebUser.email_verified == True,
            WebUser.allow_discovery == True,
        ).order_by(WebUser.created_at.desc()).limit(5).all()
        for u in recent_signups:
            ticker.append({
                'type': 'join',
                'username': u.username,
                'display_name': u.display_name or u.username,
                'avatar_url': u.avatar_url or '',
                'message': 'joined QuestLog',
                'timestamp': u.created_at,
            })

        # Go live events (users who went live in the last 2 days)
        live_users = db.query(WebUser).filter(
            WebUser.is_live == 1,
            WebUser.live_checked_at >= two_days_ago,
            WebUser.is_banned == False,
            WebUser.is_disabled == False,
            WebUser.is_hidden == False,
            WebUser.allow_discovery == True,
        ).order_by(WebUser.live_checked_at.desc()).limit(8).all()
        for u in live_users:
            if ticker_allowed(u, 'ticker_show_live') and u.live_platform and u.live_url:
                platform_label = 'Twitch' if u.live_platform == 'twitch' else 'YouTube'
                ticker.append({
                    'type': 'live',
                    'username': u.username,
                    'display_name': u.display_name or u.username,
                    'avatar_url': u.avatar_url or '',
                    'message': f"went live on {platform_label}",
                    'live_url': u.live_url,
                    'live_platform': u.live_platform,
                    'live_title': u.live_title or '',
                    'timestamp': u.live_checked_at,
                })

        # Load NSFW app IDs once - only explicitly sexual games, not games with mere nudity
        nsfw_appids = set()
        try:
            nsfw_rows = db.execute(text(
                "SELECT DISTINCT app_id FROM web_steam_app_tags "
                "WHERE tag_name IN ('sexual content', 'hentai', 'adult only sexual content')"
            )).fetchall()
            nsfw_appids = {r[0] for r in nsfw_rows}
        except Exception:
            pass

        # Now playing events (users currently playing a game - fresh within 2 min window)
        playing_users = db.query(WebUser).filter(
            WebUser.current_game.isnot(None),
            WebUser.show_playing_status == True,
            WebUser.is_banned == False,
            WebUser.is_disabled == False,
            WebUser.is_hidden == False,
            WebUser.allow_discovery == True,
        ).order_by(WebUser.id.desc()).limit(10).all()
        for u in playing_users:
            if ticker_allowed(u, 'ticker_show_playing') and u.current_game:
                appid = getattr(u, 'current_game_appid', None)
                if appid and appid in nsfw_appids:
                    continue
                steam_url = (
                    f'https://store.steampowered.com/app/{appid}/'
                    if appid
                    else f'https://store.steampowered.com/search/?term={u.current_game}'
                )
                ticker.append({
                    'type': 'playing',
                    'username': u.username,
                    'display_name': u.display_name or u.username,
                    'avatar_url': u.avatar_url or '',
                    'message': f"is playing {u.current_game}",
                    'game': u.current_game,
                    'steam_url': steam_url,
                    'timestamp': u.current_game_started_at or (now - 60),
                })

        # LFG group created (last 2 days)
        recent_lfg = db.query(WebLFGGroup).filter(
            WebLFGGroup.created_at >= two_days_ago,
            WebLFGGroup.status.in_(['open', 'full']),
            WebLFGGroup.allow_network_discovery == True,
        ).order_by(WebLFGGroup.created_at.desc()).limit(8).all()
        for g in recent_lfg:
            try:
                creator = db.query(WebUser).filter_by(id=g.creator_id).first()
                if _user_ok(creator) and ticker_allowed(creator, 'ticker_show_lfg'):
                    ticker.append({
                        'type': 'lfg_create',
                        'username': creator.username,
                        'display_name': creator.display_name or creator.username,
                        'avatar_url': creator.avatar_url or '',
                        'message': f"created a group for {g.game_name}",
                        'group_id': g.id,
                        'group_title': g.title,
                        'game_name': g.game_name,
                        'timestamp': g.created_at,
                    })
            except Exception:
                pass

        # LFG joins/leaves (last 2 days, non-creator members)
        recent_lfg_members = db.query(WebLFGMember).filter(
            WebLFGMember.joined_at >= two_days_ago,
            WebLFGMember.is_creator == False,
            WebLFGMember.status.in_(['joined', 'confirmed']),
        ).order_by(WebLFGMember.joined_at.desc()).limit(8).all()
        for m in recent_lfg_members:
            try:
                member_user = db.query(WebUser).filter_by(id=m.user_id).first()
                grp = db.query(WebLFGGroup).filter_by(id=m.group_id).first()
                if (_user_ok(member_user) and grp and ticker_allowed(member_user, 'ticker_show_lfg')):
                    ticker.append({
                        'type': 'lfg_join',
                        'username': member_user.username,
                        'display_name': member_user.display_name or member_user.username,
                        'avatar_url': member_user.avatar_url or '',
                        'message': f"joined a group for {grp.game_name}",
                        'group_id': grp.id,
                        'game_name': grp.game_name,
                        'timestamp': m.joined_at,
                    })
            except Exception:
                pass

        recent_lfg_leaves = db.query(WebLFGMember).filter(
            WebLFGMember.left_at >= two_days_ago,
            WebLFGMember.is_creator == False,
            WebLFGMember.status == 'left',
        ).order_by(WebLFGMember.left_at.desc()).limit(5).all()
        for m in recent_lfg_leaves:
            try:
                member_user = db.query(WebUser).filter_by(id=m.user_id).first()
                grp = db.query(WebLFGGroup).filter_by(id=m.group_id).first()
                if (_user_ok(member_user) and grp and ticker_allowed(member_user, 'ticker_show_lfg')):
                    ticker.append({
                        'type': 'lfg_leave',
                        'username': member_user.username,
                        'display_name': member_user.display_name or member_user.username,
                        'avatar_url': member_user.avatar_url or '',
                        'message': f"left a group for {grp.game_name}",
                        'group_id': grp.id,
                        'game_name': grp.game_name,
                        'timestamp': m.left_at,
                    })
            except Exception:
                pass

        # Community joins (last 2 days)
        recent_comm_joins = db.query(WebCommunityMember).filter(
            WebCommunityMember.joined_at >= two_days_ago,
        ).order_by(WebCommunityMember.joined_at.desc()).limit(8).all()
        for cm in recent_comm_joins:
            try:
                member_user = db.query(WebUser).filter_by(id=cm.user_id).first()
                community = db.query(WebCommunity).filter_by(id=cm.community_id).first()
                if (_user_ok(member_user) and community
                        and community.network_status == 'approved'
                        and ticker_allowed(member_user, 'ticker_show_lfg')):
                    ticker.append({
                        'type': 'community_join',
                        'username': member_user.username,
                        'display_name': member_user.display_name or member_user.username,
                        'avatar_url': member_user.avatar_url or '',
                        'message': f"joined {community.name}",
                        'community_id': community.id,
                        'community_name': community.name,
                        'timestamp': cm.joined_at,
                    })
            except Exception:
                pass

        # Network approvals (communities that recently joined the network, last 7 days)
        # Exclude Casual Heroes (id=7) - it's the platform itself, not a third-party join
        # Use network_approved_at so the timestamp reflects actual approval, not any later edit
        recent_approvals = db.query(WebCommunity).filter(
            WebCommunity.network_status == 'approved',
            WebCommunity.network_approved_at >= week_ago,
            WebCommunity.id != 7,
        ).order_by(WebCommunity.network_approved_at.desc()).limit(10).all()
        seen_community_names = set()
        for c in recent_approvals:
            key = c.name.strip().lower()
            if key in seen_community_names:
                continue
            seen_community_names.add(key)
            ticker.append({
                'type': 'network_approved',
                'username': '',
                'display_name': c.name,
                'avatar_url': c.icon_url or '',
                'message': f"{c.name} joined the QuestLog Network",
                'community_id': c.id,
                'timestamp': c.network_approved_at,
            })

        # Play Together - 2 random picks from library, spread through ticker
        try:
            pt_rows = db.execute(text("""
                SELECT g.web_user_id, g.name AS game_name, g.steam_app_id,
                       g.updated_at AS status_set_at,
                       u.username, u.display_name, u.avatar_url
                FROM web_user_games g
                JOIN web_users u ON u.id = g.web_user_id
                WHERE g.status = 'play_together'
                  AND u.is_banned = 0
                  AND u.is_disabled = 0
                  AND u.allow_discovery = 1
                  AND u.email_verified = 1
                ORDER BY RAND()
                LIMIT 2
            """)).fetchall()
            for row in pt_rows:
                steam_url = (
                    f'https://store.steampowered.com/app/{row.steam_app_id}/'
                    if row.steam_app_id
                    else f'https://store.steampowered.com/search/?term={row.game_name}'
                )
                ticker.append({
                    'type': 'play_together',
                    'username': row.username,
                    'display_name': row.display_name or row.username,
                    'avatar_url': row.avatar_url or '',
                    'message': f"wants to play {row.game_name}",
                    'game': row.game_name,
                    'steam_url': steam_url,
                    'timestamp': row.status_set_at,
                })
        except Exception:
            pass

        # Community wall posts (last 2 days, top-level only, from public communities)
        wall_posts = db.query(WebCommunityPost, WebCommunity).join(
            WebCommunity, WebCommunity.id == WebCommunityPost.community_id
        ).filter(
            WebCommunityPost.is_deleted == False,
            WebCommunityPost.parent_id == None,
            WebCommunityPost.created_at >= two_days_ago,
            WebCommunity.is_active == True,
            WebCommunity.is_banned == False,
            WebCommunity.allow_discovery == True,
        ).order_by(WebCommunityPost.created_at.desc()).limit(8).all()

        for post, community in wall_posts:
            author = db.query(WebUser).filter_by(id=post.author_id).first()
            if not _user_ok(author):
                continue
            msg = f"posted on {community.name}'s wall"
            if post.game_tag_name:
                msg += f" about {post.game_tag_name}"
            elif post.media_type == 'gif':
                msg += " (GIF)"
            elif post.media_type == 'image':
                msg += " (photo)"
            ticker.append({
                'type': 'community_post',
                'username': author.username,
                'display_name': author.display_name or author.username,
                'avatar_url': author.avatar_url or '',
                'message': msg,
                'timestamp': post.created_at,
                'community_name': community.name,
                'community_url': f"{_community_feed_url(db, community)}#wall",
            })

        # Community game nights announced in last 2 days (upcoming only)
        recent_events = db.query(WebCommunityEvent, WebCommunity).join(
            WebCommunity, WebCommunity.id == WebCommunityEvent.community_id
        ).filter(
            WebCommunityEvent.is_cancelled == False,
            WebCommunityEvent.created_at >= two_days_ago,
            WebCommunityEvent.starts_at >= now,
            WebCommunityEvent.recurrence_parent_id == None,  # only announce the first in a series
            WebCommunity.is_active == True,
            WebCommunity.is_banned == False,
            WebCommunity.allow_discovery == True,
        ).order_by(WebCommunityEvent.created_at.desc()).limit(6).all()

        for event, community in recent_events:
            msg = f"scheduled a Game Night"
            if event.game_tag_name:
                msg += f": {event.game_tag_name}"
            if event.recurrence and event.recurrence != 'none':
                recur_labels = {'weekly': 'weekly', 'biweekly': 'every 2 weeks', 'monthly': 'monthly'}
                msg += f" ({recur_labels.get(event.recurrence, event.recurrence)})"
            ticker.append({
                'type': 'game_night',
                'username': '',
                'display_name': community.name,
                'avatar_url': community.icon_url or '',
                'message': msg,
                'timestamp': event.created_at,
                'community_name': community.name,
                'community_url': f"{_community_feed_url(db, community)}#wall",
                'event_title': event.title,
            })

        # Indie Heroes - random published games in ticker
        from app.questlog_web.models import WebIndieGame
        import random as _random
        indie_games = db.query(WebIndieGame).filter_by(is_published=True).all()
        if indie_games:
            sample = _random.sample(indie_games, min(3, len(indie_games)))
            for g in sample:
                ticker.append({
                    'type': 'indie_hero',
                    'username': '',
                    'display_name': g.name,
                    'avatar_url': g.cover_url or '',
                    'message': g.spotlight_quote or 'Featured on Indie Heroes',
                    'timestamp': g.created_at,
                    'indie_slug': g.slug,
                    'indie_name': g.name,
                })

        # Recent blog posts (last 7 days) - show as blog_post in ticker
        from app.questlog_web.models import WebArticle
        recent_articles = db.query(WebArticle).filter(
            WebArticle.is_published == True,
            WebArticle.is_hidden == False,
            WebArticle.published_at >= now - (7 * 86400),
        ).order_by(WebArticle.published_at.desc()).limit(3).all()
        for art in recent_articles:
            art_author = db.query(WebUser).filter_by(id=art.author_id).first()
            ticker.append({
                'type': 'blog_post',
                'username': art_author.username if art_author else '',
                'display_name': art_author.display_name or art_author.username if art_author else 'Community',
                'avatar_url': art_author.avatar_url or '' if art_author else '',
                'message': art.title,
                'timestamp': art.published_at or art.created_at,
                'blog_url': f'/blog/{art.slug}/',
                'category': art.category,
            })

        # Site announcements (last 12 hours) - show as platform news in ticker
        from app.questlog_web.models import WebSiteAnnouncement
        recent_announcements = db.query(WebSiteAnnouncement).filter(
            WebSiteAnnouncement.created_at >= now - 43200,
        ).order_by(WebSiteAnnouncement.created_at.desc()).limit(3).all()
        for ann in recent_announcements:
            ann_author = db.query(WebUser).filter_by(id=ann.author_id).first()
            ticker.append({
                'type': 'announcement',
                'username': ann_author.username if ann_author else '',
                'display_name': 'QuestLog',
                'avatar_url': '',
                'message': ann.title,
                'timestamp': ann.created_at,
                'ann_url': '/ql/whats-new/',
                'category': ann.category,
            })

        # Play Together - 2 random picks from library, spread through ticker
        try:
            pt_rows = db.execute(text("""
                SELECT g.web_user_id, g.name AS game_name, g.steam_app_id,
                       g.updated_at AS status_set_at,
                       u.username, u.display_name, u.avatar_url
                FROM web_user_games g
                JOIN web_users u ON u.id = g.web_user_id
                WHERE g.status = 'play_together'
                  AND u.is_banned = 0
                  AND u.is_disabled = 0
                  AND u.allow_discovery = 1
                  AND u.email_verified = 1
                ORDER BY RAND()
                LIMIT 2
            """)).fetchall()
            for row in pt_rows:
                steam_url = (
                    f'https://store.steampowered.com/app/{row.steam_app_id}/'
                    if row.steam_app_id
                    else f'https://store.steampowered.com/search/?term={row.game_name}'
                )
                ticker.append({
                    'type': 'play_together',
                    'username': row.username,
                    'display_name': row.display_name or row.username,
                    'avatar_url': row.avatar_url or '',
                    'message': f"wants to play {row.game_name}",
                    'game': row.game_name,
                    'steam_url': steam_url,
                    'timestamp': row.status_set_at,
                })
        except Exception:
            pass

        ticker.sort(key=lambda x: x['timestamp'], reverse=True)
        ticker = ticker[:20]

    response = JsonResponse({
        'total_users': total_users,
        'total_posts': total_posts,
        'posts_today': posts_today,
        'active_posters_today': active_posters_q,
        'suggested_gamers': suggested_data,
        'new_members': new_members_data,
        'trending_games': trending_games,
        'ticker': ticker,
    })
    response['Cache-Control'] = 'no-store'
    return response


# =============================================================================
# LIKE API
# =============================================================================

@web_verified_required
@require_http_methods(["POST", "DELETE"])
@ratelimit(key='ip', rate='120/h', method='POST', block=True)
def api_post_like(request, post_id):
    """POST: Like a post. DELETE: Unlike."""
    banned = check_banned(request)
    if banned:
        return banned

    with get_db_session() as db:
        post = db.query(WebPost).filter_by(id=post_id).with_for_update().first()
        if not post or post.is_deleted:
            return JsonResponse({'error': 'Post not found'}, status=404)

        if is_blocked(db, request.web_user.id, post.author_id):
            return JsonResponse({'error': 'Cannot interact with this post'}, status=403)

        is_own_post = post.author_id == request.web_user.id

        if request.method == 'POST':
            existing = db.query(WebLike).filter_by(
                user_id=request.web_user.id, post_id=post_id
            ).first()
            if not existing:
                like = WebLike(
                    user_id=request.web_user.id,
                    post_id=post_id,
                    created_at=int(time.time()),
                )
                db.add(like)
                post.like_count = (post.like_count or 0) + 1

                if not is_own_post:
                    create_notification(
                        db, user_id=post.author_id, actor_id=request.web_user.id,
                        notification_type='like', target_type='post', target_id=post_id,
                        message=f'{request.web_user.display_name or request.web_user.username} liked your post'
                    )
                db.commit()
                if not is_own_post:
                    award_hero_points(request.web_user.id, 'like', ref_id=str(post_id))
                    award_legacy(post.author_id, 'post_liked', ref_id=f'{post_id}:{request.web_user.id}')
            return JsonResponse({
                'success': True, 'liked': True, 'like_count': post.like_count or 0
            })

        else:  # DELETE
            like = db.query(WebLike).filter_by(
                user_id=request.web_user.id, post_id=post_id
            ).first()
            if like:
                db.delete(like)
                if post.like_count and post.like_count > 0:
                    post.like_count -= 1
                db.commit()
            return JsonResponse({
                'success': True, 'liked': False, 'like_count': post.like_count or 0
            })


# =============================================================================
# COMMENT API
# =============================================================================

@add_web_user_context
@require_http_methods(["GET", "POST"])
@ratelimit(key='ip', rate='30/h', method='POST', block=True)
def api_comments(request, post_id):
    """GET: List comments for a post (public). POST: Create comment (login required)."""
    with get_db_session() as db:
        post = db.query(WebPost).filter_by(id=post_id).first()
        if not post or post.is_deleted:
            return JsonResponse({'error': 'Post not found'}, status=404)

        if request.method == 'GET':
            return _get_comments(request, db, post_id)

        if not request.web_user:
            return JsonResponse({'error': 'Login required'}, status=401)
        if not request.web_user.email_verified:
            return JsonResponse({'error': 'Please verify your email before commenting.'}, status=403)

        banned = check_banned(request)
        if banned:
            return banned

        timeout = check_posting_timeout(request)
        if timeout:
            return timeout

        if is_blocked(db, request.web_user.id, post.author_id):
            return JsonResponse({'error': 'Cannot interact with this post'}, status=403)

        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({'error': 'Invalid JSON'}, status=400)

        raw_content = data.get('content', '')
        rejected = reject_executable_markup(
            request, raw_content, surface='post comment',
        )
        if rejected:
            return rejected
        content = sanitize_text(raw_content, max_length=500)
        raw_gif = (data.get('gif_url') or '').strip()[:500]
        raw_image = (data.get('image_url') or '').strip()[:500]

        # Validate gif URL (Giphy CDN only)
        comment_gif = raw_gif if (raw_gif and _is_valid_giphy_url(raw_gif)) else None

        # Validate image URL (local /media/uploads/ only)
        from urllib.parse import urlparse as _urlparse
        def _is_valid_comment_image(u):
            if not u: return False
            try:
                p = _urlparse(u)
                return p.scheme == '' and p.path.startswith('/media/uploads/')
            except Exception:
                return False
        comment_image = raw_image if _is_valid_comment_image(raw_image) else None

        if not content and not comment_gif and not comment_image:
            return JsonResponse({'error': 'Comment cannot be empty'}, status=400)

        parent_id = data.get('parent_id')
        if parent_id:
            parent = db.query(WebComment).filter_by(id=parent_id, post_id=post_id).first()
            if not parent:
                return JsonResponse({'error': 'Parent comment not found'}, status=404)

        now = int(time.time())
        comment = WebComment(
            post_id=post_id,
            author_id=request.web_user.id,
            content=content or '',
            gif_url=comment_gif,
            image_url=comment_image,
            parent_id=parent_id,
            created_at=now,
            updated_at=now,
        )
        db.add(comment)

        post.comment_count = (post.comment_count or 0) + 1

        create_notification(
            db, user_id=post.author_id, actor_id=request.web_user.id,
            notification_type='comment', target_type='post', target_id=post_id,
            message=f'{request.web_user.display_name or request.web_user.username} commented on your post'
        )

        # If it's a reply, also notify the parent comment author (unless they wrote the post)
        if parent_id and parent.author_id != post.author_id:
            create_notification(
                db, user_id=parent.author_id, actor_id=request.web_user.id,
                notification_type='comment', target_type='comment', target_id=parent_id,
                message=f'{request.web_user.display_name or request.web_user.username} replied to your comment'
            )

        db.commit()

        is_own_comment = post.author_id == request.web_user.id
        post_author_id = post.author_id
        _comment_post_url = f"https://casual-heroes.com/ql/post/{post.public_id}/"
        _post_author_name = post.author.username if post.author else 'someone'

        # Fan out comment to Fluxer + Discord
        _fluxer_new_comment(
            username=request.web_user.username,
            post_author=_post_author_name,
            comment=content,
            post_url=_comment_post_url,
        )
        _discord_new_comment(
            username=request.web_user.username,
            post_author=_post_author_name,
            comment=content,
            post_url=_comment_post_url,
        )

        comment_data = {
            'id': comment.id,
            'author': serialize_user_brief(request.web_user),
            'content': comment.content,
            'gif_url': comment.gif_url,
            'image_url': comment.image_url,
            'parent_id': comment.parent_id,
            'like_count': 0,
            'created_at': comment.created_at,
            'replies': [],
            'liked_by_me': False,
        }

    if not is_own_comment:
        # ref_id encodes post + commenter + UTC day - one legacy point per commenter per post per day
        _day = int(time.time()) // 86400
        award_legacy(post_author_id, 'comment_received', ref_id=f'{post_id}:{request.web_user.id}:{_day}')

    return JsonResponse({'success': True, 'comment': comment_data}, status=201)


def _get_comments(request, db, post_id):
    """Get threaded comments for a post."""
    page = safe_int(request.GET.get('page', 1), default=1, min_val=1)
    per_page = safe_int(request.GET.get('per_page', 20), default=20, min_val=1, max_val=50)
    offset = (page - 1) * per_page

    blocked_ids = set()
    if request.web_user:
        blocks = db.query(WebUserBlock).filter(
            or_(
                WebUserBlock.blocker_id == request.web_user.id,
                WebUserBlock.blocked_id == request.web_user.id,
            )
        ).all()
        for b in blocks:
            blocked_ids.add(b.blocker_id if b.blocked_id == request.web_user.id else b.blocked_id)

    # Top-level comments only (replies are fetched separately below)
    query = db.query(WebComment).filter(
        WebComment.post_id == post_id,
        WebComment.parent_id == None,
        WebComment.is_deleted == False,
    )
    if blocked_ids:
        query = query.filter(~WebComment.author_id.in_(blocked_ids))

    total = query.count()
    comments = query.order_by(WebComment.created_at.asc()).offset(offset).limit(per_page).all()

    comment_ids = [c.id for c in comments]
    replies = []
    if comment_ids:
        # Fetch ALL non-deleted replies for this post (any depth), not just direct children
        reply_query = db.query(WebComment).filter(
            WebComment.post_id == post_id,
            WebComment.parent_id != None,
            WebComment.is_deleted == False,
        )
        if blocked_ids:
            reply_query = reply_query.filter(~WebComment.author_id.in_(blocked_ids))
        replies = reply_query.order_by(WebComment.created_at.asc()).all()

    all_author_ids = set(c.author_id for c in comments) | set(r.author_id for r in replies)
    authors = {}
    if all_author_ids:
        for u in db.query(WebUser).filter(WebUser.id.in_(all_author_ids)).all():
            authors[u.id] = u

    my_likes = set()
    if request.web_user:
        all_comment_ids = [c.id for c in comments] + [r.id for r in replies]
        if all_comment_ids:
            liked = db.query(WebCommentLike.comment_id).filter(
                WebCommentLike.user_id == request.web_user.id,
                WebCommentLike.comment_id.in_(all_comment_ids)
            ).all()
            my_likes = {l[0] for l in liked}

    # Build reply map
    reply_map = {}
    for r in replies:
        reply_map.setdefault(r.parent_id, []).append(r)

    def serialize_comment(c):
        author = authors.get(c.author_id)
        is_own = bool(request.web_user and c.author_id == request.web_user.id)
        is_admin = bool(request.web_user and request.web_user.is_admin)
        return {
            'id': c.id,
            'author': serialize_user_brief(author) if author else None,
            'content': c.content,
            'gif_url': c.gif_url,
            'image_url': c.image_url,
            'parent_id': c.parent_id,
            'like_count': c.like_count or 0,
            'created_at': c.created_at,
            'liked_by_me': c.id in my_likes,
            'can_edit': is_own,
            'can_delete': is_own or is_admin,
            'replies': [serialize_comment(r) for r in reply_map.get(c.id, [])],
        }

    data = [serialize_comment(c) for c in comments]

    return JsonResponse({
        'comments': data, 'total': total, 'page': page,
    })


@web_verified_required
@require_http_methods(["PUT", "DELETE"])
def api_comment_detail(request, comment_id):
    """PUT: Edit comment. DELETE: Soft-delete."""
    banned = check_banned(request)
    if banned:
        return banned

    data = None
    if request.method == 'PUT':
        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({'error': 'Invalid JSON'}, status=400)
        rejected = reject_executable_markup(
            request, data.get('content', ''), surface='comment edit',
        )
        if rejected:
            return rejected

    with get_db_session() as db:
        comment = db.query(WebComment).filter_by(id=comment_id).first()
        if not comment or comment.is_deleted:
            return JsonResponse({'error': 'Comment not found'}, status=404)

        is_author = comment.author_id == request.web_user.id
        is_admin = request.web_user.is_admin

        if not is_author and not is_admin:
            return JsonResponse({'error': 'Not authorized'}, status=403)

        if request.method == 'PUT':
            content = sanitize_text(data.get('content', ''), max_length=500)
            if not content:
                return JsonResponse({'error': 'Comment cannot be empty'}, status=400)
            comment.content = content
            comment.updated_at = int(time.time())
            db.commit()
            return JsonResponse({'success': True, 'content': content})

        else:  # DELETE
            comment.is_deleted = True
            post = db.query(WebPost).filter_by(id=comment.post_id).first()
            if post and post.comment_count and post.comment_count > 0:
                post.comment_count -= 1
            db.commit()
            return JsonResponse({'success': True})


@web_verified_required
@require_http_methods(["POST", "DELETE"])
@ratelimit(key='ip', rate='120/h', method='POST', block=True)
def api_comment_like(request, comment_id):
    """POST: Like a comment. DELETE: Unlike."""
    banned = check_banned(request)
    if banned:
        return banned

    with get_db_session() as db:
        comment = db.query(WebComment).filter_by(id=comment_id).with_for_update().first()
        if not comment or comment.is_deleted:
            return JsonResponse({'error': 'Comment not found'}, status=404)

        if is_blocked(db, request.web_user.id, comment.author_id):
            return JsonResponse({'error': 'Cannot interact with this comment'}, status=403)

        is_own_comment = comment.author_id == request.web_user.id

        if request.method == 'POST':
            existing = db.query(WebCommentLike).filter_by(
                user_id=request.web_user.id, comment_id=comment_id
            ).first()
            if not existing:
                cl = WebCommentLike(
                    user_id=request.web_user.id,
                    comment_id=comment_id,
                    created_at=int(time.time()),
                )
                db.add(cl)
                comment.like_count = (comment.like_count or 0) + 1

                if not is_own_comment:
                    create_notification(
                        db, user_id=comment.author_id, actor_id=request.web_user.id,
                        notification_type='comment_like', target_type='comment',
                        target_id=comment_id,
                    )
                db.commit()
            return JsonResponse({
                'success': True, 'liked': True, 'like_count': comment.like_count or 0
            })

        else:  # DELETE
            cl = db.query(WebCommentLike).filter_by(
                user_id=request.web_user.id, comment_id=comment_id
            ).first()
            if cl:
                db.delete(cl)
                if comment.like_count and comment.like_count > 0:
                    comment.like_count -= 1
                db.commit()
            return JsonResponse({
                'success': True, 'liked': False, 'like_count': comment.like_count or 0
            })


# =============================================================================
# NOTIFICATION API
# =============================================================================

def _notification_target_url(notification, actors=None, post_public_ids=None,
                             comment_post_map=None, fluxer_guild_map=None,
                             play_request_tokens=None):
    """Return the in-site destination for a notification."""
    actors = actors or {}
    post_public_ids = post_public_ids or {}
    comment_post_map = comment_post_map or {}
    fluxer_guild_map = fluxer_guild_map or {}
    play_request_tokens = play_request_tokens or {}
    target_type = notification.target_type
    target_id = safe_int(notification.target_id, None, 1)

    if target_type in ('group_invite', 'group_join_request', 'group_join_result') and target_id:
        return reverse('group_access', args=[target_id])
    if target_type == 'group_event' and target_id:
        return reverse('questlog_web_community_detail', args=[target_id]) + '#events'
    if target_type == 'post' and target_id in post_public_ids:
        return reverse(
            'questlog_web_post_detail',
            args=[post_public_ids[target_id]],
        )
    if target_type == 'comment' and target_id in comment_post_map:
        return reverse(
            'questlog_web_post_detail',
            args=[comment_post_map[target_id]],
        )
    if target_type == 'user':
        actor = actors.get(notification.actor_id)
        if actor:
            return reverse('questlog_web_public_profile', args=[actor.username])
    if target_type == 'conversation' and target_id:
        return reverse('questlog_web_messages_thread', args=[target_id])
    if target_type == 'play_request' and target_id in play_request_tokens:
        return reverse(
            'questlog_web_play_together_request',
            args=[play_request_tokens[target_id]],
        )
    if target_type in ('lfg', 'lfg_group') and target_id:
        return reverse('questlog_web_lfg_detail', args=[target_id])
    if target_type == 'fluxer_lfg_group' and target_id:
        guild_id = fluxer_guild_map.get(target_id)
        if guild_id:
            return (
                reverse('questlog_web_fluxer_member_lfg_browse', args=[guild_id])
                + f'?group={target_id}'
            )
        return reverse('questlog_web_lfg_browse')
    if target_type == 'community' and target_id:
        return reverse('questlog_web_community_detail', args=[target_id])
    if target_type == 'ffxiv_application':
        if notification.notification_type == 'ffxiv_app_new':
            return reverse('questlog_web_admin') + '#ffxiv-applications'
        return reverse('ffxiv_apply')
    if target_type == 'eso_application':
        if notification.notification_type == 'eso_app_new':
            return reverse('questlog_web_admin') + '#eso-applications'
        return reverse('eso_apply')
    if target_type == 'giveaway':
        return reverse('questlog_web_giveaways')
    if target_type == 'feedback':
        return reverse('questlog_web_feedback') + '#my-submissions'
    if target_type == 'hunt':
        return reverse('ffxiv_hunt_board')
    if target_type == 'game':
        return reverse('questlog_web_lfg_create')
    if notification.notification_type == 'level_up':
        return reverse('questlog_web_profile')
    return None

@web_login_required
def api_notifications(request):
    """GET: List notifications for current user. Paginated."""
    page = safe_int(request.GET.get('page', 1), default=1, min_val=1)
    per_page = safe_int(request.GET.get('per_page', 20), default=20, min_val=1, max_val=50)
    offset = (page - 1) * per_page
    unread_only = request.GET.get('unread_only', 'false').lower() == 'true'

    with get_db_session() as db:
        query = db.query(WebNotification).filter_by(user_id=request.web_user.id)
        if unread_only:
            query = query.filter_by(is_read=False)

        total = query.count()
        unread_count = db.query(WebNotification).filter_by(
            user_id=request.web_user.id, is_read=False
        ).count()

        notifs = query.order_by(
            WebNotification.created_at.desc()
        ).offset(offset).limit(per_page).all()

        actor_ids = set(n.actor_id for n in notifs)
        actors = {}
        if actor_ids:
            for u in db.query(WebUser).filter(WebUser.id.in_(actor_ids)).all():
                actors[u.id] = u

        # Resolve post target_ids to public IDs for stable detail-page links.
        post_target_ids = set(
            n.target_id for n in notifs
            if n.target_type == 'post' and n.target_id
        )
        # Also resolve comment notifications - need the post they belong to
        comment_target_ids = set(
            n.target_id for n in notifs
            if n.target_type == 'comment' and n.target_id
        )
        post_public_ids = {}
        if post_target_ids:
            rows = db.execute(text(
                "SELECT id, public_id FROM web_posts WHERE id IN :ids"
            ), {'ids': tuple(post_target_ids)}).fetchall()
            post_public_ids = {r[0]: r[1] for r in rows}
        comment_post_map = {}
        if comment_target_ids:
            rows = db.execute(text(
                "SELECT c.id, p.public_id FROM web_comments c "
                "JOIN web_posts p ON p.id = c.post_id WHERE c.id IN :ids"
            ), {'ids': tuple(comment_target_ids)}).fetchall()
            comment_post_map = {r[0]: r[1] for r in rows}
        fluxer_target_ids = {
            n.target_id for n in notifs
            if n.target_type == 'fluxer_lfg_group' and n.target_id
        }
        fluxer_guild_map = {}
        if fluxer_target_ids:
            rows = db.execute(text(
                "SELECT id, guild_id FROM web_fluxer_lfg_groups WHERE id IN :ids"
            ), {'ids': tuple(fluxer_target_ids)}).fetchall()
            fluxer_guild_map = {r[0]: r[1] for r in rows}
        play_request_ids = {
            n.target_id for n in notifs
            if n.target_type == 'play_request' and n.target_id
        }
        play_request_tokens = {}
        if play_request_ids:
            rows = db.query(
                WebPlayTogetherRequest.id,
                WebPlayTogetherRequest.public_token,
            ).filter(WebPlayTogetherRequest.id.in_(play_request_ids)).all()
            play_request_tokens = {row[0]: row[1] for row in rows}

        data = [{
            'id': n.id,
            'type': n.notification_type,
            'actor': (
                None if n.target_type == 'content_review'
                else serialize_user_brief(actors[n.actor_id]) if n.actor_id in actors
                else None
            ),
            'target_type': n.target_type,
            'target_id': n.target_id,
            'target_url': _notification_target_url(
                n,
                actors=actors,
                post_public_ids=post_public_ids,
                comment_post_map=comment_post_map,
                fluxer_guild_map=fluxer_guild_map,
                play_request_tokens=play_request_tokens,
            ),
            'message': n.message,
            'is_read': n.is_read,
            'created_at': n.created_at,
        } for n in notifs]

    return JsonResponse({
        'notifications': data, 'total': total,
        'unread_count': unread_count, 'page': page,
    })


@web_login_required
def api_notification_count(request):
    """GET: Unread notification count."""
    with get_db_session() as db:
        count = db.query(WebNotification).filter_by(
            user_id=request.web_user.id, is_read=False
        ).count()
    return JsonResponse({'unread_count': count})


@web_login_required
@require_http_methods(["POST"])
def api_notifications_mark_read(request):
    """POST: Mark notifications as read. Body: {notification_ids: [...]} or {} for all."""
    try:
        data = json.loads(request.body) if request.body else {}
    except (json.JSONDecodeError, ValueError):
        data = {}

    with get_db_session() as db:
        query = db.query(WebNotification).filter_by(
            user_id=request.web_user.id, is_read=False
        )
        notification_ids = data.get('notification_ids')
        if notification_ids and isinstance(notification_ids, list):
            query = query.filter(WebNotification.id.in_(notification_ids))

        count = query.update({'is_read': True}, synchronize_session=False)
        db.commit()

    return JsonResponse({'success': True, 'marked_count': count})


@web_login_required
@require_http_methods(["POST"])
def api_notification_mark_read(request, notification_id):
    """POST: Mark a single notification as read."""
    with get_db_session() as db:
        notif = db.query(WebNotification).filter_by(
            id=notification_id, user_id=request.web_user.id
        ).first()
        if notif:
            notif.is_read = True
            db.commit()
    return JsonResponse({'success': True})


@web_login_required
@require_http_methods(["POST"])
def api_notifications_clear_all(request):
    """POST: Delete all notifications for the current user."""
    with get_db_session() as db:
        deleted = db.query(WebNotification).filter_by(
            user_id=request.web_user.id
        ).delete(synchronize_session=False)
        db.commit()
    return JsonResponse({'success': True, 'deleted_count': deleted})


# =============================================================================
# SHARE API
# =============================================================================

@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='20/h', block=True)
def api_post_share(request, post_id):
    """
    POST: Record a share event and award Hero Points.
    Called client-side when the user taps Share on a post.
    Does not create a new post - just logs the action for HP purposes.
    """
    banned = check_banned(request)
    if banned:
        return banned

    with get_db_session() as db:
        post = db.query(WebPost).filter_by(id=post_id).first()
        if not post or post.is_deleted:
            return JsonResponse({'error': 'Post not found'}, status=404)

        if is_blocked(db, request.web_user.id, post.author_id):
            return JsonResponse({'error': 'Cannot interact with this post'}, status=403)

        is_own_post = post.author_id == request.web_user.id
        post_author_id = post.author_id
        post.repost_count = (post.repost_count or 0) + 1
        db.commit()

    points = 0 if is_own_post else award_hero_points(request.web_user.id, 'share', ref_id=str(post_id))
    if not is_own_post:
        award_legacy(post_author_id, 'post_shared', ref_id=f'{post_id}:{request.web_user.id}')
    return JsonResponse({'success': True, 'hp_awarded': points})


# =============================================================================
# GIVEAWAY API (user-facing)
# =============================================================================

def _giveaway_public_dict(g, current_user_id=None, db=None):
    ticket_count = 0
    if current_user_id and db:
        entry = db.query(WebGiveawayEntry).filter_by(
            giveaway_id=g.id, user_id=current_user_id
        ).first()
        ticket_count = entry.ticket_count if entry else 0
    # Parse all winners for display
    winners = []
    if g.winners_json and db:
        try:
            import json as _j
            from app.questlog_web.models import WebUser as _WU
            for wid in _j.loads(g.winners_json):
                wu = db.query(_WU).filter_by(id=wid).first()
                if wu:
                    winners.append(serialize_user_brief(wu))
        except Exception:
            pass
    return {
        'id': g.id,
        'title': g.title,
        'description': g.description,
        'prize': g.prize,
        'image_url': g.image_url,
        'status': g.status,
        'ends_at': g.ends_at,
        'entry_count': g.entry_count,
        'max_winners': g.max_winners or 1,
        'max_entries_per_user': g.max_entries_per_user or 1,
        'hp_per_extra_ticket': g.hp_per_extra_ticket or 0,
        'winner': serialize_user_brief(db.query(WebUser).filter_by(id=g.winner_user_id).first()) if g.winner_user_id and db else None,
        'winners': winners,
        'entered': ticket_count > 0,
        'ticket_count': ticket_count,
    }


@add_web_user_context
@require_http_methods(['GET'])
def api_giveaways(request):
    """List active (and recent closed/won) giveaways."""
    with get_db_session() as db:
        giveaways = (
            db.query(WebGiveaway)
            .filter(WebGiveaway.status.in_(['active', 'closed', 'winner_selected']))
            .order_by(WebGiveaway.created_at.desc())
            .limit(20)
            .all()
        )
        current_uid = request.web_user.id if request.web_user else None
        return JsonResponse({
            'giveaways': [_giveaway_public_dict(g, current_uid, db) for g in giveaways]
        })


@web_verified_required
@require_http_methods(['POST', 'DELETE'])
@ratelimit(key='ip', rate='20/h', method='POST', block=True)
def api_giveaway_enter(request, giveaway_id):
    """POST: enter/buy tickets. DELETE: withdraw all tickets."""
    banned = check_banned(request)
    if banned:
        return banned

    with get_db_session() as db:
        g = db.query(WebGiveaway).filter_by(id=giveaway_id).with_for_update().first()
        if not g:
            return JsonResponse({'error': 'Giveaway not found'}, status=404)
        if g.status != 'active':
            return JsonResponse({'error': 'Giveaway is not accepting entries'}, status=400)
        if g.ends_at and int(time.time()) > g.ends_at:
            return JsonResponse({'error': 'Giveaway entry deadline has passed'}, status=400)

        existing = db.query(WebGiveawayEntry).filter_by(
            giveaway_id=giveaway_id, user_id=request.web_user.id
        ).with_for_update().first()

        if request.method == 'POST':
            # Parse desired ticket count (1 = free entry, >1 = buy extras with HP)
            try:
                body = json.loads(request.body) if request.body else {}
            except (json.JSONDecodeError, ValueError):
                body = {}
            desired_tickets = max(1, safe_int(body.get('tickets', 1), default=1, min_val=1, max_val=100))
            max_per_user = max(1, g.max_entries_per_user or 1)
            desired_tickets = min(desired_tickets, max_per_user)

            current_tickets = existing.ticket_count if existing else 0
            extra_needed = desired_tickets - current_tickets
            if extra_needed <= 0:
                return JsonResponse({'success': True, 'entered': True, 'ticket_count': current_tickets, 'entry_count': g.entry_count})

            # Calculate HP cost for extra tickets above 1
            hp_cost = 0
            hp_rate = g.hp_per_extra_ticket or 0
            if hp_rate > 0:
                # Tickets 2+ cost HP; ticket 1 is always free
                free_already_covered = min(current_tickets, 1)
                paid_current = max(0, current_tickets - free_already_covered)
                paid_new = max(0, desired_tickets - 1) - paid_current
                hp_cost = max(0, paid_new) * hp_rate

            if hp_cost > 0:
                # Use with_for_update() to lock row and prevent concurrent double-spend
                user = db.query(WebUser).filter_by(id=request.web_user.id).with_for_update().first()
                if not user or user.hero_points < hp_cost:
                    have = user.hero_points if user else 0
                    return JsonResponse({'error': f'Not enough Hero Points ({hp_cost} HP needed, you have {have})'}, status=400)
                user.hero_points = max(0, user.hero_points - hp_cost)

            now = int(time.time())
            if existing:
                existing.ticket_count = desired_tickets
            else:
                entry = WebGiveawayEntry(
                    giveaway_id=giveaway_id,
                    user_id=request.web_user.id,
                    entered_at=now,
                    ticket_count=desired_tickets,
                )
                db.add(entry)
                g.entry_count = (g.entry_count or 0) + 1
            db.commit()
            return JsonResponse({
                'success': True,
                'entered': True,
                'ticket_count': desired_tickets,
                'entry_count': g.entry_count,
                'hp_spent': hp_cost,
            })

        else:  # DELETE - withdraw all tickets (no HP refund)
            if existing:
                db.delete(existing)
                if g.entry_count and g.entry_count > 0:
                    g.entry_count -= 1
                db.commit()
            return JsonResponse({'success': True, 'entered': False, 'ticket_count': 0, 'entry_count': g.entry_count or 0})


@add_web_user_context
@require_http_methods(["GET"])
def post_detail_page(request, public_id):
    """Shareable permalink page for a single post."""
    with get_db_session() as db:
        post = db.query(WebPost).filter_by(public_id=public_id, is_deleted=False).first()
        if not post or post.is_hidden:
            return render(request, 'questlog_web/post_detail.html', {
                'web_user': request.web_user,
                'post': None,
                'active_page': 'feed',
            })

        if request.web_user and is_blocked(db, request.web_user.id, post.author_id):
            return render(request, 'questlog_web/post_detail.html', {
                'web_user': request.web_user,
                'post': None,
                'active_page': 'feed',
            })

        current_uid = request.web_user.id if request.web_user else None
        post_data = serialize_post(post, current_uid, db)

        author = post_data.get('author') or {}
        post_author = author.get('display_name') or author.get('username', 'Unknown')

        # OG meta for social unfurls - lead with game tag when present
        game_tag = post.game_tag_name or ''
        if game_tag:
            og_title = f"{post_author} posted about {game_tag} - QuestLog"
        else:
            og_title = f"{post_author} on QuestLog"
        content_preview = (post.content or '')[:200].strip()
        if game_tag and content_preview:
            og_desc = f"[{game_tag}] {content_preview}"
        elif game_tag:
            og_desc = f"Playing {game_tag} - View this post on QuestLog"
        else:
            og_desc = content_preview or "View this post on QuestLog"
        # Use post image if available, else link preview image, else default
        og_image = None
        if post_data.get('images'):
            og_image = post_data['images'][0].get('image_url')
        elif post_data.get('thumbnail_url'):
            og_image = post_data['thumbnail_url']
        elif post_data.get('link_preview') and post_data['link_preview'].get('image'):
            og_image = post_data['link_preview']['image']

    return render(request, 'questlog_web/post_detail.html', {
        'web_user': request.web_user,
        'post_json': post_data,
        'post_id': public_id,
        'post_author': post_author,
        'og_title': og_title,
        'og_desc': og_desc,
        'og_image': og_image,
        'og_url': f"https://casual-heroes.com/ql/post/{public_id}/",
        'active_page': 'feed',
    })


# =============================================================================
# POST EDIT
# =============================================================================

@web_login_required
@require_http_methods(["PUT"])
@ratelimit(key='ip', rate='30/h', block=True)
def api_post_edit(request, post_id):
    """Edit a post. Saves previous content to edit history first."""
    banned = check_banned(request)
    if banned:
        return banned

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    rejected = reject_executable_markup(
        request, data.get('content', ''), surface='post edit',
    )
    if rejected:
        return rejected

    with get_db_session() as db:
        post = db.query(WebPost).filter_by(id=post_id, is_deleted=False).first()
        if not post:
            return JsonResponse({'error': 'Post not found'}, status=404)

        is_author = post.author_id == request.web_user.id
        is_admin = request.web_user.is_admin
        if not is_author and not is_admin:
            return JsonResponse({'error': 'Not authorized'}, status=403)
        if post.post_type == 'member_joined' and not is_admin:
            return JsonResponse({'error': 'Join activity cannot be changed'}, status=403)

        char_limit = post_character_limit(request.web_user)
        new_content = sanitize_text(data.get('content', ''), max_length=char_limit)
        if not new_content:
            return JsonResponse({'error': 'Post cannot be empty'}, status=400)

        # Resolve game tag change
        new_game_tag_id = None
        new_game_tag_name = None
        new_game_tag_steam_id = None
        game_tag_changed = False
        # clear_game_tag=true means user explicitly removed the game tag
        clear_game_tag = bool(data.get('clear_game_tag', False))
        if clear_game_tag:
            game_tag_changed = bool(post.game_tag_name or post.game_tag_id)
        elif 'game_tag_id' in data or 'game_tag_name' in data:
            raw_tag_id = data.get('game_tag_id')
            game = None
            if raw_tag_id:
                # raw_tag_id is an IGDB ID from the frontend - ONLY look up by igdb_id
                # Never fall back to internal DB id - IGDB IDs collide with our auto-increment IDs
                game = db.query(WebFoundGame).filter_by(igdb_id=int(raw_tag_id)).first()
            if game:
                new_game_tag_id = game.id
                new_game_tag_name = game.name
                new_game_tag_steam_id = game.steam_app_id
            elif data.get('game_tag_name'):
                new_game_tag_name = public_game_label(
                    sanitize_text(data['game_tag_name'], max_length=100)
                )
                raw_steam = data.get('game_tag_steam_id')
                new_game_tag_steam_id = safe_int(raw_steam, default=None) if raw_steam else None
            # Changed if name differs OR internal ID differs
            if new_game_tag_name != post.game_tag_name or new_game_tag_id != post.game_tag_id:
                game_tag_changed = True

        content_changed = new_content != post.content
        if not content_changed and not game_tag_changed:
            return JsonResponse({
                'success': True,
                'post': serialize_post(post, request.web_user.id, db),
                'unchanged': True,
            })

        now = int(time.time())

        # Save old content to history before overwriting
        edit_record = WebPostEdit(
            post_id=post.id,
            content_before=post.content or '',
            edited_at=now,
        )
        db.add(edit_record)

        # Re-fetch link preview if content changed and post has no media
        new_preview = post.link_preview
        if content_changed and post.post_type in ('text', 'game_tag') and not post.embed_platform and not post.images:
            urls = re.findall(r'https?://[^\s<]+', new_content)
            new_preview = None
            for preview_url in urls:
                preview = fetch_link_preview(preview_url)
                if preview:
                    new_preview = json.dumps(preview)
                    break

        post.content = new_content
        if game_tag_changed:
            post.game_tag_id = new_game_tag_id
            post.game_tag_name = new_game_tag_name
            post.game_tag_steam_id = new_game_tag_steam_id
            if new_game_tag_name and post.post_type == 'text':
                post.post_type = 'game_tag'
            elif not new_game_tag_name and post.post_type == 'game_tag':
                post.post_type = 'text'
        post.edited_at = now
        post.edit_count = (post.edit_count or 0) + 1
        post.updated_at = now
        post.link_preview = new_preview

        db.commit()

        # Refetch to serialize cleanly
        post = db.query(WebPost).filter_by(id=post.id).first()
        post_data = serialize_post(post, request.web_user.id, db)
        _broadcast_url = f"https://questlog.casual-heroes.com/ql/post/{post.public_id}/"
        _broadcast_game = post.game_tag_name or ''
        _broadcast_content = post.content or ''
        _broadcast_image = post.images[0].image_url if post.images else None
        _broadcast_username = request.web_user.username
        _broadcast_post_id = post.id

    # Broadcast edit to Fluxer + Discord - edits existing message in-place
    _fluxer_post_edit(
        username=_broadcast_username,
        game=_broadcast_game,
        content=_broadcast_content,
        post_url=_broadcast_url,
        image_url=_broadcast_image,
        post_id=_broadcast_post_id,
    )
    _discord_post_edit(
        username=_broadcast_username,
        game=_broadcast_game,
        content=_broadcast_content,
        post_url=_broadcast_url,
        image_url=_broadcast_image,
        post_id=_broadcast_post_id,
    )

    return JsonResponse({'success': True, 'post': post_data})


@add_web_user_context
@require_http_methods(["GET"])
def api_post_edit_history(request, post_id):
    """Return full edit history for a post (public - anyone can see edit history)."""
    with get_db_session() as db:
        post = db.query(WebPost).filter_by(id=post_id, is_deleted=False).first()
        if not post or post.is_hidden:
            return JsonResponse({'error': 'Post not found'}, status=404)

        edits = db.query(WebPostEdit).filter_by(post_id=post_id)\
            .order_by(WebPostEdit.edited_at.asc()).all()

        history = []
        for i, e in enumerate(edits):
            history.append({
                'version': i + 1,
                'content_before': e.content_before,
                'edited_at': e.edited_at,
            })
        # Add current version as the last entry
        history.append({
            'version': len(edits) + 1,
            'content_before': post.content or '',
            'edited_at': post.edited_at or post.created_at,
            'is_current': True,
        })

    return JsonResponse({'history': history, 'edit_count': post.edit_count or 0})
