"""Regulation-backed ERR boss encounter region evidence.

``GameAreaParam`` names boss reward/encounter rows as ``[area] boss``.  It is
not a replacement for the game's MSB map files, but it is authoritative enough
to correct the region attached to an encounter when the boss name can be
matched without guessing.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import unescape
from pathlib import Path
import json
import re
import unicodedata
from defusedxml import ElementTree as ET


@dataclass(frozen=True)
class BossRegionEvidence:
    param_id: int
    boss_name: str
    area: str
    location: str
    region: str


_AREA_ROW = re.compile(r"^\s*\[([^]]+)]\s*(.+?)\s*$")
_SPACE = re.compile(r"\s+")
_NON_WORD = re.compile(r"[^a-z0-9]+")


def normalized_boss_name(value: str) -> str:
    """Return a comparison key tolerant of punctuation and known labels."""
    value = unicodedata.normalize("NFKD", unescape(value or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    key = _NON_WORD.sub(" ", value.casefold()).strip()
    key = _SPACE.sub(" ", key)
    aliases = {
        "fia s champions": "fia s champion",
        "god devouring serpent rykard": "rykard lord of blasphemy",
        "godfrey first elden lord shade": "godfrey first elden lord",
        "godefroy the grafted": "godrick the reskinned",
        "mohg the omen": "mohg the omen",
        "nox swordstress nox priest": "nox swordress nok monk",
        "tree sentinel duo": "tree sentinel",
    }
    return aliases.get(key, key)


def normalized_area(value: str) -> str:
    value = unicodedata.normalize("NFKD", unescape(value or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return _SPACE.sub(" ", _NON_WORD.sub(" ", value.casefold())).strip()


def _starts(area: str, *prefixes: str) -> bool:
    key = normalized_area(area)
    return any(key.startswith(normalized_area(prefix)) for prefix in prefixes)


def canonical_region(area: str) -> str:
    """Map a GameArea label to the same high-level regions used by runs."""
    if _starts(area, "Stormveil Castle"):
        return "Stormveil Castle"
    if _starts(
        area, "Limgrave", "Stormhill", "Chapel of Anticipation",
        "Stranded Graveyard", "Murkwater", "Deathtouched Catacombs",
        "Groveside Cave", "Coastal Cave", "Highroad Cave",
        "Stormfoot Catacombs",
    ):
        return "Limgrave"
    if _starts(
        area, "Weeping Peninsula", "Morne", "Tombsward", "Impaler's",
        "Earthbore Cave",
    ):
        return "Weeping Peninsula"
    if _starts(
        area, "Liurnia", "Bellum Highway", "Academy of Raya Lucaria",
        "Road's End", "Stillwater Cave", "Lakeside Crystal Cave",
        "Academy Crystal Cave", "Black Knife Catacombs",
        "Cliffbottom Catacombs", "Raya Lucaria Crystal Tunnel",
        "Ruin-Strewn Precipice",
    ):
        return "Liurnia of the Lakes"
    if _starts(
        area, "Caelid", "Southeast Caelid", "Gael Tunnel",
        "Sellia Crystal Tunnel", "Sellia Hideaway", "Abandoned Cave",
        "Gaol Cave", "War-Dead Catacombs", "Minor Erdtree Catacombs",
    ):
        return "Caelid"
    if _starts(
        area, "Greyoll's Dragonbarrow", "Dragonbarrow Cave",
        "Divine Tower of Caelid",
    ):
        return "Dragonbarrow"
    if _starts(
        area, "Altus Plateau", "Capital Outskirts", "Old Altus Tunnel",
        "Altus Tunnel", "Wyndham Catacombs", "Sainted Hero's Grave",
        "Unsightly Catacombs", "Auriza", "Perfumer's Grotto",
        "Sage's Cave", "Divine Tower of East Altus",
    ):
        return "Altus Plateau"
    if _starts(
        area, "Mt. Gelmir", "Volcano Manor", "Volcano Cave",
        "Seethewater Cave", "Gelmir Hero's Grave",
    ):
        return "Mt. Gelmir"
    if _starts(
        area, "Leyndell", "Divine Tower of West Altus", "Stone Platform",
        "Subterranean Shunning-Grounds",
    ):
        return "Leyndell"
    if _starts(
        area, "Forbidden Lands",
        "Mountaintops of the Giants - Forbidden Lands",
        "Hidden Path to the Haligtree",
    ):
        return "Forbidden Lands"
    if _starts(
        area, "Consecrated Snowfield", "Cave of the Forlorn",
        "Yelough Anix Tunnel",
        "Mountaintops of the Giants - Consecrated Snowfield",
    ):
        return "Consecrated Snowfield"
    if _starts(
        area, "Mountaintops of the Giants", "Southeast Mountaintops",
        "Northeast Mountaintops", "Southwest Mountaintops",
        "Giant-Conquering Hero's Grave", "Giants' Mountaintop Catacombs",
        "Spiritcaller's Cave",
    ):
        return "Mountaintops of the Giants"
    if _starts(area, "Miquella's Haligtree"):
        return "Miquella's Haligtree"
    if _starts(area, "Crumbling Farum Azula"):
        return "Crumbling Farum Azula"
    if _starts(
        area, "Ainsel River", "Siofra River", "Nokron Eternal City",
        "Deeproot Depths", "Mohgwyn Palace", "Night's Sacred Ground",
        "Grand Cloister", "Hallowhorn Grounds",
    ):
        return "Underground"

    # Shadow of the Erdtree legacy dungeons remain locations. Map them to real
    # macro-regions so the run tracker does not create misleading one-boss tabs
    # named "Specimen Storehouse" or "Stone Coffin Fissure".
    shadow_regions = {
        "Abyssal Woods": ("Abyssal Woods", "Midra's Manse"),
        "Ancient Ruins of Rauh": (
            "Ancient Ruins of Rauh", "Scorpion River Catacombs",
        ),
        "Cerulean Coast": (
            "Cerulean Coast", "Stone Coffin Fissure", "Lamenter's Gaol",
        ),
        "Gravesite Plain": (
            "Gravesite Plain", "Belurat, Tower Settlement", "Enir-Ilim",
            "Belurat Gaol", "Fog Rift Catacombs", "Rivermouth Cave",
            "Dragon's Pit",
        ),
        "Hinterland": ("Hinterland",),
        "Jagged Peak": ("Jagged Peak",),
        "Scadu Altus": (
            "Scadu Altus", "Moorth Highway", "Shadow Keep",
            "Specimen Storehouse", "Finger Birthing Grounds", "Bonny Gaol",
        ),
        "Scaduview": ("Scaduview",),
    }
    for region, labels in shadow_regions.items():
        if _starts(area, *labels):
            return region
    return ""


def canonical_location(area: str) -> str:
    """Keep encounter labels readable without repeating a known region."""
    cleaned = _SPACE.sub(" ", unescape(area or "")).strip()
    if cleaned in {"Leyndell- Royal Capital", "Leyndell - Royal Capital"}:
        return "Leyndell, Royal Capital"
    if " - " in cleaned:
        prefix, detail = cleaned.split(" - ", 1)
        if canonical_region(prefix):
            return detail.strip()
    return cleaned


def corrected_registry_location(
    boss_name: str,
    current_location: str,
    current_region: str,
    evidence: BossRegionEvidence,
) -> str:
    """Improve plainly generic/bad labels without discarding useful subareas."""
    current = (current_location or "").strip()
    explicit_regulation_corrections = {
        "necromancer garris": "Sage's Cave",
        "midra lord of frenzied flame": "Midra's Manse",
    }
    boss_key = normalized_boss_name(boss_name)
    if boss_key in explicit_regulation_corrections:
        return explicit_regulation_corrections[boss_key]
    if not current:
        return evidence.location
    if normalized_area(current) in {
        normalized_area(current_region),
        "shadow of the erdtree",
    }:
        return evidence.location
    return current


def registry_key_location(boss_key: str, boss_name: str) -> str:
    """Recover the stable original location from ``Name (Location)`` keys."""
    key = (boss_key or "").strip()
    prefix = f"{(boss_name or '').strip()} ("
    if key.startswith(prefix) and key.endswith(")"):
        return key[len(prefix):-1].strip()
    return ""


def load_game_area_evidence(path: Path | str) -> list[BossRegionEvidence]:
    """Parse named boss rows from XML or the compact supplemental contract."""
    source_path = Path(path)
    evidence = []
    if source_path.suffix.casefold() == ".json":
        payload = json.loads(source_path.read_text(encoding="utf-8"))
        source_rows = (
            payload.get("boss_areas", [])
            if isinstance(payload, dict) else []
        )
        rows = (
            (int(row["param_id"]), str(row.get("area") or ""),
             str(row.get("boss_name") or ""))
            for row in source_rows
        )
    else:
        root = ET.parse(source_path).getroot()
        parsed_rows = []
        for row in root.iter("row"):
            label = unescape(row.attrib.get("paramdexName", ""))
            match = _AREA_ROW.match(label)
            if match:
                area, boss_name = (part.strip() for part in match.groups())
                parsed_rows.append((int(row.attrib["id"]), area, boss_name))
        rows = iter(parsed_rows)
    for param_id, area, boss_name in rows:
        region = canonical_region(area)
        if region:
            evidence.append(BossRegionEvidence(
                param_id=param_id,
                boss_name=boss_name,
                area=area,
                location=canonical_location(area),
                region=region,
            ))
    return evidence


def match_boss_evidence(
    boss_name: str,
    location: str,
    evidence: list[BossRegionEvidence],
    *,
    allow_unlocated_unique: bool = True,
) -> BossRegionEvidence | None:
    """Return only a unique, defensible encounter match."""
    key = normalized_boss_name(boss_name)
    candidates = [
        row for row in evidence
        if normalized_boss_name(row.boss_name) == key
    ]
    if len(candidates) == 1 and allow_unlocated_unique:
        return candidates[0]
    if not candidates:
        return None

    location_key = normalized_area(location)
    located = [
        row for row in candidates
        if location_key and (
            location_key in normalized_area(row.area)
            or normalized_area(row.location) in location_key
        )
    ]
    return located[0] if len(located) == 1 else None
