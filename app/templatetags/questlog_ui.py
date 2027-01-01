"""Shared presentation filters for internal identifiers."""

import re

from django import template


register = template.Library()

_DISPLAY_TOKENS = {
    "ai": "AI",
    "api": "API",
    "eso": "ESO",
    "ffxiv": "FFXIV",
    "hp": "HP",
    "lfg": "LFG",
    "mvp": "MVP",
    "questlog": "QuestLog",
    "rss": "RSS",
    "ui": "UI",
    "url": "URL",
    "xp": "XP",
}


@register.filter
def humanize_identifier(value):
    """Convert an internal snake/kebab identifier into display-safe text."""
    words = re.sub(r"[_-]+", " ", str(value or "")).split()
    return " ".join(
        _DISPLAY_TOKENS.get(word.lower(), word[:1].upper() + word[1:].lower())
        for word in words
    )


@register.simple_tag
def questlog_navigation(user):
    """Expose the shared server-owned desktop/mobile navigation registry."""
    from app.questlog_web.navigation import build_primary_navigation

    return build_primary_navigation(user)


@register.filter
def navigation_item_active(item, active_page):
    return str(active_page or "") in tuple(item.get("active_pages", ()))


@register.simple_tag
def game_accent_aliases():
    """Expose the title lookup to scripts that draw game cards."""
    import json

    from django.utils.safestring import mark_safe

    from app.questlog_web.game_identity import _ALIASES

    # Both sides are fixed identifiers from our own table, never user text.
    return mark_safe(json.dumps(_ALIASES, sort_keys=True))


@register.filter
def game_accent(value):
    """Return the accent class for a game title or key, or no class at all."""
    from app.questlog_web.game_identity import game_hub_key

    key = game_hub_key(value)
    return f"ql-g-{key}" if key else ""


@register.filter
def game_cover(value):
    """Return the approved local cover for a game with a QuestLog hub."""
    from app.questlog_web.game_identity import game_cover as lookup

    return lookup(value)
