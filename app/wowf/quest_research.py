"""Bounded, offline WoW Forever public quest source candidate.

This module is intentionally not registered in the research broker. It accepts
no URL, path, credential, owner, character, capture, or free-form query. Public
source facts are not character authority, live quest availability, or leveling
advice. Provider text is never returned.
"""
import hashlib
import json
import time
from pathlib import Path

from app.alfador_ai.protocol import Denied

GAME = "wow_forever"
OPERATION = "wowf-quest-lookup"
MAX_IDS = 50
MAX_RESULT = 128 * 1024
SOURCE = Path(__file__).resolve().parent / "data/forever-quest-pilot-20261118.json"
SOURCE_SHA256 = "2f002ddf8f0a1ee51509db2748b4bc2fafe112cefc4dd612e0ffbe866a05dcfd"


def argument_schema():
    integer = lambda low, high: {"type": "integer", "minimum": low, "maximum": high}
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "game": {"const": GAME},
            "client_version": {"const": "1.60.1"},
            "client_build": {"const": 70959},
            "interface": {"const": 16001},
            "locale": {"const": "enUS"},
            "ui_map_id": {"const": 1426},
            "quest_ids": {
                "type": "array", "minItems": 1, "maxItems": MAX_IDS,
                "uniqueItems": True, "items": integer(1, 10_000_000),
            },
            "player_level": integer(1, 60),
        },
        "required": ["game", "client_version", "client_build", "interface", "locale", "ui_map_id", "quest_ids", "player_level"],
    }


def validate(arguments):
    from jsonschema import Draft202012Validator
    if not isinstance(arguments, dict) or not Draft202012Validator(argument_schema()).is_valid(arguments):
        raise Denied("invalid_request")
    if type(arguments["player_level"]) is not int or any(type(value) is not int for value in arguments["quest_ids"]):
        raise Denied("invalid_request")


def _load():
    raw = SOURCE.read_bytes()
    if len(raw) > 128 * 1024:
        raise Denied("source_record_too_large", 503)
    source_digest = hashlib.sha256(raw).hexdigest()
    if source_digest != SOURCE_SHA256:
        raise Denied("release_changed", 409)
    document = json.loads(raw)
    if (document.get("schema") != "questlog.wowf.quest-source.v1"
            or document.get("release", {}).get("id") != "server-a-wowf-pilot-20261118-source01"):
        raise Denied("release_changed", 409)
    return document, source_digest


def lookup(arguments):
    validate(arguments)
    document, source_digest = _load()
    indexed = {record["quest_id"]: record for record in document["records"]}
    results = []
    for quest_id in arguments["quest_ids"]:
        record = indexed.get(quest_id)
        if record is None:
            results.append({
                "quest_id": quest_id, "status": "unknown", "reason": "not_in_pinned_pilot_source",
                "name": None, "quest_level": None, "minimum_level": None,
                "prerequisite_ids": None, "next_quest_ids": None, "zone": None,
                "reward_xp": None, "provenance": None,
            })
            continue
        if record["ui_map_id"] != arguments["ui_map_id"]:
            results.append({
                "quest_id": quest_id, "status": "unsupported", "reason": "outside_requested_zone",
                "name": None, "quest_level": None, "minimum_level": None,
                "prerequisite_ids": None, "next_quest_ids": None, "zone": None,
                "reward_xp": None, "provenance": None,
            })
            continue
        results.append({
            "quest_id": quest_id,
            "status": "ambiguous",
            "reason": "source_match_exact_client_build_unverified",
            "name": record["name"],
            "quest_level": record["quest_level"],
            "minimum_level": record["minimum_level"],
            "prerequisite_ids": record["prerequisite_ids"],
            "next_quest_ids": record["next_quest_ids"],
            "zone": {"area_id": record["area_id"], "name": record["zone_name"], "ui_map_id": record["ui_map_id"]},
            "reward_xp": {
                "source_amount": record["reward_xp_source_amount"],
                "effective_amount": None,
                "player_level": arguments["player_level"],
                "ruleset": GAME,
                "scaling": "unknown",
                "bonuses": "unknown",
                "independently_verified_for_build": False,
            },
            "provenance": {"provider": document["source"]["provider"], "source_labels": record["source_labels"]},
        })
    result = {
        "schema": "questlog.wowf.quest-lookup-result.v1",
        "game": GAME,
        "operation": OPERATION,
        "classification": "public_reference",
        "release": {**document["release"], "source_digest": source_digest},
        "source": document["source"],
        "requested_zone": {"ui_map_id": arguments["ui_map_id"]},
        "results": results,
        "complete": False,
        "live_availability": "unknown",
        "character_authority": False,
        "leveling_advice_ready": False,
        "travel_time": None,
        "objective_time": None,
        "turn_in_time": None,
        "xp_per_minute": None,
        "untrusted_data": True,
    }
    if len(json.dumps(result, separators=(",", ":"), allow_nan=False).encode()) > MAX_RESULT:
        raise Denied("response_too_large", 413)
    from .contracts import validate_result
    validate_result(result)
    return result


def execute(db, owner, row, operation, arguments):
    """Integration seam for the existing broker; registration remains absent."""
    from app.alfador_ai import research_adapters as adapters
    now = int(time.time())
    if operation != OPERATION or row.get("game") != GAME or row.get("mode") != "public" or row.get("status") != "active":
        raise Denied("unsupported_operation", 403)
    if row.get("owner_id") != owner or now >= row.get("absolute_expires_at", 0) or now - row.get("last_activity_at", 0) >= 900:
        raise Denied("invalid_token", 401)
    adapters.user(db, owner, GAME)
    expected = json.loads(row["release_json"])
    if adapters.release(db, GAME, lookup=False) != expected:
        raise Denied("release_changed", 409)
    result = lookup(arguments)
    adapters.user(db, owner, GAME)
    if adapters.release(db, GAME, lookup=False) != expected:
        raise Denied("release_changed", 409)
    return result
