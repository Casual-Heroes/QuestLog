"""Safe, free-form profile presentation without accepting arbitrary CSS."""

from __future__ import annotations

import json
import re
import time

from sqlalchemy import text


SCHEMA_VERSION = 2
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

DEFAULT_PROFILE_STYLE = {
    "theme": "midnight",
    "accent": "#8b5cf6",
    "secondary": "#22d3ee",
    "page_background": "#09090b",
    "surface": "#171717",
    "text": "#f5f5f5",
    "muted": "#a3a3a3",
    "avatar_border": "#8b5cf6",
    "avatar_glow": "#8b5cf6",
    "avatar_background": "#4f46e5",
    "avatar_shape": "squircle",
    "avatar_border_width": 4,
    "avatar_glow_strength": 12,
    "avatar_size": 80,
    "banner_height": 224,
    "banner_position": 50,
    "banner_overlay": 20,
    "banner_blur": 0,
    "card_opacity": 88,
    "card_radius": 12,
    "font": "system",
    "background_style": "gradient",
    "effect": "none",
    "motion": True,
    "compact": False,
    "show_stats": True,
    "show_hero_points": True,
    "show_legacy": True,
    "show_activity": True,
    "show_library": True,
    "show_achievements": True,
}

PROFILE_THEME_PRESETS = {
    "midnight": {
        "label": "Midnight",
        "accent": "#8b5cf6", "secondary": "#22d3ee",
        "page_background": "#09090b", "surface": "#171717",
        "text": "#f5f5f5", "muted": "#a3a3a3",
        "avatar_border": "#8b5cf6", "avatar_glow": "#8b5cf6", "avatar_background": "#4f46e5",
        "background_style": "gradient", "effect": "none",
    },
    "ember": {
        "label": "Ember",
        "accent": "#f97316", "secondary": "#facc15",
        "page_background": "#120805", "surface": "#21120d",
        "text": "#fff7ed", "muted": "#d6b9a8",
        "avatar_border": "#f97316", "avatar_glow": "#ef4444", "avatar_background": "#9a3412",
        "background_style": "gradient", "effect": "glow",
    },
    "abyss": {
        "label": "Abyss",
        "accent": "#06b6d4", "secondary": "#3b82f6",
        "page_background": "#020617", "surface": "#0f172a",
        "text": "#e0f2fe", "muted": "#94a3b8",
        "avatar_border": "#22d3ee", "avatar_glow": "#0ea5e9", "avatar_background": "#0e7490",
        "background_style": "gradient", "effect": "grid",
    },
    "verdant": {
        "label": "Verdant",
        "accent": "#22c55e", "secondary": "#a3e635",
        "page_background": "#03130b", "surface": "#102117",
        "text": "#f0fdf4", "muted": "#a7c7b0",
        "avatar_border": "#4ade80", "avatar_glow": "#22c55e", "avatar_background": "#15803d",
        "background_style": "gradient", "effect": "glow",
    },
    "royal": {
        "label": "Royal",
        "accent": "#eab308", "secondary": "#a855f7",
        "page_background": "#100b1b", "surface": "#21182f",
        "text": "#fefce8", "muted": "#c4b5d5",
        "avatar_border": "#facc15", "avatar_glow": "#a855f7", "avatar_background": "#7e22ce",
        "background_style": "gradient", "effect": "stars",
    },
    "paper": {
        "label": "Paper",
        "accent": "#b45309", "secondary": "#0f766e",
        "page_background": "#f5f0e6", "surface": "#fffaf0",
        "text": "#292524", "muted": "#78716c",
        "avatar_border": "#b45309", "avatar_glow": "#d97706", "avatar_background": "#d6d3d1",
        "background_style": "solid", "effect": "none",
    },
}

_ENUMS = {
    "theme": frozenset((*PROFILE_THEME_PRESETS, "custom")),
    "avatar_shape": frozenset(("square", "rounded", "squircle", "circle")),
    "font": frozenset(("system", "rounded", "serif", "mono")),
    "background_style": frozenset(("solid", "gradient", "banner")),
    "effect": frozenset(("none", "glow", "grid", "stars")),
}
_COLORS = frozenset((
    "accent", "secondary", "page_background", "surface", "text", "muted",
    "avatar_border", "avatar_glow", "avatar_background",
))
_RANGES = {
    "avatar_border_width": (0, 8),
    "avatar_glow_strength": (0, 32),
    "avatar_size": (64, 128),
    "banner_height": (112, 320),
    "banner_position": (0, 100),
    "banner_overlay": (0, 80),
    "banner_blur": (0, 12),
    "card_opacity": (55, 100),
    "card_radius": (0, 28),
}
_BOOLEANS = frozenset((
    "motion", "compact", "show_stats", "show_hero_points", "show_legacy",
    "show_activity", "show_library", "show_achievements",
))


def _rgba(hex_color, opacity):
    value = hex_color.lstrip("#")
    red, green, blue = (int(value[index:index + 2], 16) for index in (0, 2, 4))
    return f"rgba({red}, {green}, {blue}, {opacity / 100:.2f})"


def normalize_profile_style(value):
    """Return a complete, bounded style document suitable for CSS variables."""
    raw = value if isinstance(value, dict) else {}
    clean = dict(DEFAULT_PROFILE_STYLE)
    for key in _COLORS:
        candidate = str(raw.get(key) or "").strip()
        if _HEX.fullmatch(candidate):
            clean[key] = candidate.lower()
    for key, choices in _ENUMS.items():
        candidate = str(raw.get(key) or "").strip().lower()
        if candidate in choices:
            clean[key] = candidate
    for key, (minimum, maximum) in _RANGES.items():
        try:
            clean[key] = max(minimum, min(maximum, int(raw.get(key))))
        except (TypeError, ValueError):
            pass
    for key in _BOOLEANS:
        if key in raw:
            clean[key] = raw[key] is True
    clean["surface_rgba"] = _rgba(clean["surface"], clean["card_opacity"])
    clean["page_background_rgba"] = _rgba(clean["page_background"], 94)
    clean["banner_overlay_alpha"] = f"{clean['banner_overlay'] / 100:.2f}"
    return clean


def _upgrade_profile_style(value, schema_version):
    """Carry old defaults forward without overriding deliberate new choices."""
    raw = dict(value) if isinstance(value, dict) else {}
    try:
        version = int(schema_version or 0)
    except (TypeError, ValueError):
        version = 0
    if version < 2 and raw.get("banner_height") == 144:
        raw["banner_height"] = DEFAULT_PROFILE_STYLE["banner_height"]
    return raw


def public_theme_presets():
    return {
        key: {**value, "theme": key}
        for key, value in PROFILE_THEME_PRESETS.items()
    }


def _table_ready(db):
    return bool(db.execute(text(
        "SELECT COUNT(*) FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA=DATABASE() "
        "AND TABLE_NAME='web_profile_customizations'"
    )).scalar())


def load_profile_style(db, user_id):
    if not _table_ready(db):
        return normalize_profile_style(None)
    row = db.execute(text(
        "SELECT schema_version, config_json FROM web_profile_customizations "
        "WHERE user_id=:user_id LIMIT 1"
    ), {"user_id": int(user_id)}).first()
    try:
        value = json.loads(row[1]) if row and row[1] else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        value = {}
    return normalize_profile_style(_upgrade_profile_style(value, row[0] if row else 0))


def save_profile_style(db, user_id, value):
    if not _table_ready(db):
        raise RuntimeError("Profile customization storage is not installed")
    clean = normalize_profile_style(value)
    durable = {key: clean[key] for key in DEFAULT_PROFILE_STYLE}
    db.execute(text(
        "INSERT INTO web_profile_customizations "
        "(user_id, schema_version, config_json, updated_at) "
        "VALUES (:user_id, :schema_version, :config_json, :updated_at) "
        "ON DUPLICATE KEY UPDATE schema_version=VALUES(schema_version), "
        "config_json=VALUES(config_json), updated_at=VALUES(updated_at)"
    ), {
        "user_id": int(user_id),
        "schema_version": SCHEMA_VERSION,
        "config_json": json.dumps(durable, separators=(",", ":"), sort_keys=True),
        "updated_at": int(time.time()),
    })
    # Avatar identity appears throughout QuestLog. Mirror only the bounded
    # presentation values needed by list/card serializers so those pages do
    # not perform a customization lookup per user.
    db.execute(text(
        "UPDATE web_users SET profile_avatar_border=:border, "
        "profile_avatar_glow=:glow, "
        "profile_avatar_border_width=:border_width, "
        "profile_avatar_glow_strength=:glow_strength WHERE id=:user_id"
    ), {
        "border": clean["avatar_border"],
        "glow": clean["avatar_glow"],
        "border_width": clean["avatar_border_width"],
        "glow_strength": clean["avatar_glow_strength"],
        "user_id": int(user_id),
    })
    return clean
