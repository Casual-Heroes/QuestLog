"""Authoritative domain rules for the QuestLog stream arena.

Meld is an untrusted renderer and event adapter.  It may report a platform
message, but it never chooses damage, encounter state, inventory changes, or
Hero Point awards.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import re
import time

from .stream_arena_encounters import ENCOUNTER_CATALOG


SCHEMA_VERSION = 5
SUPPORTED_PLATFORMS = frozenset({"twitch", "youtube"})
ARENA_MODES = frozenset({"souls", "horror"})
MAX_EVENT_AGE_SECONDS = 15 * 60
MAX_EVENT_FUTURE_SECONDS = 5 * 60

COMMAND_ALIASES = {
    "!qlping": "ping",
    "!attack": "attack",
    "!hit": "attack",
    "!slash": "attack",
    "!strike": "attack",
    "!cast": "cast",
    "!spell": "cast",
    "!magic": "cast",
    "!fire": "cast",
    "!roll": "dodge",
    "!dodge": "dodge",
    "!join": "join",
    "!j": "join",
    "!revive": "join",
    "!profile": "profile",
    "!inventory": "profile",
    "!inv": "profile",
    "!gear": "profile",
    "!heropoints": "points",
    "!points": "points",
    "!runes": "points",
    "!shop": "shop",
    "!store": "shop",
    "!blacksmith": "shop",
    "!spawn": "spawn",
    "!boss": "spawn",
    "!spawnboss": "spawn",
    "!scare": "scare",
    "!hunt": "hunt",
    "!ritual": "ritual",
    "!sanity": "sanity",
    "!flashlight": "flashlight",
    "!scream": "scream",
    "!footstep": "footstep",
    "!heartbeat": "heartbeat",
    "!whisper": "whisper",
    "!crow": "crow",
    "!roar": "roar",
    "!laugh": "laugh",
}

# Commands are bound to a broadcast experience before they reach gameplay,
# cooldown, Hero Point, or Chaos processing.  A small set of account/status
# commands follows the active scene but can never mutate either experience.
SOULS_COMMANDS = frozenset({"attack", "cast", "dodge", "spawn"})
ACTIVE_MODE_COMMANDS = frozenset({"join", "ping", "profile", "points", "shop"})

# Horror Live actions are Hero Point redemptions, not free combat commands.
# Their costs and Chaos weights are server-owned so chat and web buttons cannot
# author either value. Testing sessions exercise the effects without charging.
HORROR_ACTION_CATALOG = {
    "sanity": {
        "capability_id": "horror.sanity_drain", "name": "Sanity Drain",
        "description": "Distort the scene with a disorienting sanity effect.",
        "category": "visual", "icon": "fa-brain", "cost": 5, "chaos_points": 10,
        "renderer_targets": ("invocations", "curses", "banner"),
        "cooldown_seconds": 15, "effect": "sanity_drain", "duration_ms": 6500,
    },
    "scare": {
        "capability_id": "horror.trigger_scare", "name": "Trigger Scare",
        "description": "Fire one mapped Streamer.bot jump-scare action.",
        "category": "scare", "icon": "fa-ghost", "cost": 10, "chaos_points": 15,
        "renderer_targets": ("jumpscares", "banner"),
        "cooldown_seconds": 25, "effect": "trigger_scare", "duration_ms": 7000,
    },
    "ritual": {
        "capability_id": "horror.ritual_chant", "name": "Ritual Chant",
        "description": "Play the mapped ritual voice or ambient sound sequence.",
        "category": "sound", "icon": "fa-book-dead", "cost": 20, "chaos_points": 25,
        "renderer_targets": ("invocations", "banner"),
        "cooldown_seconds": 45, "effect": "ritual_chant", "duration_ms": 9000,
    },
    "hunt": {
        "capability_id": "horror.summon_hunt", "name": "Summon Hunt",
        "description": "Run the mapped high-intensity hunt or chase sequence.",
        "category": "sequence", "icon": "fa-skull", "cost": 30, "chaos_points": 40,
        "renderer_targets": ("invocations", "curses", "banner"),
        "cooldown_seconds": 90, "effect": "summon_hunt", "duration_ms": 12000,
    },
    "flashlight": {
        "capability_id": "horror.flashlight_flicker", "name": "Flicker Lights",
        "description": "Run the mapped light-flicker or blackout effect.",
        "category": "visual", "icon": "fa-lightbulb", "cost": 3, "chaos_points": 3,
        "renderer_targets": ("curses", "banner"),
        "cooldown_seconds": 12, "effect": "flashlight_flicker", "duration_ms": 4500,
    },
    "scream": {
        "capability_id": "horror.scream", "name": "Sudden Scream",
        "description": "Fire the mapped shriek or scream audio scare.",
        "category": "scare", "icon": "fa-volume-up", "cost": 15, "chaos_points": 20,
        "renderer_targets": ("jumpscares", "banner"),
        "cooldown_seconds": 35, "effect": "sudden_scream", "duration_ms": 6000,
    },
    "footstep": {
        "capability_id": "horror.footsteps", "name": "Footsteps Behind You",
        "description": "Play the mapped positional footsteps sequence.",
        "category": "sound", "icon": "fa-shoe-prints", "cost": 5, "chaos_points": 5,
        "renderer_targets": ("invocations", "banner"),
        "cooldown_seconds": 15, "effect": "footsteps", "duration_ms": 5000,
    },
    "heartbeat": {
        "capability_id": "horror.heartbeat", "name": "Rising Heartbeat",
        "description": "Build a tense heartbeat through the mapped audio action.",
        "category": "sound", "icon": "fa-heartbeat", "cost": 8, "chaos_points": 8,
        "renderer_targets": ("invocations", "banner"),
        "cooldown_seconds": 20, "effect": "heartbeat", "duration_ms": 8000,
    },
    "whisper": {
        "capability_id": "horror.whisper", "name": "Whisper in the Dark",
        "description": "Play one mapped binaural or directional whisper.",
        "category": "sound", "icon": "fa-comment-dots", "cost": 8, "chaos_points": 10,
        "renderer_targets": ("invocations", "banner"),
        "cooldown_seconds": 20, "effect": "whisper", "duration_ms": 6500,
    },
    "crow": {
        "capability_id": "horror.crow", "name": "Murder of Crows",
        "description": "Trigger the mapped crow call and apparition sequence.",
        "category": "sound", "icon": "fa-crow", "cost": 5, "chaos_points": 5,
        "renderer_targets": ("invocations", "banner"),
        "cooldown_seconds": 15, "effect": "crow", "duration_ms": 4500,
    },
    "roar": {
        "capability_id": "horror.roar", "name": "Something Roars",
        "description": "Fire the mapped creature roar and screen reaction.",
        "category": "scare", "icon": "fa-dragon", "cost": 12, "chaos_points": 15,
        "renderer_targets": ("jumpscares", "invocations", "banner"),
        "cooldown_seconds": 30, "effect": "roar", "duration_ms": 6000,
    },
    "laugh": {
        "capability_id": "horror.laugh", "name": "Unseen Laughter",
        "description": "Play the mapped unsettling laughter sequence.",
        "category": "sound", "icon": "fa-grin-squint-tears", "cost": 8, "chaos_points": 10,
        "renderer_targets": ("invocations", "banner"),
        "cooldown_seconds": 20, "effect": "laugh", "duration_ms": 6000,
    },
}

HORROR_COMMANDS = frozenset(HORROR_ACTION_CATALOG)

SOULS_MELD_INVOCATION_OVERLAY = {
    "key": "universal_souls_invocation",
    "name": "Universal Souls Invocation Engine",
    "description": (
        "Primary 1920×1080 Meld presentation layer for receipt-verified "
        "Mortal Shell II invocations."
    ),
    "url": (
        "https://elements.meldstudio.co/"
        "fdd454c6abb34f4faa130e6aa5d0697e/"
        "h69ebvd3si34i6x7/02/universal-souls-invocation-engine.html"
    ),
}

HORROR_MELD_OVERLAYS = (
    {
        "key": "invocations", "name": "Horror 3D Invocations Engine",
        "description": "Evidence tag and procedural 3D apparitions.",
        "url": "https://elements.meldstudio.co/fdd454c6abb34f4faa130e6aa5d0697e/bi4ro4o7wewv4due/horror-invocations-engine.html",
    },
    {
        "key": "curses", "name": "Horror Curses & Sabotage Engine",
        "description": "Curse and sabotage presentation layer.",
        "url": "https://elements.meldstudio.co/fdd454c6abb34f4faa130e6aa5d0697e/m8pm6grkz7sctzpl/horror-curses-engine.html",
    },
    {
        "key": "jumpscares", "name": "Horror Jumpscares & Shriek Engine",
        "description": "Full-screen jumpscares and audio stingers.",
        "url": "https://elements.meldstudio.co/fdd454c6abb34f4faa130e6aa5d0697e/j3do81a8ae3xxaus/horror-alerts-jumpscares.html",
    },
    {
        "key": "banner", "name": "The Conjuring Occult Banner & Alerts",
        "description": "Occult banners and invocation alerts.",
        "url": "https://elements.meldstudio.co/fdd454c6abb34f4faa130e6aa5d0697e/duodk47wsl04syqq/horror-banner-engine.html",
    },
    {
        "key": "relics", "name": "Crypt Relic Tracker Widget",
        "description": "Persistent Horror relic and collection tracker.",
        "url": "https://elements.meldstudio.co/fdd454c6abb34f4faa130e6aa5d0697e/sukvds8zde1gliv7/horror-relic-tracker.html",
    },
)

FORBIDDEN_AUTHORITY_FIELDS = frozenset({
    "damage",
    "damage_dealt",
    "hero_points",
    "hero_points_awarded",
    "participants",
    "reward",
    "reward_amount",
    "runes",
    "runes_awarded",
    "victory",
})

_MESSAGE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{3,180}$")
_TWITCH_USER_ID_RE = re.compile(r"^[0-9]{1,30}$")
_YOUTUBE_CHANNEL_ID_RE = re.compile(r"^UC[A-Za-z0-9_-]{20,40}$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


ITEM_CATALOG = {
    "weathered_blade": {"name": "Weathered Blade", "type": "weapon", "cost": 0, "power": 0, "description": "Starter melee weapon."},
    "glintstone_pebble": {"name": "Glintstone Pebble", "type": "spell", "cost": 0, "power": 0, "description": "Starter combat spell."},
    "cloth_tunic": {"name": "Cloth Tunic", "type": "armor", "cost": 0, "power": 0, "description": "Starter armor that absorbs one enemy strike."},
    "weathered_charm": {"name": "Weathered Hero Charm", "type": "talisman", "cost": 0, "power": 0, "description": "Starter talisman with no damage bonus."},
    "greatswords": {"name": "Starscourge Greatswords", "type": "weapon", "cost": 350, "power": 8, "description": "Heavy twin blades carrying a powerful melee bonus."},
    "ripper": {"name": "Puppet Ripper Scythe", "type": "weapon", "cost": 280, "power": 6, "description": "A fast scythe tuned for arena attacks."},
    "vibro": {"name": "CREO Vibro-Cutter", "type": "weapon", "cost": 220, "power": 5, "description": "Industrial cutting power in a compact weapon."},
    "martyr": {"name": "Martyr's Smoldering Blade", "type": "weapon", "cost": 320, "power": 7, "description": "A smoldering blade strengthened by resolve."},
    "gravity": {"name": "Gravity Well Collapser", "type": "spell", "cost": 300, "power": 10, "description": "A high-power gravity spell for difficult bosses."},
    "ichor": {"name": "Ichor Blood Needle", "type": "spell", "cost": 260, "power": 8, "description": "A precise ichor projectile with strong spell damage."},
    "feathers": {"name": "Corvus Raven Feathers", "type": "spell", "cost": 240, "power": 7, "description": "Razor feathers summoned from the plague winds."},
    "radahn_plate": {"name": "Lion Mane General Armor", "type": "armor", "cost": 400, "power": 0, "description": "Heavy armor that absorbs an incoming strike."},
    "harros": {"name": "Harros Stone-Harden Shell", "type": "armor", "cost": 340, "power": 0, "description": "A hardened shell that absorbs an incoming strike."},
    "erdtree_favor": {"name": "Erdtree's Favor", "type": "talisman", "cost": 180, "power": 2, "description": "Adds +2 power to attacks and spells."},
    "burdened_effigy": {"name": "Burdened Effigy", "type": "talisman", "cost": 240, "power": 3, "description": "Adds +3 power to attacks and spells."},
    "automaton_core": {"name": "Automaton Overclock Core", "type": "talisman", "cost": 300, "power": 4, "description": "Adds +4 power to attacks and spells."},
}


STREAM_REWARD_CATALOG = {
    "bonfire_ignition": {
        "name": "Emberwake Shrine", "cost": 20, "effect": "emberwake",
        "icon": "fa-fire", "accent": "amber", "duration_ms": 8500,
        "cooldown_seconds": 45, "rarity": "Rare", "sound_cue": "forge",
        "invocation_verb": "KINDLED",
        "tagline": "A fallen blade ignites. The whole Arena answers.",
        "description": "Drive a colossal sword into the stream as a bonfire erupts, sparks climb, and a fire shockwave rolls across the battlefield.",
    },
    "spectral_bell": {
        "name": "Wraithbell Procession", "cost": 30, "effect": "wraithbell",
        "icon": "fa-bell", "accent": "sky", "duration_ms": 9000,
        "cooldown_seconds": 60, "rarity": "Rare", "sound_cue": "bell",
        "invocation_verb": "TOLLED",
        "tagline": "The bell tolls. Restless spirits cross the veil.",
        "description": "Summon an enormous spectral bell, expanding soul-rings, and a procession of pale spirits drifting through the scene.",
    },
    "praise_the_sun": {
        "name": "Solar Ascension", "cost": 40, "effect": "solar_ascension",
        "icon": "fa-sun", "accent": "yellow", "duration_ms": 9500,
        "cooldown_seconds": 75, "rarity": "Epic", "sound_cue": "radiance",
        "invocation_verb": "ASCENDED WITH",
        "tagline": "A second sun rises and crowns its chosen hero.",
        "description": "Raise a blazing sun behind the Arena with rotating god-rays, a golden horizon, and a radiant crown reveal.",
    },
    "party_rally": {
        "name": "Oathbound War Standard", "cost": 45, "effect": "war_standard",
        "icon": "fa-flag", "accent": "purple", "duration_ms": 9500,
        "cooldown_seconds": 90, "rarity": "Epic", "sound_cue": "warhorn",
        "invocation_verb": "RAISED",
        "tagline": "Twin standards fall. The hero's oath shakes the field.",
        "description": "Unfurl towering war banners, stamp a luminous oath-sigil into the ground, and send a battlefield shockwave edge to edge.",
    },
    "victory_confetti": {
        "name": "Treasure Mimic Ambush", "cost": 50, "effect": "mimic_ambush",
        "icon": "fa-gem", "accent": "emerald", "duration_ms": 9000,
        "cooldown_seconds": 90, "rarity": "Epic", "sound_cue": "mimic",
        "invocation_verb": "UNLEASHED",
        "viewer_title": "QuestLog Harbinger",
        "tagline": "Jackpot! Wait... why does the chest have teeth?",
        "description": "Drop a glittering treasure chest onto the stream before it snaps open into a ridiculous shower of coins, teeth, and cursed loot.",
    },
    "legendary_entrance": {
        "name": "Legendary Hero Summoning", "cost": 60, "effect": "hero_summoning",
        "icon": "fa-crown", "accent": "fuchsia", "duration_ms": 10000,
        "cooldown_seconds": 120, "rarity": "Legendary", "sound_cue": "summon",
        "invocation_verb": "ENTERED THROUGH",
        "tagline": "A champion has crossed worlds to enter this battle.",
        "description": "Open a giant arcane summon seal, fire pillars of light skyward, and reveal the viewer's name as the Arena's legendary arrival.",
    },
    "ravenstorm": {
        "name": "Ravenstorm Covenant", "cost": 65, "effect": "ravenstorm",
        "icon": "fa-feather-alt", "accent": "indigo", "duration_ms": 10000,
        "cooldown_seconds": 135, "rarity": "Legendary", "sound_cue": "storm",
        "invocation_verb": "SWORE THE",
        "tagline": "Black wings blot out the sky. The covenant is watching.",
        "description": "Call a violent lightning storm as a murder of shadow-ravens tears across the screen and circles the viewer's crest.",
    },
    "blood_moon": {
        "name": "Scarlet Moon Dominion", "cost": 75, "effect": "scarlet_moon",
        "icon": "fa-moon", "accent": "red", "duration_ms": 11000,
        "cooldown_seconds": 180, "rarity": "Legendary", "sound_cue": "bloodmoon",
        "invocation_verb": "AWAKENED",
        "viewer_title": "QuestLog Harbinger",
        "tagline": "The moon turns red. Shadows kneel to its herald.",
        "description": "Raise a vast scarlet moon over a blackened horizon while crimson ash falls and an ancient dominion sigil awakens.",
    },
    "dragon_flyover": {
        "name": "Ancient Dragon Flyover", "cost": 85, "effect": "dragon_flyover",
        "icon": "fa-dragon", "accent": "orange", "duration_ms": 11000,
        "cooldown_seconds": 210, "rarity": "Mythic", "sound_cue": "dragon",
        "invocation_verb": "CALLED FORTH",
        "tagline": "A shadow crosses the realm. Then the sky catches fire.",
        "description": "Send an ancient dragon sweeping over the entire stream, banking through storm clouds before a wall of flame races beneath it.",
    },
    "celestial_bladefall": {
        "name": "Celestial Bladefall", "cost": 95, "effect": "bladefall",
        "icon": "fa-khanda", "accent": "cyan", "duration_ms": 11500,
        "cooldown_seconds": 240, "rarity": "Mythic", "sound_cue": "bladefall",
        "invocation_verb": "COMMANDED",
        "tagline": "The firmament fractures. A thousand blades answer.",
        "description": "Split the heavens with a glowing rift and rain spectral greatswords into the Arena before one colossal blade seals the invocation.",
    },
    "worldtree_bloom": {
        "name": "Worldtree: Last Bloom", "cost": 110, "effect": "worldtree",
        "icon": "fa-tree", "accent": "emerald", "duration_ms": 12000,
        "cooldown_seconds": 270, "rarity": "Mythic", "sound_cue": "worldtree",
        "invocation_verb": "RESTORED",
        "tagline": "Roots remember every hero. Tonight, the Worldtree blooms.",
        "description": "Grow a luminous worldtree from the bottom of the stream, spread its crown across the sky, and release a storm of golden leaves.",
    },
    "eclipse": {
        "name": "Eclipse: End of Grace", "cost": 125, "effect": "final_eclipse",
        "icon": "fa-circle", "accent": "slate", "duration_ms": 12000,
        "cooldown_seconds": 300, "rarity": "Relic", "sound_cue": "eclipse",
        "invocation_verb": "BECAME HERALD OF",
        "viewer_title": "QuestLog Harbinger",
        "tagline": "Light fails. Grace shatters. One name remains.",
        "description": "Trigger the ultimate Arena takeover: total darkness, a burning eclipse, cascading rune fractures, and the viewer's name revealed in relic gold.",
    },
}


ARENA_EVENT_CATALOG = {
    "gauntlet": {
        "name": "Four-Round Gauntlet",
        "short_name": "Gauntlet",
        "description": "Three escalating enemies followed by a random boss.",
        "rounds": 4,
        "difficulty": "Hard",
        "icon": "fa-layer-group",
    },
    "boss_rush": {
        "name": "Demigod Boss Rush",
        "short_name": "Boss Rush",
        "description": "Four unique bosses with rising health and no easy rounds.",
        "rounds": 4,
        "difficulty": "Brutal",
        "icon": "fa-crown",
    },
    "community_raid": {
        "name": "Community Raid",
        "short_name": "Raid",
        "description": "One empowered boss with raid health, a longer clock, and party scaling.",
        "rounds": 1,
        "difficulty": "Raid",
        "icon": "fa-users",
    },
    "elite_hunt": {
        "name": "Elite Hunt",
        "short_name": "Elite Hunt",
        "description": "Three of the strongest non-boss enemies at increasing strength.",
        "rounds": 3,
        "difficulty": "Veteran",
        "icon": "fa-crosshairs",
    },
    "chaos_marathon": {
        "name": "Chaos Marathon",
        "short_name": "Marathon",
        "description": "Six mixed encounters culminating in an empowered boss.",
        "rounds": 6,
        "difficulty": "Extreme",
        "icon": "fa-fire",
    },
}


class StreamArenaValidationError(ValueError):
    def __init__(self, code, message, status=400, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}


def normalize_arena_mode(value):
    """Return a supported scene mode or raise a stable validation error."""
    mode = str(value or "").strip().lower()
    if mode not in ARENA_MODES:
        raise StreamArenaValidationError(
            "invalid_arena_mode", "Arena mode must be 'souls' or 'horror'"
        )
    return mode


def command_arena_mode(command, active_mode):
    """Resolve the only scene in which a canonical command may execute."""
    active = normalize_arena_mode(active_mode)
    value = str(command or "").strip().lower()
    if value in SOULS_COMMANDS:
        return "souls"
    if value in HORROR_COMMANDS:
        return "horror"
    if value in ACTIVE_MODE_COMMANDS:
        return active
    raise StreamArenaValidationError(
        "unsupported_command", "That stream command is not supported"
    )


def validate_action_mode(command, active_mode, requested_mode=None):
    """Resolve and enforce scene locking for chat and authenticated buttons."""
    active = normalize_arena_mode(active_mode)
    required = command_arena_mode(command, active)
    requested = (
        normalize_arena_mode(requested_mode) if requested_mode is not None else required
    )
    if requested != required or requested != active:
        raise StreamArenaValidationError(
            "action_unavailable_in_current_mode",
            "Action unavailable in current mode",
            status=409,
            details={
                "active_mode": active,
                "action_mode": requested,
                "required_mode": required,
            },
        )
    return requested


def _iso_timestamp(value):
    raw = str(value or "").strip()
    if not raw:
        raise StreamArenaValidationError(
            "timestamp_required", "timestamp is required"
        )
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise StreamArenaValidationError(
            "invalid_timestamp", "timestamp must be ISO 8601"
        ) from exc
    if parsed.tzinfo is None:
        raise StreamArenaValidationError(
            "invalid_timestamp", "timestamp must include a timezone"
        )
    return int(parsed.timestamp()), parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_display_name(value):
    name = _CONTROL_CHARS_RE.sub("", str(value or "")).strip()
    return name[:100] or "Tarnished"


def parse_stream_command(value):
    """Return a canonical command and optional safe argument."""
    raw = str(value or "").strip().lower()
    command = COMMAND_ALIASES.get(raw)
    argument = ""
    if not command and raw.startswith("!spawn "):
        command = "spawn"
        argument = _CONTROL_CHARS_RE.sub("", raw[7:]).strip()[:80]
    return command, argument


def normalize_meld_command(payload, now=None, allow_test_identifiers=False):
    """Validate a Meld report without trusting it as provider evidence."""
    if not isinstance(payload, dict):
        raise StreamArenaValidationError(
            "invalid_json", "Request body must be a JSON object"
        )

    forbidden = sorted(FORBIDDEN_AUTHORITY_FIELDS.intersection(payload))
    if forbidden:
        raise StreamArenaValidationError(
            "authoritative_values_not_accepted",
            "Meld reports viewer intent; QuestLog calculates combat and rewards",
            details={"fields": forbidden},
        )

    platform = str(payload.get("platform") or "").strip().lower()
    if platform not in SUPPORTED_PLATFORMS:
        raise StreamArenaValidationError(
            "unsupported_platform", "Only Twitch is enabled in the first release"
        )

    platform_user_id = str(payload.get("platform_user_id") or "").strip()
    is_test_identity = (
        allow_test_identifiers
        and platform == "twitch"
        and platform_user_id == "TEST_USER"
    )
    if (
        platform == "twitch"
        and not _TWITCH_USER_ID_RE.fullmatch(platform_user_id)
        and not is_test_identity
    ):
        raise StreamArenaValidationError(
            "invalid_platform_user_id", "platform_user_id must be a Twitch user ID"
        )
    if platform == "youtube" and not _YOUTUBE_CHANNEL_ID_RE.fullmatch(platform_user_id):
        raise StreamArenaValidationError(
            "invalid_platform_user_id", "platform_user_id must be a YouTube channel ID"
        )

    message_id = str(
        payload.get("message_id") or payload.get("event_id") or ""
    ).strip()
    prefix = f"{platform}:"
    if message_id.lower().startswith(prefix):
        message_id = message_id[len(prefix):]
    if is_test_identity and message_id.lower() in {"undefined", "null"}:
        message_id = ""
    is_test_event = False
    if not message_id and is_test_identity:
        preview_fingerprint = "\n".join((
            platform,
            platform_user_id,
            str(payload.get("display_name") or ""),
            str(payload.get("timestamp") or ""),
            str(payload.get("command") or payload.get("raw") or ""),
        ))
        message_id = "preview-" + hashlib.sha256(
            preview_fingerprint.encode("utf-8")
        ).hexdigest()[:32]
        is_test_event = True
    if not _MESSAGE_ID_RE.fullmatch(message_id):
        raise StreamArenaValidationError(
            "invalid_message_id", "message_id must be a stable platform message ID"
        )

    command_raw = payload.get("command") or payload.get("raw") or ""
    command, command_arg = parse_stream_command(command_raw)
    if not command:
        raise StreamArenaValidationError(
            "unsupported_command", "That stream command is not supported"
        )

    occurred_at, timestamp = _iso_timestamp(payload.get("timestamp"))
    current = int(now if now is not None else time.time())
    if occurred_at < current - MAX_EVENT_AGE_SECONDS or occurred_at > current + MAX_EVENT_FUTURE_SECONDS:
        raise StreamArenaValidationError(
            "timestamp_out_of_window", "The platform message is outside the accepted delivery window"
        )

    sender_upid = str(payload.get("sender_upid") or "").strip()[:100]
    expected_upid = f"{platform_user_id};{platform.upper()}"
    if sender_upid and sender_upid.upper() != expected_upid.upper():
        raise StreamArenaValidationError(
            "identity_mismatch", "sender_upid does not match the platform identity"
        )

    return {
        "event_id": f"{platform}:{message_id}",
        "provider_message_id": message_id,
        "platform": platform,
        "platform_user_id": platform_user_id,
        "sender_upid": sender_upid or expected_upid,
        "streamer_upid": str(payload.get("streamer_upid") or "").strip()[:100],
        "display_name": _safe_display_name(payload.get("display_name")),
        "command": command,
        "command_arg": command_arg,
        "occurred_at": occurred_at,
        "timestamp": timestamp,
        "is_test_event": is_test_event,
    }


def deterministic_combat_result(secret, encounter_id, event_id, command, weapon_power=0, spell_power=0):
    """Return a stable combat roll so duplicate canvases receive one result."""
    message = f"stream-arena:{encounter_id}:{event_id}:{command}".encode("utf-8")
    digest = hmac.new(str(secret).encode("utf-8"), message, hashlib.sha256).digest()
    weapon_power = max(0, min(int(weapon_power or 0), 25))
    spell_power = max(0, min(int(spell_power or 0), 25))

    if command == "attack":
        critical = digest[0] < 64  # 25 percent
        base = (6 + digest[1] % 6) if critical else (3 + digest[1] % 3)
        return {"command": command, "damage": base + weapon_power, "critical": critical}
    if command == "cast":
        return {"command": command, "damage": 8 + digest[1] % 6 + spell_power, "critical": False}
    if command == "dodge":
        return {"command": command, "damage": 0, "critical": False}
    return {"command": command, "damage": 0, "critical": False}


def encounter_reward_plan(participants, victory):
    """Calculate the conservative HP policy; settlement occurs elsewhere."""
    eligible = [
        row for row in participants
        if int(row.get("damage") or 0) > 0 or int(row.get("dodges") or 0) > 0
    ]
    if not victory or not eligible:
        return []
    ranked = sorted(
        eligible,
        key=lambda row: (
            -int(row.get("damage") or 0),
            str(row.get("viewer_identity_id") or row.get("web_user_id") or ""),
        ),
    )
    mvp_identity = ranked[0].get("viewer_identity_id")
    mvp_user_id = ranked[0].get("web_user_id")
    return [
        {
            "viewer_identity_id": row.get("viewer_identity_id"),
            "web_user_id": row.get("web_user_id"),
            "hero_points": 3 + (1 if (
                row.get("viewer_identity_id") == mvp_identity
                if mvp_identity is not None
                else row.get("web_user_id") == mvp_user_id
            ) else 0),
            "is_mvp": (
                row.get("viewer_identity_id") == mvp_identity
                if mvp_identity is not None
                else row.get("web_user_id") == mvp_user_id
            ),
            "status": "ready" if row.get("web_user_id") is not None else "pending_identity",
        }
        for row in eligible
    ]
