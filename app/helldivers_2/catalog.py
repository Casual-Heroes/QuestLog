"""Validated access to Drecq's vendored Helldivers 2 reference catalog."""

import json
from functools import lru_cache
from pathlib import Path


CATALOG_PATH = (
    Path(__file__).resolve().parent
    / "static" / "helldivers_2" / "catalog.json"
)


@lru_cache(maxsize=1)
def load_catalog():
    with CATALOG_PATH.open(encoding="utf-8") as source:
        payload = json.load(source)
    expected = {"armor", "helmets", "weapons", "throwables", "capes", "modules"}
    if not isinstance(payload, dict) or not expected.issubset(payload):
        raise ValueError("Helldivers 2 catalog is incomplete")
    for key in expected:
        if not isinstance(payload[key], list):
            raise ValueError(f"Helldivers 2 catalog field is invalid: {key}")
    return payload


@lru_cache(maxsize=1)
def gear_choices():
    catalog = load_catalog()
    weapons = catalog["weapons"]
    return {
        "armor": tuple(row["name"] for row in catalog["armor"]),
        "helmet": tuple(row["name"] for row in catalog["helmets"]),
        "cape": tuple(row["name"] for row in catalog["capes"]),
        "primary": tuple(row["name"] for row in weapons if row.get("slot") == "Primary"),
        "secondary": tuple(row["name"] for row in weapons if row.get("slot") == "Secondary"),
        "support": tuple(row["name"] for row in weapons if row.get("slot") == "Support"),
        "throwable": tuple(row["name"] for row in catalog["throwables"]),
    }


@lru_cache(maxsize=1)
def module_ids():
    return frozenset(
        upgrade["id"]
        for module in load_catalog()["modules"]
        for upgrade in module.get("upgrades", [])
    )
