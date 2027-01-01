"""Defaults for HTML links shared from QuestLog. Never fetch account data."""
from html import unescape
from re import fullmatch
from urllib.parse import quote

from django import template
from django.template.base import TextNode
from django.template.loader_tags import BLOCK_CONTEXT_KEY

register = template.Library()
ORIGIN = "https://questlog.casual-heroes.com"
LOGO = "/static/img/siteassets/ql-logo.png"
FEATURES = {
    "/soulslike/runs/": (
        "Start a Journey",
        "Choose a game, track bosses and collectibles, and plan your next objective.",
    ),
    "/soulslike/my-builds/": (
        "My Builds",
        "Organize saved builds, compare equipment and choose a loadout for your next Journey.",
    ),
    "/communities/": ("Communities", "Find gaming communities and discover their posts and events."),
    "/gamer-hubs/": ("Gamer Hubs", "Find players, discussions and events for the games you play."),
    "/lfg/": ("Find a Group", "Find players for your next dungeon, raid or game night."),
    "/creators/": ("Creators", "Discover community creators, streams and videos."),
    "/soulslike/": ("Soulslike Games", "Explore game databases, build planners and community Journeys."),
}
COVERS = {
    "elden-ring": "elden-ring.3ad82b55c246.webp",
    "elden-ring-reforged": "elden-ring-reforged.625ba6992461.webp",
    "elden-ring-convergence": "elden-ring-convergence-portrait.8283c80db9fe.webp",
    "elden-ring-vins": "elden-ring-vins-portrait.c1caf9475ec7.webp",
    "dragons-dogma-2": "dragons-dogma-2.7f4e294529b4.webp",
    "crimson-desert": "crimson-desert.e810f30e4f63.webp",
    "mortal-shell-2": "mortal-shell-ii.875a3702a2e8.webp",
    "no-rest-for-the-wicked": "no-rest-for-the-wicked.6c7fdb3cab60.webp",
    "remnant-2": "remnant-ii.e66a95c54efe.webp",
    "enshrouded": "enshrouded.bc4a047d52e7.webp",
    "wow-forever": "wow-forever.2cf400ce5136.webp",
    "ffxiv": "final-fantasy-xiv.e1a81e2676eb.webp",
    "helldivers-2": "helldivers-2.e21293659a7a.webp",
    "soulframe": "soulframe.2b5350b20e5d.webp",
}
JOURNEY_GAMES = {
    "elden_ring": ("Elden Ring", "elden-ring"),
    "err": ("Elden Ring Reforged", "elden-ring-reforged"),
    "mortal_shell_2": ("Mortal Shell II", "mortal-shell-2"),
    "remnant_2": ("Remnant II", "remnant-2"),
    "nrftw": ("No Rest for the Wicked", "no-rest-for-the-wicked"),
    "crimson_desert": ("Crimson Desert", "crimson-desert"),
    "dragons_dogma_2": ("Dragon’s Dogma 2", "dragons-dogma-2"),
    "enshrouded": ("Enshrouded", "enshrouded"),
}
# Dynamic route parameters are private unless the destination is a public page.
PUBLIC_PAGES = {
    "questlog_web_public_profile", "questlog_web_public_legacy",
    "questlog_web_public_profile_followers", "questlog_web_public_profile_following",
    "questlog_web_creator_profile", "questlog_web_post_detail",
    "questlog_web_community_detail", "questlog_web_community_detail_slug",
    "gamer_hub_detail", "gamer_hub_named_detail", "questlog_web_sl_guide_detail",
    "questlog_web_indie_game_detail",
    "questlog_web_highlight_clip", "questlog_web_eso_build_detail",
}
CATALOGS = (
    "/soulslike/database/", "/soulslike/nrftw/", "/soulslike/mortal-shell-2/",
    "/survival/enshrouded/wiki/",
)


def public_path(request, context) -> str:
    match = getattr(request, "resolver_match", None)
    if not match or not match.url_name or not hasattr(match, "kwargs"):
        return ""
    path = getattr(request, "path_info", "")
    if (not path.startswith("/") or "//" in path or any(c in path for c in "\\?#%")
            or any(part in (".", "..") for part in path.split("/")) or not path.isprintable()):
        return ""
    if match.url_name in ("questlog_web_lfg_detail", "questlog_web_lfg_detail_token"):
        # Both views expose this stable group ID. Never echo the invitation token.
        group_id = context.get("group_id")
        return f"/lfg/{group_id}/" if isinstance(group_id, int) and not isinstance(group_id, bool) and group_id > 0 else "/lfg/"
    if match.url_name == "questlog_web_stream_arena_play":
        return quote(path, safe="/-._~") if context.get("arena_session") else ""
    if match.url_name == "questlog_web_sl_run_detail":
        if context.get("is_public") is True and fullmatch(r"/soulslike/runs/public-[1-9][0-9]*/", path):
            return path
        return "/soulslike/runs/"
    if match.url_name in ("questlog_web_crimson_desert_build_detail", "questlog_web_ms2_build_detail"):
        # Only the public share identifier is routable for other players.
        if (context.get("build") or {}).get("is_public") == 1:
            return quote(path, safe="/-._~")
        return "/soulslike/my-builds/"
    if match.url_name == "questlog_web_convergence_shared_build":
        # The view requires a public, non-archived build even for owners.
        return quote(path, safe="/-._~")
    if match.url_name == "questlog_web_blog_detail":
        if getattr(request, "web_user", None) is None and not context.get("web_user"):
            return quote(path, safe="/-._~")
        return "/blog/"
    if getattr(match, "args", ()) or getattr(match, "captured_kwargs", match.kwargs):
        if any("token" in key for key in match.kwargs):
            return ""
        if match.url_name not in PUBLIC_PAGES and not path.startswith(CATALOGS):
            return ""
    return quote(path, safe="/-._~")


def page_title(context, path: str) -> str:
    # A title can contain private information. Only render variables for
    # reviewed records. Other pages may contribute literal labels.
    blocks = context.render_context.get(BLOCK_CONTEXT_KEY)
    block = blocks.get_block("title") if blocks else None
    match = context["request"].resolver_match
    if match.url_name == "questlog_web_convergence_shared_build":
        return str(context.get("label") or "Shared Build")[:110] + " | Elden Ring Convergence"
    public_record = (
        (path.startswith(CATALOGS) and not path.endswith("/search/"))
        or path.startswith("/soulslike/runs/public-")
        or match.url_name in ("questlog_web_crimson_desert_build_detail", "questlog_web_eso_build_detail")
        or (match.url_name == "questlog_web_blog_detail" and path != "/blog/")
    )
    if block and (public_record or all(isinstance(n, TextNode) for n in block.nodelist)):
        value = unescape(" ".join(block.nodelist.render(context).split()))
        if value and value != "QuestLog":
            return value[:150]
    if path.startswith(("/communities/", "/gamer-hubs/")):
        label = path.strip("/").split("/")[-1].replace("-", " ").title()
        return f"{label} Community"
    return path.strip("/").split("/")[-1].replace("-", " ").title()[:100]


@register.simple_tag(takes_context=True)
def page_preview(context) -> dict[str, str]:
    request = context.get("request")
    path = public_path(request, context)
    if not path or path == "/":
        return {}
    if path != "/lfg/" and path.startswith("/lfg/") and path.split("/")[2].isdecimal():
        title = "Play Together | QuestLog"
        description = "View the group, check open spots and plan your next game together."
    elif path in FEATURES:
        title, description = FEATURES[path]
    else:
        title = page_title(context, path)
        label = title.removesuffix(" | QuestLog").removesuffix(" - QuestLog")
        description = f"Explore {label} on QuestLog."
    if "questlog" not in title.lower():
        title += " | QuestLog"
    segments = path.strip("/").split("/")
    game = segments[2] if path.startswith("/soulslike/database/") and len(segments) > 2 else segments[0]
    if segments[0] in ("survival", "soulslike", "mmo") and game == segments[0] and len(segments) > 1:
        game = segments[1]
    game = {"err": "elden-ring-reforged", "nrftw": "no-rest-for-the-wicked"}.get(game, game)
    url = ORIGIN + path
    if path == "/soulslike/runs/" and request.path_info == path:
        selected = request.GET.getlist("game")
        if len(selected) == 1 and selected[0] in JOURNEY_GAMES:
            label, game = JOURNEY_GAMES[selected[0]]
            title = f"Start a Journey in {label} | QuestLog"
            description = f"Track bosses, collectibles and your next objective in {label}."
            url += "?game=" + selected[0]
    cover = COVERS.get(game)
    image = "/static/questlog_web/hub-covers/" + cover if cover else LOGO
    alt = game.replace("-", " ").title() + " artwork" if cover else "QuestLog Logo"
    if not cover and path.startswith("/soulslike/"):
        image, alt = "/static/img/siteassets/soulslike_hero.jpg", "QuestLog Soulslike games"
    return {
        "url": url,
        "title": title,
        "description": description,
        "image": ORIGIN + image,
        "alt": alt,
    }
