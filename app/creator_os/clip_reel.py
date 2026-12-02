"""Creator-owned browser-source reel for OBS and Meld."""

from __future__ import annotations

import random
import re
import secrets
import time

from sqlalchemy import text

from app.public_errors import PublicInputError, PublicPermissionError


CLIP_REEL_DDL = (
    """
    CREATE TABLE IF NOT EXISTS creator_clip_reel_settings (
      user_id INT NOT NULL, token VARCHAR(96) NOT NULL,
      source_mode VARCHAR(16) NOT NULL DEFAULT 'twitch',
      is_enabled TINYINT(1) NOT NULL DEFAULT 1,
      is_muted TINYINT(1) NOT NULL DEFAULT 1,
      show_attribution TINYINT(1) NOT NULL DEFAULT 1,
      fit_mode VARCHAR(16) NOT NULL DEFAULT 'contain',
      intermission_seconds TINYINT NOT NULL DEFAULT 2,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (user_id), UNIQUE KEY uq_creator_clip_reel_token (token)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_clip_reel_items (
      user_id INT NOT NULL, media_id BIGINT NOT NULL,
      is_included TINYINT(1) NOT NULL DEFAULT 1,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (user_id,media_id),
      INDEX idx_creator_clip_reel_media (media_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
)

SOURCE_MODES = {"twitch", "youtube", "both"}
FIT_MODES = {"contain", "cover"}
_EXTERNAL_ID = re.compile(r"^[A-Za-z0-9_-]{6,100}$")
_RANDOM = random.SystemRandom()
_CLIP_REEL_SCHEMA_READY = False


def clip_reel_schema_available(db):
    """Return whether both optional Clip Reel tables are installed."""
    global _CLIP_REEL_SCHEMA_READY
    if _CLIP_REEL_SCHEMA_READY:
        return True
    available = int(db.execute(text("""
        SELECT COUNT(*) FROM information_schema.tables
        WHERE table_schema=DATABASE()
          AND table_name IN (
            'creator_clip_reel_settings', 'creator_clip_reel_items'
          )
    """)).scalar() or 0) == 2
    if available:
        _CLIP_REEL_SCHEMA_READY = True
    return available


def empty_clip_reel():
    return {
        "settings": None, "items": [], "twitch_count": 0, "youtube_count": 0,
    }


def _bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _token():
    return secrets.token_urlsafe(36)


def load_clip_reel(db, user_id):
    settings = db.execute(text("""
        SELECT * FROM creator_clip_reel_settings WHERE user_id=:uid LIMIT 1
    """), {"uid": user_id}).mappings().first()
    settings = dict(settings) if settings else None
    rows = db.execute(text("""
        SELECT m.id,m.public_id,m.provider,m.asset_type,m.external_id,m.title,
               m.thumbnail_url,m.creator_name,m.duration_seconds,m.view_count,
               m.occurred_at,i.is_included
        FROM creator_media_assets m
        LEFT JOIN creator_clip_reel_items i
          ON i.user_id=m.user_id AND i.media_id=m.id
        WHERE m.user_id=:uid AND m.state!='deleted'
          AND ((m.provider='twitch' AND m.asset_type='clip') OR m.provider='youtube')
        ORDER BY COALESCE(m.occurred_at,m.created_at) DESC
    """), {"uid": user_id}).mappings().all()
    items = []
    for raw in rows:
        item = dict(raw)
        external_id = str(item.get("external_id") or "")
        if not _EXTERNAL_ID.fullmatch(external_id):
            continue
        # Twitch clips enter the reel by default. YouTube requires an explicit
        # creator choice because the Data API has no authoritative Shorts flag.
        item["included"] = bool(
            item.get("is_included") if item.get("is_included") is not None
            else item.get("provider") == "twitch"
        )
        item["provider_label"] = item["provider"].title()
        items.append(item)
    return {
        "settings": settings,
        "items": items,
        "twitch_count": sum(1 for item in items if item["provider"] == "twitch" and item["included"]),
        "youtube_count": sum(1 for item in items if item["provider"] == "youtube" and item["included"]),
    }


def save_clip_reel_settings(db, user_id, payload):
    mode = str(payload.get("source_mode") or "twitch").strip().lower()
    fit_mode = str(payload.get("fit_mode") or "contain").strip().lower()
    if mode not in SOURCE_MODES:
        raise PublicInputError("Choose Twitch, YouTube Shorts, or both.")
    if fit_mode not in FIT_MODES:
        raise PublicInputError("Choose fit to screen or fill screen.")
    try:
        gap = max(0, min(10, int(payload.get("intermission_seconds") or 0)))
    except (TypeError, ValueError) as exc:
        raise PublicInputError("The pause between clips must be 0 to 10 seconds.") from exc
    current = db.execute(text("""
        SELECT token FROM creator_clip_reel_settings WHERE user_id=:uid LIMIT 1
    """), {"uid": user_id}).scalar()
    now = int(time.time())
    token = current or _token()
    values = {
        "uid": user_id, "token": token, "mode": mode,
        "enabled": int(_bool(payload.get("is_enabled"), True)),
        "muted": int(_bool(payload.get("is_muted"), True)),
        "attribution": int(_bool(payload.get("show_attribution"), False)),
        "fit": fit_mode, "gap": gap, "now": now,
    }
    db.execute(text("""
        INSERT INTO creator_clip_reel_settings
          (user_id,token,source_mode,is_enabled,is_muted,show_attribution,
           fit_mode,intermission_seconds,created_at,updated_at)
        VALUES (:uid,:token,:mode,:enabled,:muted,:attribution,:fit,:gap,:now,:now)
        ON DUPLICATE KEY UPDATE source_mode=:mode,is_enabled=:enabled,
          is_muted=:muted,show_attribution=:attribution,fit_mode=:fit,
          intermission_seconds=:gap,updated_at=:now
    """), values)
    return token


def rotate_clip_reel_token(db, user_id):
    current = db.execute(text("""
        SELECT user_id FROM creator_clip_reel_settings WHERE user_id=:uid LIMIT 1
    """), {"uid": user_id}).scalar()
    if not current:
        return save_clip_reel_settings(db, user_id, {})
    token = _token()
    db.execute(text("""
        UPDATE creator_clip_reel_settings SET token=:token,updated_at=:now
        WHERE user_id=:uid
    """), {"uid": user_id, "token": token, "now": int(time.time())})
    return token


def set_clip_reel_item(db, user_id, media_id, included):
    media = db.execute(text("""
        SELECT id,provider,asset_type FROM creator_media_assets
        WHERE id=:id AND user_id=:uid AND state!='deleted'
          AND ((provider='twitch' AND asset_type='clip') OR provider='youtube')
    """), {"id": int(media_id), "uid": user_id}).mappings().first()
    if not media:
        raise PublicPermissionError("That media item is not available to this creator.")
    now = int(time.time())
    db.execute(text("""
        INSERT INTO creator_clip_reel_items
          (user_id,media_id,is_included,created_at,updated_at)
        VALUES (:uid,:media,:included,:now,:now)
        ON DUPLICATE KEY UPDATE is_included=:included,updated_at=:now
    """), {"uid": user_id, "media": media["id"],
             "included": int(_bool(included)), "now": now})
    return str(media["id"])


def set_clip_reel_collection(db, user_id, provider, included):
    provider = str(provider or "all").strip().lower()
    if provider not in {"all", "twitch", "youtube"}:
        raise PublicInputError("Choose Twitch, YouTube, or the whole collection.")
    provider_sql = ""
    values = {
        "uid": user_id, "included": int(_bool(included)),
        "now": int(time.time()),
    }
    if provider != "all":
        provider_sql = " AND m.provider=:provider"
        values["provider"] = provider
    result = db.execute(text(f"""
        INSERT INTO creator_clip_reel_items
          (user_id,media_id,is_included,created_at,updated_at)
        SELECT m.user_id,m.id,:included,:now,:now
        FROM creator_media_assets m
        WHERE m.user_id=:uid AND m.state!='deleted'
          AND ((m.provider='twitch' AND m.asset_type='clip') OR m.provider='youtube')
          {provider_sql}
        ON DUPLICATE KEY UPDATE is_included=:included,updated_at=:now
    """), values)
    return int(result.rowcount or 0)


def clip_reel_owner(db, token):
    return db.execute(text("""
        SELECT user_id FROM creator_clip_reel_settings
        WHERE token=:token AND is_enabled=1 LIMIT 1
    """), {"token": str(token or "")[:96]}).scalar()


def select_clip_reel_item(db, user_id, *, exclude=()):
    reel = load_clip_reel(db, user_id)
    settings = reel["settings"]
    if not settings or not settings.get("is_enabled"):
        return None
    mode = settings.get("source_mode") or "twitch"
    excluded = {str(value)[:32] for value in exclude if value}
    eligible = [
        item for item in reel["items"]
        if item["included"]
        and (mode == "both" or item["provider"] == mode)
        and item["public_id"] not in excluded
    ]
    if not eligible and excluded:
        eligible = [
            item for item in reel["items"]
            if item["included"] and (mode == "both" or item["provider"] == mode)
        ]
    if not eligible:
        return None
    item = dict(_RANDOM.choice(eligible))
    item["muted"] = bool(settings.get("is_muted"))
    item["show_attribution"] = bool(settings.get("show_attribution"))
    item["fit_mode"] = settings.get("fit_mode") or "contain"
    item["intermission_seconds"] = int(settings.get("intermission_seconds") or 0)
    item["duration_seconds"] = max(5, min(3600, int(item.get("duration_seconds") or 60)))
    return item
