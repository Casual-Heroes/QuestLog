"""Player-facing documentation for earning QuestLog XP and Hero Points."""

from __future__ import annotations

from .helpers import XP_ACTIONS, HP_PER_LEVEL, HP_PER_THRESHOLD, XP_TO_HP_THRESHOLD
from .legacy_rewards import LEGACY_MILESTONE_HP, XP_LEVEL_MILESTONE_HP
from .stream_arena_rewards import STREAM_HP_DAILY_CAP, STREAM_HP_ENCOUNTER_CAP


_GROUPS = (
    (
        "QuestLog activity",
        "Everyday participation on QuestLog.",
        (
            ("daily_visit", "Visit QuestLog", "Awarded on your first signed-in visit each UTC day."),
            ("post", "Publish a feed post", "Create an original post in the community feed."),
            ("like", "Like another member's post", "Your own posts do not qualify."),
            ("follow", "Follow another member", "Each member can reward this only once."),
            ("share", "Share another member's post", "Your own posts do not qualify."),
            ("invite", "Invite a new member", "Awarded after the invited member verifies their account."),
            ("qc_chat", "Participate in QuestChat", "Active chat can award XP once per 60-second cooldown."),
        ),
    ),
    (
        "Publishing and Soulslike tools",
        "Create useful resources and record completed journeys.",
        (
            ("article_published", "Publish an article", "Awarded when a contributor publishes an article."),
            ("article_comment", "Comment on an article", "Leave a substantive article comment."),
            ("guide_published", "Publish a Soulslike guide", "Share a completed guide with the community."),
            ("guide_comment", "Comment on a Soulslike guide", "Discuss or help improve a published guide."),
            ("post_create", "Publish an FFXIV job guide", "Awarded for a published FFXIV guide."),
            ("comment_create", "Comment on an FFXIV guide", "Discuss a published FFXIV guide."),
            ("sl_build_create", "Save a Remnant II build", "Create a saved build in the Remnant II workshop."),
            ("sl_run_complete", "Complete a Remnant II run", "Finish and record a supported run."),
        ),
    ),
    (
        "Steam and connected communities",
        "Optional linked-account activity. Connecting Steam alone does not award XP.",
        (
            ("steam_achievement", "Unlock a tracked Steam achievement", "Requires Steam achievement tracking to be enabled."),
            ("steam_hours", "Play one tracked Steam hour", "Requires Steam playtime tracking to be enabled."),
            ("steam_game_launch", "Launch a tracked Steam game", "Requires game-status tracking; a 30-minute cooldown applies."),
            ("discord_message", "Participate in connected Discord chat", "Verified activity delivered by QuestLog Bot."),
            ("discord_media", "Share media in connected Discord", "Verified media activity delivered by QuestLog Bot."),
            ("discord_reaction", "React in connected Discord", "Verified reaction activity delivered by QuestLog Bot."),
            ("discord_voice", "Join connected Discord voice", "Verified voice activity delivered by QuestLog Bot."),
            ("discord_gaming", "Play through connected Discord", "Verified gaming activity delivered by QuestLog Bot."),
            ("fluxer_message", "Participate in connected Fluxer chat", "Verified activity delivered by the community bot."),
            ("fluxer_reaction", "React in connected Fluxer", "Verified reaction activity delivered by the community bot."),
            ("fluxer_voice", "Join connected Fluxer voice", "Verified voice activity delivered by the community bot."),
        ),
    ),
    (
        "7 Days to Die server activity",
        "Verified events from supported QuestLog-connected servers.",
        (
            ("ingame_boss_kill", "Defeat a boss", "Awarded to the killer in a supported group encounter."),
            ("ingame_boss_assist", "Assist with a boss", "Stay involved and nearby during a supported boss kill."),
            ("ingame_normal_kill", "Defeat a normal enemy", "A small, capped XP drip for ordinary enemies."),
            ("ingame_revive", "Revive another player", "Rewarded for helping a teammate back into the fight."),
            ("ingame_bloodmoon", "Survive a Blood Moon", "Awarded once per UTC day when reported by the server."),
            ("ingame_quest_complete", "Complete a quest", "Verified quest completion on a supported server."),
            ("ingame_trade", "Complete a player trade", "Verified trade activity on a supported server."),
        ),
    ),
    (
        "Final Fantasy XIV milestones",
        "One-time XP for verified Lodestone progression and achievements.",
        (
            ("ffxiv_char_linked", "Link a Lodestone character", "One-time award for a verified character link."),
            ("ffxiv_msq_complete", "Complete an expansion MSQ", "Awarded for each verified expansion milestone."),
            ("ffxiv_job_level_cap", "Reach the level cap on a job", "Awarded per verified combat job or profession."),
            ("ffxiv_all_jobs_cap", "Reach the level cap on every job", "One-time all-jobs milestone."),
            ("ffxiv_extreme_clear", "Clear an Extreme trial", "Verified endgame milestone."),
            ("ffxiv_savage_clear", "Clear a Savage raid", "Verified endgame milestone."),
            ("ffxiv_ultimate_clear", "Clear an Ultimate raid", "Verified endgame milestone."),
            ("ffxiv_criterion_savage", "Clear Criterion Savage", "Verified endgame milestone."),
            ("ffxiv_mount_50", "Collect 50 mounts", "Verified collection milestone."),
            ("ffxiv_mount_100", "Collect 100 mounts", "Verified collection milestone."),
            ("ffxiv_mount_200", "Collect 200 mounts", "Verified collection milestone."),
            ("ffxiv_mount_300", "Collect 300 mounts", "Verified collection milestone."),
            ("ffxiv_mount_all", "Collect every tracked mount", "Legendary collection milestone."),
            ("ffxiv_minion_50", "Collect 50 minions", "Verified collection milestone."),
            ("ffxiv_minion_100", "Collect 100 minions", "Verified collection milestone."),
            ("ffxiv_minion_all", "Collect every tracked minion", "Legendary collection milestone."),
            ("ffxiv_mentor", "Earn a Mentor crown", "Verified PvE or PvP Mentor milestone."),
            ("ffxiv_commendations_50", "Receive 50 commendations", "Verified community milestone."),
            ("ffxiv_commendations_500", "Receive 500 commendations", "Verified community milestone."),
            ("ffxiv_crafter_cap", "Reach the level cap on a crafter", "Awarded per verified crafting job."),
            ("ffxiv_gatherer_cap", "Reach the level cap on a gatherer", "Awarded per verified gathering job."),
            ("ffxiv_all_crafters_cap", "Reach the cap on every crafter", "One-time crafting milestone."),
            ("ffxiv_ocean_fishing_ach", "Earn an Ocean Fishing achievement", "Verified fishing milestone."),
            ("ffxiv_big_fish", "Earn a Big Fish achievement", "Verified fishing milestone."),
            ("ffxiv_triple_triad_all", "Collect every Triple Triad card", "Legendary collection milestone."),
            ("ffxiv_blue_mage_all", "Learn every Blue Mage spell", "Legendary spellbook milestone."),
            ("ffxiv_deep_dungeon_200", "Reach Deep Dungeon floor 200", "Verified solo or party milestone."),
            ("ffxiv_eureka_complete", "Complete Eureka Orthos", "Verified deep-dungeon milestone."),
        ),
    ),
)


# Historical aliases and migration-only ledger keys are deliberately omitted
# from player instructions because they are not separate actions a member can do.
_NON_PLAYER_ACTIONS = frozenset({
    "champion_sub",
    "fluxer_migration",
    "7dtd_boss_kill",
    "7dtd_boss_assist",
    "ingame_boss_solo_kill",
})


def _limit_label(daily_max):
    if daily_max is None:
        return "No QuestLog daily cap; provider cooldowns may still apply"
    if daily_max == 1:
        return "1 award per UTC day"
    return f"Up to {daily_max} awards per UTC day"


def hero_point_earning_guide():
    """Return public earning documentation backed by active reward constants."""
    documented = set()
    groups = []
    for title, description, definitions in _GROUPS:
        actions = []
        for key, label, action_description in definitions:
            config = XP_ACTIONS[key]
            documented.add(key)
            actions.append({
                "key": key,
                "label": label,
                "description": action_description,
                "xp": int(config["xp"]),
                "limit": _limit_label(config["daily_max"]),
            })
        groups.append({
            "title": title,
            "description": description,
            "actions": actions,
        })

    active = {key for key, value in XP_ACTIONS.items() if int(value["xp"]) > 0}
    undocumented = active - documented - _NON_PLAYER_ACTIONS
    if undocumented:
        raise ValueError(
            "Undocumented player XP actions: " + ", ".join(sorted(undocumented))
        )

    return {
        "xp_threshold": XP_TO_HP_THRESHOLD,
        "hp_per_threshold": HP_PER_THRESHOLD,
        "hp_per_level": HP_PER_LEVEL,
        "groups": groups,
        "stream_arena": {
            "participation": STREAM_HP_ENCOUNTER_CAP - 1,
            "mvp_bonus": 1,
            "encounter_max": STREAM_HP_ENCOUNTER_CAP,
            "daily_max": STREAM_HP_DAILY_CAP,
        },
        "level_milestones": [
            {"threshold": level, "hero_points": reward}
            for level, reward in XP_LEVEL_MILESTONE_HP.items()
        ],
        "legacy_milestones": [
            {"threshold": score, "hero_points": reward}
            for score, reward in LEGACY_MILESTONE_HP.items()
        ],
    }
