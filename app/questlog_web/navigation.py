"""One server-owned navigation registry for desktop and mobile shells."""

from django.urls import reverse

from app.labs.policy import labs_user_allowed


def _item(
    key, label, route_name, icon, active_pages, *, children=(), fragment='',
    icon_url='',
):
    return {
        "key": key,
        "label": label,
        "href": f"{reverse(route_name)}{fragment}",
        "icon": icon,
        "icon_url": icon_url,
        "active_pages": tuple(active_pages),
        "children": tuple(children),
    }


def build_primary_navigation(user):
    """Build the stable player decisions and authorized conditional entries."""
    items = [
        _item(
            "my_questlog", "My QuestLog", "questlog_web_my_questlog",
            "book-open", ("my_questlog",),
        ),
        _item(
            "builds", "Builds", "questlog_web_sl_my_builds",
            "shield-halved", (
                "sl_my_builds", "soulslike_builder",
                "soulslike_mortal_shell_2_builder",
                "soulslike_mortal_shell_2_builds",
                "questlog_web_r2_my_builds", "crimson_desert_builds",
            ),
        ),
        _item(
            "journeys", "Journeys", "questlog_web_sl_runs", "route",
            ("questlog_web_sl_runs", "soulslike_run", "soulslike_journey_planner"),
        ),
        _item(
            "game_hubs", "Game Hubs", "questlog_web_game_hubs", "gamepad",
            (
                "game_hubs", "games", "soulslike_hub", "soulslike_elden_ring",
                "soulslike_err", "soulslike_wicked",
                "soulslike_mortal_shell_2", "soulslike_remnant_2",
                "mmo_hub", "wow_forever", "ffxiv", "ffxiv_tools", "survival_hub",
                "helldivers_2",
            ),
            children=(
                _item("all_hubs", "All Game Hubs", "questlog_web_game_hubs", "gamepad", ("game_hubs",)),
                _item("soulslike", "Soulslike Hub", "questlog_web_soulslike", "skull", ("soulslike_hub", "soulslike_elden_ring", "soulslike_err", "soulslike_wicked", "soulslike_mortal_shell_2", "soulslike_remnant_2")),
                _item("survival", "Survival Hub", "survival_hub", "server", ("survival_hub", "gameservers")),
                _item("mmo", "MMO Hub", "questlog_mmo_hub", "globe", ("mmo_hub", "wow_forever", "ffxiv", "ffxiv_tools")),
                _item(
                    "helldivers_2", "Helldivers 2",
                    "questlog_web_helldivers_2", "satellite-dish",
                    ("helldivers_2",),
                    icon_url="/static/helldivers_2/img/HD2.png?v=transparent-1",
                ),
            ),
        ),
        _item(
            "community", "Community", "questlog_web_feed", "users",
            (
                "feed", "lfg_browse", "lfg_create", "lfg_calendar", "lfg_my_groups",
                "communities", "community_detail", "gamer_hubs", "gamers", "creators",
                "sl_community_runs", "soulslike_builds_browse",
            ),
            children=(
                _item("posts", "Posts", "questlog_web_feed", "stream", ("feed",)),
                _item("play_together", "Play Together", "questlog_web_lfg_browse", "user-group", ("lfg_browse", "lfg_create", "lfg_calendar", "lfg_my_groups", "gamers")),
                _item("communities", "Communities", "questlog_web_communities", "shield-halved", ("communities", "community_detail")),
                _item("gamer_hubs", "Player Hubs", "gamer_hubs", "gamepad", ("gamer_hubs",)),
                _item(
                    "community_runs", "Journeys", "questlog_web_sl_community_runs",
                    "route", ("sl_community_runs",),
                ),
                _item(
                    "community_builds", "Builds", "questlog_web_sl_builds_browse",
                    "shield-halved", ("soulslike_builds_browse",),
                ),
                _item("creators", "Creators", "questlog_web_creators", "video", ("creators", "creator_studio", "creator_profile")),
            ),
        ),
        _item(
            "profile", "Profile", "questlog_web_profile", "user",
            ("profile", "settings"),
        ),
    ]
    conditional = []
    if labs_user_allowed(user):
        conditional.append(_item(
            "labs", "QuestLog Labs", "questlog_web_labs", "flask",
            ("labs", "creator_os", "learning_os", "stream_arena_control", "stream_arena_loadout"),
        ))
    if user and (bool(getattr(user, "is_admin", False)) or bool(getattr(user, "is_mod", False))):
        conditional.append(_item(
            "admin", "Admin Workspace", "questlog_web_admin", "shield",
            ("admin",),
        ))
    return {"primary": tuple(items), "conditional": tuple(conditional)}
