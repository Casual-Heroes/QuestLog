"""Reusable, CSP-safe avatar identity attributes."""

from django import template
from django.utils.html import format_html

register = template.Library()


def _value(user, name):
    if isinstance(user, dict):
        identity = user.get("avatar_identity") or {}
        return identity.get(name)
    return getattr(user, f"profile_avatar_{name}", None)


@register.simple_tag
def profile_avatar_attrs(user):
    """Emit validated data attributes consumed by the shared avatar renderer."""
    border = _value(user, "border")
    if not border:
        return format_html('data-profile-avatar="true"')
    glow = _value(user, "glow") or border
    width = _value(user, "border_width")
    strength = _value(user, "glow_strength")
    return format_html(
        'data-profile-avatar="true" data-avatar-border="{}" '
        'data-avatar-glow="{}" data-avatar-border-width="{}" '
        'data-avatar-glow-strength="{}"',
        border, glow, width if width is not None else 2,
        strength if strength is not None else 0,
    )
