"""The one FFXIV navigation: main tabs, plus sibling tools on a tool page."""

from django import template
from django.urls import reverse

register = template.Library()

# (label, url name, url args, fragment)
TABS = (
    ("Overview", "ffxiv", (), ""),
    ("My Character", "ffxiv_collection", (), ""),
    ("Journey", "ffxiv_journeys", (), ""),
    ("Collections", "ffxiv_collection_catalog", (), ""),
    ("Duty clears", "ffxiv_fc", (), "#clears"),
    ("Checklist", "ffxiv_resets", (), ""),
    ("All Tools", "ffxiv_tools", (), ""),
)
TOOL_GROUPS = (
    ("My progress", (
        ("Relics", "ffxiv_relics", ()),
        ("Bestiary", "ffxiv_collection_category", ("beastmaster_bestiary",)),
        ("Deep Dungeons", "ffxiv_deep_dungeon", ()),
        ("Field Operations", "ffxiv_field_ops", ()),
        ("Triple Triad", "ffxiv_triple_triad", ()),
    )),
    ("Plan my play", (
        ("Job Guides", "ffxiv_job_guides", ()),
        ("Quests", "ffxiv_quests", ()),
        ("Items", "ffxiv_items", ()),
        ("Market Board", "ffxiv_market_board", ()),
        ("Gathering", "ffxiv_gathering", ()),
        ("Housing", "ffxiv_housing", ()),
        ("Hunt Board", "ffxiv_hunt_board", ()),
        ("Ocean Fishing", "ffxiv_ocean_fishing", ()),
    )),
    ("Play with others", (
        ("Characters", "ffxiv_characters", ()),
        ("Free Company", "ffxiv_fc", ()),
        ("Join Casual Heroes", "ffxiv_apply", ()),
    )),
)


def build_ffxiv_nav(path):
    """Mark the longest matching address, so detail pages keep their place."""
    tabs = [
        {"label": label, "path": reverse(name, args=args), "fragment": fragment}
        for label, name, args, fragment in TABS
    ]
    groups = [
        (title, [
            {"label": label, "path": reverse(name, args=args)}
            for label, name, args in tools
        ])
        for title, tools in TOOL_GROUPS
    ]
    links = tabs + [tool for _title, tools in groups for tool in tools]
    current = max(
        (link["path"] for link in links if str(path).startswith(link["path"])),
        key=len, default="",
    )
    for link in links:
        link["is_current"] = link["path"] == current
    group_title, group_tools = "", []
    if not any(tab["is_current"] for tab in tabs):
        for title, tools in groups:
            if any(tool["is_current"] for tool in tools):
                group_title, group_tools = title, tools
                tabs[-1]["is_current"] = True
    return {"tabs": tabs, "group_title": group_title, "group_tools": group_tools}


@register.simple_tag(takes_context=True)
def ffxiv_nav(context):
    request = context.get("request")
    return build_ffxiv_nav(getattr(request, "path", ""))
