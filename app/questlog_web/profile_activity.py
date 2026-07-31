"""Build privacy-aware profile contribution timelines from existing records."""

from datetime import datetime
import logging

from django.utils.html import strip_tags
from sqlalchemy import func, text
from sqlalchemy.exc import SQLAlchemyError

from .models import (
    WebArticle,
    WebArticleComment,
    WebComment,
    WebFfxivGuide,
    WebFfxivGuideComment,
    WebLFGGroup,
    WebLike,
    WebPost,
)


logger = logging.getLogger(__name__)


def _excerpt(value, limit=180):
    value = " ".join(strip_tags(value or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def _date_label(timestamp):
    try:
        return datetime.fromtimestamp(int(timestamp)).strftime("%b %d, %Y")
    except (TypeError, ValueError, OSError):
        return ""


def _post_url(post):
    if post.public_id:
        return f"/post/{post.public_id}/"
    return f"/feed/#post-{post.id}"


def _item(
    *,
    kind,
    label,
    title,
    timestamp,
    url,
    excerpt="",
    game="",
    status="Published",
    engagement="",
    manage_url="",
    icon="fa-circle",
    color="text-indigo-400",
):
    return {
        "kind": kind,
        "label": label,
        "title": title,
        "timestamp": int(timestamp or 0),
        "date": _date_label(timestamp),
        "url": url,
        "excerpt": _excerpt(excerpt),
        "game": game or "",
        "status": status,
        "engagement": engagement,
        "manage_url": manage_url or url,
        "icon": icon,
        "color": color,
    }


def _optional_rows(db, statement, params, label):
    """Query an optional feature table without breaking the whole profile."""
    try:
        with db.begin_nested():
            return db.execute(text(statement), params).fetchall()
    except SQLAlchemyError as exc:
        logger.info("Profile activity skipped unavailable %s data: %s", label, exc)
        return []


def _optional_scalar(db, statement, params, label):
    try:
        with db.begin_nested():
            return int(db.execute(text(statement), params).scalar() or 0)
    except SQLAlchemyError as exc:
        logger.info("Profile activity skipped unavailable %s total: %s", label, exc)
        return 0


def build_profile_activity(db, user_id, *, include_private=False, limit=80):
    """Return normalized contribution items and summary counts for one user.

    Public mode includes only records already eligible for public discovery.
    Owner mode also includes drafts and private SoulsLike content so the profile
    can act as a content management home.
    """
    items = []

    post_filters = [
        WebPost.author_id == user_id,
        WebPost.is_deleted == False,
        WebPost.post_type != "member_joined",
    ]
    if not include_private:
        post_filters.append(WebPost.is_hidden == False)
    posts_query = db.query(WebPost).filter(*post_filters)
    post_count = posts_query.count()
    posts = (
        posts_query
        .order_by(WebPost.created_at.desc())
        .limit(limit)
        .all()
    )
    for post in posts:
        title = post.game_tag_name or {
            "image": "Shared a photo",
            "video_embed": "Shared a video",
            "game_tag": "Shared a game update",
        }.get(post.post_type, "Shared a post")
        status = "Hidden" if post.is_hidden else "Published"
        items.append(_item(
            kind="posts",
            label="Post",
            title=title,
            timestamp=post.created_at,
            url=_post_url(post),
            excerpt=post.content,
            game=post.game_tag_name,
            status=status,
            engagement=f"{post.like_count or 0} likes · {post.comment_count or 0} comments",
            icon="fa-paper-plane",
            color="text-indigo-400",
        ))

    comment_filters = [
        WebComment.author_id == user_id,
        WebComment.is_deleted == False,
        WebPost.is_deleted == False,
        WebPost.post_type != "member_joined",
    ]
    if not include_private:
        comment_filters.append(WebPost.is_hidden == False)
    comments_query = (
        db.query(WebComment, WebPost)
        .join(WebPost, WebPost.id == WebComment.post_id)
        .filter(*comment_filters)
    )
    social_comment_count = comments_query.count()
    comments = (
        comments_query
        .order_by(WebComment.created_at.desc())
        .limit(limit)
        .all()
    )
    for comment, post in comments:
        items.append(_item(
            kind="comments",
            label="Comment",
            title=f"Commented on {post.game_tag_name or 'a community post'}",
            timestamp=comment.created_at,
            url=f"{_post_url(post)}#comment-{comment.id}" if post.public_id else _post_url(post),
            excerpt=comment.content,
            game=post.game_tag_name,
            engagement=f"{comment.like_count or 0} likes",
            icon="fa-comment",
            color="text-sky-400",
        ))

    lfg_filters = [WebLFGGroup.creator_id == user_id]
    if not include_private:
        lfg_filters.append(WebLFGGroup.allow_network_discovery == True)
    groups_query = db.query(WebLFGGroup).filter(*lfg_filters)
    group_count = groups_query.count()
    groups = (
        groups_query
        .order_by(WebLFGGroup.created_at.desc())
        .limit(limit)
        .all()
    )
    for group in groups:
        items.append(_item(
            kind="groups",
            label="LFG Group",
            title=group.title,
            timestamp=group.created_at,
            url=f"/lfg/{group.share_token or group.id}/",
            excerpt=group.description,
            game=group.game_name,
            status=(group.status or "open").replace("_", " ").title(),
            engagement=f"{group.current_size or 0}/{group.group_size or 0} players",
            manage_url=f"/lfg/{group.id}/edit/" if include_private else "",
            icon="fa-users",
            color="text-emerald-400",
        ))

    article_filters = [WebArticle.author_id == user_id]
    if not include_private:
        article_filters.extend([
            WebArticle.is_published == True,
            WebArticle.is_hidden == False,
        ])
    articles_query = db.query(WebArticle).filter(*article_filters)
    article_count = articles_query.count()
    articles = (
        articles_query
        .order_by(WebArticle.updated_at.desc())
        .limit(limit)
        .all()
    )
    for article in articles:
        public_url = f"/blog/{article.slug}/"
        items.append(_item(
            kind="guides",
            label=article.category.replace("_", " ").title(),
            title=article.title,
            timestamp=article.published_at or article.updated_at or article.created_at,
            url=public_url if article.is_published else f"/blog/{article.slug}/edit/",
            excerpt=article.summary,
            game=article.game_tag_name,
            status="Hidden" if article.is_hidden else ("Published" if article.is_published else "Draft"),
            engagement=f"{article.view_count or 0} views · {article.comment_count or 0} comments",
            manage_url=f"/blog/{article.slug}/edit/" if include_private else "",
            icon="fa-newspaper",
            color="text-rose-400",
        ))

    article_comments_query = (
        db.query(WebArticleComment, WebArticle)
        .join(WebArticle, WebArticle.id == WebArticleComment.article_id)
        .filter(
            WebArticleComment.author_id == user_id,
            WebArticleComment.is_deleted == False,
            WebArticle.is_published == True,
            WebArticle.is_hidden == False,
        )
    )
    article_comment_count = article_comments_query.count()
    article_comments = (
        article_comments_query
        .order_by(WebArticleComment.created_at.desc())
        .limit(limit)
        .all()
    )
    for comment, article in article_comments:
        items.append(_item(
            kind="comments",
            label="Article Comment",
            title=f"Commented on {article.title}",
            timestamp=comment.created_at,
            url=f"/blog/{article.slug}/#comments",
            excerpt=comment.content,
            game=article.game_tag_name,
            engagement=f"{comment.like_count or 0} likes",
            icon="fa-comment",
            color="text-sky-400",
        ))

    ffxiv_filters = [WebFfxivGuide.author_id == user_id]
    if not include_private:
        ffxiv_filters.extend([
            WebFfxivGuide.is_published == True,
            WebFfxivGuide.is_hidden == False,
        ])
    ffxiv_guides_query = db.query(WebFfxivGuide).filter(*ffxiv_filters)
    ffxiv_guide_count = ffxiv_guides_query.count()
    ffxiv_guides = (
        ffxiv_guides_query
        .order_by(WebFfxivGuide.updated_at.desc())
        .limit(limit)
        .all()
    )
    for guide in ffxiv_guides:
        items.append(_item(
            kind="guides",
            label="FFXIV Guide",
            title=guide.title,
            timestamp=guide.updated_at or guide.created_at,
            url=f"/ffxiv/tools/job-guides/guide/{guide.slug}/",
            excerpt=guide.summary,
            game="Final Fantasy XIV",
            status="Hidden" if guide.is_hidden else ("Published" if guide.is_published else "Draft"),
            engagement=f"{guide.like_count or 0} likes · {guide.view_count or 0} views",
            manage_url=f"/ffxiv/tools/job-guides/guide/{guide.slug}/edit/" if include_private else "",
            icon="fa-book-open",
            color="text-violet-400",
        ))

    ffxiv_comments_query = (
        db.query(WebFfxivGuideComment, WebFfxivGuide)
        .join(WebFfxivGuide, WebFfxivGuide.id == WebFfxivGuideComment.guide_id)
        .filter(
            WebFfxivGuideComment.author_id == user_id,
            WebFfxivGuideComment.is_deleted == False,
            WebFfxivGuide.is_published == True,
            WebFfxivGuide.is_hidden == False,
        )
    )
    ffxiv_comment_count = ffxiv_comments_query.count()
    ffxiv_comments = (
        ffxiv_comments_query
        .order_by(WebFfxivGuideComment.created_at.desc())
        .limit(limit)
        .all()
    )
    for comment, guide in ffxiv_comments:
        items.append(_item(
            kind="comments",
            label="Guide Comment",
            title=f"Commented on {guide.title}",
            timestamp=comment.created_at,
            url=f"/ffxiv/tools/job-guides/guide/{guide.slug}/#comments",
            excerpt=comment.body,
            game="Final Fantasy XIV",
            engagement=f"{comment.like_count or 0} likes",
            icon="fa-comment",
            color="text-sky-400",
        ))

    public_clause = "" if include_private else "AND is_public=1"
    build_count = 0
    for table, mode, mode_label in (
        ("sl_er_builds", "elden_ring", "Elden Ring"),
        ("sl_err_builds", "err", "Elden Ring Reforged"),
    ):
        build_count += _optional_scalar(db, f"""
            SELECT COUNT(*) FROM {table}
            WHERE user_id=:uid {public_clause}
        """, {"uid": user_id}, f"{mode_label} builds")
        rows = _optional_rows(db, f"""
            SELECT name, description, total_level, playstyle_tag, is_public,
                   upvotes, share_token, created_at, updated_at
            FROM {table}
            WHERE user_id=:uid {public_clause}
            ORDER BY updated_at DESC LIMIT :lim
        """, {"uid": user_id, "lim": limit}, f"{mode_label} builds")
        for row in rows:
            view_url = f"/soulslike/builder/?view={row[6]}&game={mode}"
            items.append(_item(
                kind="builds",
                label="SoulsLike Build",
                title=row[0],
                timestamp=row[8] or row[7],
                url=view_url,
                excerpt=row[1],
                game=mode_label,
                status="Public" if row[4] else "Private",
                engagement=f"Level {row[2] or 1} · {row[5] or 0} upvotes",
                manage_url="/soulslike/my-builds/" if include_private else "",
                icon="fa-shield-halved",
                color="text-amber-400",
            ))

    run_clause = "" if include_private else "AND is_public=1"
    run_count = _optional_scalar(db, f"""
        SELECT COUNT(*) FROM sl_collection_sessions
        WHERE user_id=:uid {run_clause}
    """, {"uid": user_id}, "SoulsLike runs")
    runs = _optional_rows(db, f"""
        SELECT session_token, build_name, game, game_mode, started_at, ended_at,
               death_count, is_public
        FROM sl_collection_sessions
        WHERE user_id=:uid {run_clause}
        ORDER BY started_at DESC LIMIT :lim
    """, {"uid": user_id, "lim": limit}, "SoulsLike runs")
    for row in runs:
        game_label = "Elden Ring Reforged" if row[3] == "err" else (row[2] or "SoulsLike")
        items.append(_item(
            kind="runs",
            label="SoulsLike Run",
            title=row[1] or "Untitled Run",
            timestamp=row[4],
            url=f"/soulslike/runs/{row[0]}/",
            game=game_label,
            status="Active" if row[5] is None else "Completed",
            engagement=f"{row[6] or 0} deaths",
            manage_url="/soulslike/runs/" if include_private else "",
            icon="fa-route",
            color="text-orange-400",
        ))

    guide_clause = "" if include_private else "AND is_published=1 AND is_hidden=0"
    sl_guide_count = _optional_scalar(db, f"""
        SELECT COUNT(*) FROM sl_guides
        WHERE author_id=:uid {guide_clause}
    """, {"uid": user_id}, "SoulsLike guides")
    sl_guide_likes = _optional_scalar(db, f"""
        SELECT COALESCE(SUM(like_count), 0) FROM sl_guides
        WHERE author_id=:uid {guide_clause}
    """, {"uid": user_id}, "SoulsLike guide likes")
    article_reactions = _optional_scalar(db, """
        SELECT COUNT(*)
        FROM web_article_reactions r
        JOIN web_articles a ON a.id=r.article_id
        WHERE a.author_id=:uid AND a.is_published=1 AND a.is_hidden=0
    """, {"uid": user_id}, "article reactions")
    sl_guides = _optional_rows(db, f"""
        SELECT title, slug, summary, game, game_mode, guide_type,
               is_published, is_hidden, like_count, comment_count, view_count,
               created_at, updated_at
        FROM sl_guides
        WHERE author_id=:uid {guide_clause}
        ORDER BY updated_at DESC LIMIT :lim
    """, {"uid": user_id, "lim": limit}, "SoulsLike guides")
    for row in sl_guides:
        items.append(_item(
            kind="guides",
            label="SoulsLike Guide",
            title=row[0],
            timestamp=row[12] or row[11],
            url=f"/soulslike/guides/{row[1]}/",
            excerpt=row[2],
            game=row[3].replace("_", " ").title() if row[3] else "SoulsLike",
            status="Hidden" if row[7] else ("Published" if row[6] else "Draft"),
            engagement=f"{row[8] or 0} likes · {row[10] or 0} views",
            manage_url=f"/soulslike/guides/{row[1]}/edit/" if include_private else "",
            icon="fa-book-open",
            color="text-violet-400",
        ))

    sl_comment_count = _optional_scalar(db, """
        SELECT COUNT(*)
        FROM sl_guide_comments c
        JOIN sl_guides g ON g.id=c.guide_id
        WHERE c.author_id=:uid AND c.is_deleted=0
          AND g.is_published=1 AND g.is_hidden=0
    """, {"uid": user_id}, "SoulsLike guide comments")
    sl_comments = _optional_rows(db, """
        SELECT c.body, c.created_at, c.like_count, g.title, g.slug, g.game
        FROM sl_guide_comments c
        JOIN sl_guides g ON g.id=c.guide_id
        WHERE c.author_id=:uid AND c.is_deleted=0
          AND g.is_published=1 AND g.is_hidden=0
        ORDER BY c.created_at DESC LIMIT :lim
    """, {"uid": user_id, "lim": limit}, "SoulsLike guide comments")
    for row in sl_comments:
        items.append(_item(
            kind="comments",
            label="Guide Comment",
            title=f"Commented on {row[3]}",
            timestamp=row[1],
            url=f"/soulslike/guides/{row[4]}/#comments",
            excerpt=row[0],
            game=row[5].replace("_", " ").title() if row[5] else "SoulsLike",
            engagement=f"{row[2] or 0} likes",
            icon="fa-comment",
            color="text-sky-400",
        ))

    if include_private:
        liked_posts = (
            db.query(WebLike, WebPost)
            .join(WebPost, WebPost.id == WebLike.post_id)
            .filter(
                WebLike.user_id == user_id,
                WebPost.is_deleted == False,
                WebPost.is_hidden == False,
                WebPost.post_type != "member_joined",
            )
            .order_by(WebLike.created_at.desc())
            .limit(limit)
            .all()
        )
        for like, post in liked_posts:
            items.append(_item(
                kind="likes",
                label="Liked Post",
                title=post.game_tag_name or "Community post",
                timestamp=like.created_at,
                url=_post_url(post),
                excerpt=post.content,
                game=post.game_tag_name,
                icon="fa-heart",
                color="text-pink-400",
            ))

    items.sort(key=lambda entry: entry["timestamp"], reverse=True)
    items = items[:limit]

    summary = {
        "posts": post_count,
        "comments": social_comment_count + article_comment_count + ffxiv_comment_count + sl_comment_count,
        "groups": group_count,
        "builds_runs": build_count + run_count,
        "guides": article_count + ffxiv_guide_count + sl_guide_count,
        "likes_received": int(
            db.query(func.coalesce(func.sum(WebPost.like_count), 0))
            .filter(
                WebPost.author_id == user_id,
                WebPost.is_deleted == False,
                WebPost.is_hidden == False,
                WebPost.post_type != "member_joined",
            )
            .scalar()
            or 0
        ) + int(
            db.query(func.coalesce(func.sum(WebFfxivGuide.like_count), 0))
            .filter(
                WebFfxivGuide.author_id == user_id,
                WebFfxivGuide.is_published == True,
                WebFfxivGuide.is_hidden == False,
            )
            .scalar()
            or 0
        ) + sl_guide_likes + article_reactions,
    }
    summary["total"] = (
        summary["posts"]
        + summary["comments"]
        + summary["groups"]
        + summary["builds_runs"]
        + summary["guides"]
    )

    return {"items": items, "summary": summary}
