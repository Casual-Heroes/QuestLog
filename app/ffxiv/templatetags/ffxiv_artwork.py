"""Select a verified FFXIV loading scene for a page banner."""

from random import choice

from django import template
from django.templatetags.static import static

register = template.Library()
BANNER_ART = {
    "coast": "ffxiv/art/loading-2.webp",
    "valley": "ffxiv/art/loading-10.webp",
    "grove": "ffxiv/art/loading-13.webp",
}


@register.simple_tag
def ffxiv_banner_art(scene=None):
    path = BANNER_ART.get(scene) or choice(tuple(BANNER_ART.values()))
    return static(path)
