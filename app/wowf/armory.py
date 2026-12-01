"""Public Forever Armory snapshots for a character selected through Battle.net."""

import hashlib
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

import requests
from django.core.cache import cache

from .battlenet import (
    BattleNetUnavailable,
    OAUTH_ORIGIN,
    REGIONS,
    _read_json,
    client_credentials,
)

ARMORY_ORIGIN = "https://worldofwarcraft.blizzard.com"
RENDER_ORIGIN = "https://render.worldofwarcraft.com"


def _character_path(character):
    region = character.get("region")
    name = character.get("name", "")
    parts = name.split() if isinstance(name, str) else []
    if region not in REGIONS or len(parts) != 2 or any(
        not 1 <= len(part) <= 64 or not part.isalpha() for part in parts
    ):
        return None
    return region, quote("-".join(part.lower() for part in parts), safe="-")


def armory_url(character):
    path = _character_path(character)
    if path:
        region, slug = path
        return f"{ARMORY_ORIGIN}/en-us/forever/{region}/armory/character/{slug}"
    return ""


def _label(value, limit=150):
    return value if isinstance(value, str) and 1 <= len(value) <= limit and value.isprintable() else ""


def _nested_label(value):
    return _label(value.get("name")) if isinstance(value, dict) else ""


def _rows(value, limit=40):
    if isinstance(value, list):
        return (row for row in value[:limit] if isinstance(row, dict))
    return ()


def _portrait(media):
    assets = list(_rows(media.get("assets")))
    for kind in ("main-raw", "avatar", "main-sd-raw", "avatar-sd"):
        for asset in assets:
            url = asset.get("value")
            if asset.get("key") != kind or not isinstance(url, str) or len(url) > 2048:
                continue
            try:
                parts = urlsplit(url)
            except ValueError:
                continue
            if parts.scheme == "https" and parts.netloc == "render.worldofwarcraft.com" and parts.path.startswith("/"):
                return url
    return ""


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _number(value):
    if type(value) in (int, float) and -10**12 <= value <= 10**12 and math.isfinite(value):
        return value
    return None


def _display(value):
    data = _mapping(value)
    return _label(data.get("display_string") or _mapping(data.get("display")).get("display_string"))


def _gear(equipment):
    items = []
    for row in _rows(equipment.get("equipped_items")):
        slot = _nested_label(row.get("slot"))
        name = _label(row.get("name"))
        if not slot or not name:
            continue
        quality = _mapping(row.get("quality"))
        weapon = _mapping(row.get("weapon"))
        fields = (
            *(weapon.get(key) for key in ("damage", "attack_speed", "dps")),
            *(row.get(key) for key in ("armor", "shield_block", "durability")),
            _mapping(row.get("requirements")).get("level"),
        )
        details = [text for field in fields if (text := _display(field))]
        for key in ("stats", "enchantments"):
            details.extend(text for stat in _rows(row.get(key)) if (text := _display(stat)))
        if binding := _nested_label(row.get("binding")):
            details.append(binding)
        items.append({
            "slot": slot, "slot_type": _label(_mapping(row.get("slot")).get("type")),
            "name": name, "quality": _label(quality.get("name")),
            "quality_type": _label(quality.get("type")).lower(),
            "level": _number(_mapping(row.get("level")).get("value")),
            "kind": _nested_label(row.get("item_subclass")), "details": details,
        })
    order = ("HEAD", "NECK", "SHOULDER", "BACK", "CHEST", "SHIRT", "TABARD", "WRIST", "HANDS",
             "WAIST", "LEGS", "FEET", "FINGER_1", "FINGER_2", "TRINKET_1", "TRINKET_2",
             "MAIN_HAND", "OFF_HAND", "RANGED")
    slots = {slot: index for index, slot in enumerate(order)}
    return sorted(items, key=lambda item: slots.get(item["slot_type"], len(slots)))


def _statistics(stats):
    sections = (
        ("Attributes", (("Strength", "strength"), ("Agility", "agility"), ("Stamina", "stamina"),
                        ("Intellect", "intellect"), ("Spirit", "spirit"))),
        ("Offense", (("Attack power", "attack_power"), ("Main-hand DPS", "main_hand_dps"),
                     ("Melee crit", "melee_crit", "%"), ("Melee hit", "melee_hit", "%"),
                     ("Spell power", "spell_power"), ("Spell crit", "spell_crit", "%"),
                     ("Ranged attack power", "ranged_attack_power"))),
        ("Defense", (("Armor", "armor"), ("Defense skill", "defense"), ("Dodge", "dodge", "%"),
                     ("Parry", "parry", "%"), ("Block", "block", "%"))),
        ("Resistances", (("Arcane", "arcane_resistance"), ("Fire", "fire_resistance"),
                         ("Frost", "frost_resistance"), ("Nature", "nature_resistance"),
                         ("Shadow", "shadow_resistance"))),
    )
    groups = []
    for title, fields in sections:
        values = []
        for label, field, *unit in fields:
            value = stats.get(field)
            if isinstance(value, dict):
                value = value.get("effective", value.get("value"))
            if (number := _number(value)) is not None:
                values.append({"label": label, "value": f"{number:,.2f}".rstrip("0").rstrip(".") + "".join(unit)})
        if values:
            groups.append({"title": title, "values": values})
    return groups


def _specializations(payload):
    return [
        {"name": _nested_label(spec.get("specialization")), "points": _number(spec.get("spent_points")),
         "talents": [
             {"name": _nested_label(row.get("talent")), "rank": _number(row.get("talent_rank")),
              "description": _label(_mapping(row.get("spell_tooltip")).get("description"), limit=1200)}
             for row in _rows(spec.get("talents")) if _nested_label(row.get("talent"))
         ]}
        for group in _rows(payload.get("specialization_groups"))
        for spec in _rows(group.get("specializations")) if _nested_label(spec.get("specialization"))
    ]


def _professions(payload):
    return [
        {"name": _nested_label(row.get("profession")), "category": title,
         "tiers": [
             {"name": _nested_label(tier.get("tier")), "skill": _number(tier.get("skill_points")),
              "maximum": _number(tier.get("max_skill_points")),
              "recipes": [name for recipe in _rows(tier.get("known_recipes"), limit=250)
                          if (name := _nested_label(recipe))]}
             for tier in _rows(row.get("tiers"))
         ]}
        for key, title in (("primaries", "Primary"), ("secondaries", "Secondary"))
        for row in _rows(payload.get(key)) if _nested_label(row.get("profession"))
    ]


def _read_profile(session, origin, suffix, region, token, expected_id):
    with session.get(
        origin + suffix, params={"namespace": f"profile-forever-{region}", "locale": "en_US"},
        headers={"Authorization": f"Bearer {token}"}, stream=True, timeout=(2, 3),
        allow_redirects=False,
    ) as response:
        payload = _read_json(response)
    identity = payload.get("character") if suffix else payload
    if identity is None and suffix in ("/collections/mounts", "/collections/pets"):
        # Blizzard's collection responses identify the character by their canonical self URL.
        self_url = _mapping(_mapping(payload.get("_links")).get("self")).get("href")
        if self_url == f"{origin}{suffix}?namespace=profile-forever-{region}":
            return payload
    if not isinstance(identity, dict) or type(identity.get("id")) is not int or identity["id"] != expected_id:
        raise BattleNetUnavailable()
    return payload


def _fetch_snapshot(credentials, region, slug, expected_id):
    origin = f"https://{region}.api.blizzard.com/profile/wow/character/{slug}"
    with requests.Session() as session:
        session.trust_env = False
        with session.post(
            OAUTH_ORIGIN + "/token", auth=credentials,
            data={"grant_type": "client_credentials"}, stream=True,
            timeout=(2, 3), allow_redirects=False,
        ) as response:
            token = _read_json(response).get("access_token")
        if not isinstance(token, str) or not token or len(token) > 4096 or any(
            not 33 <= ord(char) <= 126 for char in token
        ):
            raise BattleNetUnavailable()
        profile = _read_profile(session, origin, "", region, token, expected_id)

    def optional(suffix):
        try:
            with requests.Session() as session:
                session.trust_env = False
                return _read_profile(session, origin, suffix, region, token, expected_id)
        except (BattleNetUnavailable, requests.RequestException, ValueError, RecursionError):
            return {}

    # These are fixed profile endpoints. No URLs supplied by the payload are fetched.
    endpoints = ("/character-media", "/equipment", "/specializations", "/statistics",
                 "/professions", "/reputations", "/pvp-summary", "/collections/mounts", "/collections/pets")
    with ThreadPoolExecutor(max_workers=5) as fetchers:
        media, gear, talents, stats, professions, reputation, pvp, mounts, pets = fetchers.map(optional, endpoints)

    snapshot = {
        "class_name": _nested_label(profile.get("character_class")),
        "race": _nested_label(profile.get("race")),
        "faction": _nested_label(profile.get("faction")),
        "ruleset": _nested_label(profile.get("ruleset")),
        "guild": _nested_label(profile.get("guild")),
        "portrait": _portrait(media),
        "updated_at": datetime.now(timezone.utc),
        "gear": _gear(gear),
        "statistics": _statistics(stats),
        "power_name": _nested_label(stats.get("power_type")),
        "health": _number(stats.get("health")),
        "power": _number(stats.get("power")),
        "specializations": _specializations(talents),
        "professions": _professions(professions),
        "reputation": [
            {"name": _nested_label(row.get("faction")), "standing": _label(standing.get("name")),
             "progress": _number(standing.get("value")), "maximum": _number(standing.get("max"))}
            for row in _rows(reputation.get("reputations"), limit=250)
            if _nested_label(row.get("faction")) and (standing := _mapping(row.get("standing")))
        ],
        "pvp": {"kills": _number(pvp.get("honorable_kills")), "rank": _number(pvp.get("pvp_rank"))},
        "mounts": [name for row in _rows(mounts.get("mounts"), limit=250)
                   if (name := _nested_label(row.get("mount")))],
        "pets": [name for row in _rows(pets.get("pets"), limit=250)
                 if (name := _label(row.get("name")) or _nested_label(row.get("species")))],
        "collections_available": bool(mounts or pets),
        "mounts_available": bool(mounts),
        "pets_available": bool(pets),
    }
    for key in ("level", "equipped_item_level"):
        value = _number(profile.get(key))
        if value is not None:
            snapshot[key] = value
    return snapshot


def character_snapshot(character):
    path = _character_path(character)
    identifier = character.get("id")
    credentials = client_credentials()
    if not path or type(identifier) is not int or identifier <= 0 or not credentials:
        return {}
    region, slug = path
    digest = hashlib.sha256(f"{region}:{identifier}:{slug}".encode()).hexdigest()
    key = "questlog:wow-forever-armory:v2:" + digest
    existing = cache.get(key)
    if existing is not None:
        return existing
    try:
        result = _fetch_snapshot(credentials, region, slug, identifier)
    except (BattleNetUnavailable, requests.RequestException, ValueError, RecursionError):
        result = {}
    cache.set(key, result, timeout=300 if result else 60)
    return result
