"""Original QuestLog helpers for versioned Palworld breeding facts.

The bundled JSON contains factual parent and offspring values only. This module
does not depend on, import, or execute any third-party calculator code.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path


DATA_FILE = Path(__file__).resolve().parent / "data" / "palworld_breeding_v1_0.json"


def normalize_pal_name(value: str | None) -> str:
    """Return a stable comparison key for a displayed Pal name."""
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def normalize_gender(value: str | None) -> str:
    value = str(value or "").strip().casefold()
    return value if value in {"male", "female"} else ""


@lru_cache(maxsize=1)
def load_breeding_data() -> dict:
    with DATA_FILE.open(encoding="utf-8") as handle:
        payload = json.load(handle)

    rules = []
    for raw_rule in payload.get("special_pairs", []):
        rule = {
            "parent_a": str(raw_rule["parent_a"]).strip(),
            "parent_b": str(raw_rule["parent_b"]).strip(),
            "child": str(raw_rule["child"]).strip(),
            "gender_a": normalize_gender(raw_rule.get("gender_a")),
            "gender_b": normalize_gender(raw_rule.get("gender_b")),
        }
        rule["parent_a_key"] = normalize_pal_name(rule["parent_a"])
        rule["parent_b_key"] = normalize_pal_name(rule["parent_b"])
        rule["child_key"] = normalize_pal_name(rule["child"])
        rules.append(rule)

    payload["special_pairs"] = rules
    payload["self_only_keys"] = {
        normalize_pal_name(name) for name in payload.get("self_only", [])
    }
    return payload


def _parent_matches(rule_name: str, rule_gender: str, name: str, gender: str) -> bool:
    if normalize_pal_name(rule_name) != normalize_pal_name(name):
        return False
    return not rule_gender or rule_gender == normalize_gender(gender)


def find_special_offspring(
    parent_a: str,
    parent_b: str,
    *,
    gender_a: str | None = None,
    gender_b: str | None = None,
) -> dict | None:
    """Return a deterministic 1.0 special-pair result in either parent order."""
    data = load_breeding_data()
    for rule in data["special_pairs"]:
        direct = _parent_matches(rule["parent_a"], rule["gender_a"], parent_a, gender_a or "") \
            and _parent_matches(rule["parent_b"], rule["gender_b"], parent_b, gender_b or "")
        reverse = _parent_matches(rule["parent_a"], rule["gender_a"], parent_b, gender_b or "") \
            and _parent_matches(rule["parent_b"], rule["gender_b"], parent_a, gender_a or "")
        if direct or reverse:
            return rule.copy()

    parent_a_key = normalize_pal_name(parent_a)
    if parent_a_key and parent_a_key == normalize_pal_name(parent_b):
        if parent_a_key in data["self_only_keys"]:
            display_name = next(
                name for name in data["self_only"]
                if normalize_pal_name(name) == parent_a_key
            )
            return {
                "parent_a": display_name,
                "parent_b": display_name,
                "child": display_name,
                "gender_a": "",
                "gender_b": "",
                "parent_a_key": parent_a_key,
                "parent_b_key": parent_a_key,
                "child_key": parent_a_key,
                "self_only": True,
            }
    return None


def parent_pairs_for(child: str) -> list[dict]:
    """Return all bundled deterministic parent pairs for a target offspring."""
    child_key = normalize_pal_name(child)
    data = load_breeding_data()
    pairs = [rule.copy() for rule in data["special_pairs"] if rule["child_key"] == child_key]
    if child_key in data["self_only_keys"]:
        display_name = next(
            name for name in data["self_only"]
            if normalize_pal_name(name) == child_key
        )
        if not any(
            rule["parent_a_key"] == child_key and rule["parent_b_key"] == child_key
            for rule in pairs
        ):
            pairs.append({
                "parent_a": display_name,
                "parent_b": display_name,
                "child": display_name,
                "gender_a": "",
                "gender_b": "",
                "parent_a_key": child_key,
                "parent_b_key": child_key,
                "child_key": child_key,
                "self_only": True,
            })
    return pairs


def planner_payload(owned_stock: list[dict] | None = None) -> dict:
    """Return a JSON-safe client payload without source prose or external assets."""
    data = load_breeding_data()
    names = set(data.get("open_pairing_species", [])) | set(data.get("self_only", []))
    for rule in data["special_pairs"]:
        names.update((rule["parent_a"], rule["parent_b"], rule["child"]))

    stock = []
    for item in owned_stock or []:
        stock.append({
            "species": str(item.get("species") or "").strip(),
            "species_key": normalize_pal_name(item.get("species")),
            "gender": normalize_gender(item.get("gender")),
            "count": max(0, int(item.get("count") or 0)),
            "best_iv": max(0, int(item.get("best_iv") or 0)),
        })

    return {
        "version": data.get("version", "1.0"),
        "coverage": data.get("coverage", "special_pairs"),
        "species": sorted(names, key=str.casefold),
        "special_pairs": data["special_pairs"],
        "self_only": data.get("self_only", []),
        "open_pairing_species": data.get("open_pairing_species", []),
        "owned_stock": stock,
    }
