"""Build compact, source-backed ER/ERR reference catalogs for the website."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import zipfile
import re
import xml.etree.ElementTree as ET

from django.core.management.base import BaseCommand, CommandError
from django.utils.text import slugify

from app.elden_ring.catalogs import catalog_root
from app.questlog_web.er_err_site_release import ARCHIVE_SHA256


GOODS_TYPE_LABELS = {
    0: "Usable item", 1: "Key item", 2: "Crafting material",
    3: "Remembrance", 5: "Sorcery", 7: "Spirit Ash",
    8: "Named Spirit Ash", 9: "Flask", 10: "Crystal Tear",
    11: "Reusable container", 12: "Information item",
    14: "Upgrade material", 15: "Great Rune", 16: "Incantation",
    17: "Sorcery", 18: "Incantation",
}


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _route_key(prefix, item_id, name):
    return f"{prefix}-{int(item_id)}-{slugify(name)[:90]}"


def _clean_game_text(value):
    """Render game-localization markup as readable, platform-neutral text."""
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"Examine using\s*<\?keyicon@31\?>", "Open the item to examine it.", text, flags=re.I)
    text = re.sub(r"<img\b[^>]*>", " Weapon effect: ", text, flags=re.I)
    text = re.sub(r"</?font\b[^>]*>", " ", text, flags=re.I)
    replacements = {
        "<?keyMove?>": "movement input", "<?keyControlCamera?>": "camera control",
        "<?newItemIcon?>": "new-item icon",
    }
    for token, label in replacements.items():
        text = text.replace(token, label)
    text = re.sub(r"<\?keyActName@\d+\?>", "action", text)
    text = re.sub(r"<\?keyicon@\d+\?>", "button", text)
    text = re.sub(r"<\?[^>]+\?>", "control", text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return "\n".join(lines).strip()


class Command(BaseCommand):
    help = "Generate compact ER/ERR goods, NPC, and quest-route catalogs."

    def add_arguments(self, parser):
        parser.add_argument("archive")

    def handle(self, *args, **options):
        archive = Path(options["archive"]).resolve()
        if not archive.is_file() or _sha256(archive) != ARCHIVE_SHA256:
            raise CommandError("The ER/ERR handoff archive hash is not approved.")
        legacy_data = Path(__file__).resolve().parents[2] / "questlog_web" / "data"
        reference = json.loads(
            (legacy_data / "er_map_reference_markers_v1.json").read_text(encoding="utf-8")
        )
        with zipfile.ZipFile(archive) as bundle:
            for game, source in (("elden_ring", "er"), ("err", "err")):
                output = catalog_root(game)
                output.mkdir(parents=True, exist_ok=True)
                rows = json.loads(bundle.read(f"data/{source}/items_public_v2.json"))
                spirit_hp = self._spirit_hp(bundle, source)
                event_lot_sources = self._event_lot_sources(bundle, source)
                event_locations = {}
                for edge in json.loads(bundle.read(f"data/{source}/item_lot_edges_classified.json")):
                    if (
                        edge.get("reachability") != "reachable_public"
                        or "event_award" not in (edge.get("reachable_from") or [])
                    ):
                        continue
                    locations = [
                        location for filename in sorted(event_lot_sources.get(int(edge.get("lot_id") or 0), ()))
                        if (location := self._event_map_location(filename))
                    ]
                    if locations:
                        event_locations.setdefault(edge.get("stable_item_id"), []).extend(locations)
                goods = []
                for row in rows:
                    name = str(row.get("name") or "").strip()
                    if (
                        row.get("item_type") != "goods"
                        or row.get("is_public") is not True
                        or not name or name.startswith("[ERROR]") or name == "%null%"
                    ):
                        continue
                    params = row.get("param") or {}
                    goods_type = int(params.get("goodsType") or 0)
                    goods.append({
                        "route_key": _route_key("goods", row["id"], name),
                        "stable_id": row.get("stable_id"), "id": int(row["id"]),
                        "name": name, "kind": GOODS_TYPE_LABELS.get(goods_type, "Item"),
                        "goods_type": goods_type,
                        "icon_category": "spell" if goods_type in {5, 16, 17, 18} else "item",
                        "description": _clean_game_text(row.get("description")),
                        "caption": _clean_game_text(row.get("caption")),
                        "max_quantity": int(params.get("maxNum") or 0),
                        "price": int(params.get("basicPrice") or 0),
                        "sell_value": int(params.get("sellValue") or 0),
                        "weight": params.get("weight") or 0,
                        "fp_cost": max(0, int(params.get("consumeMP") or 0)),
                        "hp_cost": max(0, int(params.get("consumeHP") or 0)),
                        "base_spirit_hp": spirit_hp.get(int(params.get("refId_default") or -1)),
                        "event_locations": event_locations.get(row.get("stable_id"), []),
                    })
                # Multiple regulation rows can expose the same player-facing
                # record. Keep one deterministic, information-rich entry so
                # search results and map links do not show internal duplicates.
                canonical = {}
                for row in goods:
                    key = " ".join(row["name"].casefold().replace("’", "'").split())
                    current = canonical.get(key)
                    score = (bool(row["caption"]), bool(row["description"]), -row["id"])
                    current_score = (
                        bool(current["caption"]), bool(current["description"]), -current["id"]
                    ) if current else None
                    if current is None or score > current_score:
                        canonical[key] = row
                goods = sorted(canonical.values(), key=lambda row: (row["name"].casefold(), row["id"]))
                self._write(output / f"{game}_goods.json", goods)

                npc_groups = {}
                for marker in reference.get("markers", []):
                    if marker.get("cat") != "npc":
                        continue
                    name = str(marker.get("name") or "").strip()
                    if not name:
                        continue
                    group = npc_groups.setdefault(name, [])
                    group.append({
                        "marker_id": str(marker.get("id") or ""),
                        "layer": {"M00": "lands_between", "M01": "underground", "M10": "shadow_realm"}.get(marker.get("master"), "lands_between"),
                        "world": {"M00": "The Lands Between", "M01": "Underground", "M10": "Realm of Shadow"}.get(marker.get("master"), "The Lands Between"),
                        "x": float(marker.get("px") or 0), "y": float(marker.get("py") or 0),
                    })
                npcs = []
                for index, (name, locations) in enumerate(sorted(npc_groups.items(), key=lambda row: row[0].casefold()), 1):
                    key = _route_key("npc", index, name)
                    npcs.append({
                        "route_key": key, "name": name, "kind": "NPC",
                        "description": f"Known map appearances for {name}.",
                        "locations": locations,
                    })
                self._write(output / f"{game}_npcs.json", npcs)
                # Quest routes come from their own reviewed handoff. A catalog
                # refresh must never erase that independently versioned data.
                quest_path = output / f"{game}_quests.json"
                quest_count = 0
                if quest_path.is_file():
                    existing = json.loads(quest_path.read_text(encoding="utf-8"))
                    quest_rows = existing.get("records", []) if isinstance(existing, dict) else existing
                    quest_count = len(quest_rows) if isinstance(quest_rows, list) else 0
                self.stdout.write(self.style.SUCCESS(
                    f"{game}: {len(goods)} goods, {len(npcs)} NPCs, {quest_count} preserved quest routes"
                ))

    @staticmethod
    def _write(path, value):
        path.write_text(
            json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )

    @staticmethod
    def _event_lot_sources(bundle, source):
        files = (
            ("event_item_lot_awards.json", "event_file"),
            ("event_rewards_expanded.json", "source_file"),
        ) if source == "er" else (
            ("event_item_lot_awards_complete.json", "event_file"),
            ("event_parameterized_awards_resolved.json", "event_file"),
        )
        result = {}
        for filename, source_key in files:
            path = f"data/{source}/{filename}"
            try:
                rows = json.loads(bundle.read(path))
            except KeyError:
                continue
            for row in rows:
                lot_id = row.get("item_lot")
                filename_value = str(row.get(source_key) or "")
                if isinstance(lot_id, int) and filename_value:
                    result.setdefault(lot_id, set()).add(filename_value)
        return result

    @staticmethod
    def _spirit_hp(bundle, source):
        buddy_root = ET.fromstring(bundle.read(f"evidence/params/{source}/BuddyParam.param.xml"))
        npc_root = ET.fromstring(bundle.read(f"evidence/params/{source}/NpcParam.param.xml"))
        npc_hp = {
            int(row.attrib["id"]): int(row.attrib.get("hp") or 0)
            for row in npc_root.findall("./rows/row")
        }
        return {
            int(row.attrib.get("triggerSpEffectId") or -1): npc_hp.get(int(row.attrib.get("npcParamId") or -1), 0)
            for row in buddy_root.findall("./rows/row")
            if int(row.attrib.get("triggerSpEffectId") or -1) >= 0
        }

    @staticmethod
    def _event_map_location(filename):
        match = re.search(r"m(60|61)_(\d{2})_(\d{2})_\d{2}", str(filename))
        if not match:
            return None
        area, grid_x, grid_z = match.groups()
        x = int(grid_x) * 256 - 32 * 256 + 1152
        y = 64 * 256 - int(grid_z) * 256 + 128
        return {
            "layer": "lands_between" if area == "60" else "shadow_realm",
            "world": "The Lands Between" if area == "60" else "Realm of Shadow",
            "x": float(x), "y": float(y),
            "label": "Acquisition area",
            "description": (
                "The game event identifies this map area, but does not expose an exact pickup point."
            ),
            "precision": "map_area",
        }
