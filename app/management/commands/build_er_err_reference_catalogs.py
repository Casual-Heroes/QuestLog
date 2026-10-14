"""Build compact, source-backed ER/ERR reference catalogs for the website."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import zipfile

from django.core.management.base import BaseCommand, CommandError
from django.utils.text import slugify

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


class Command(BaseCommand):
    help = "Generate compact ER/ERR goods, NPC, and quest-route catalogs."

    def add_arguments(self, parser):
        parser.add_argument("archive")

    def handle(self, *args, **options):
        archive = Path(options["archive"]).resolve()
        if not archive.is_file() or _sha256(archive) != ARCHIVE_SHA256:
            raise CommandError("The ER/ERR handoff archive hash is not approved.")
        output = Path(__file__).resolve().parents[2] / "questlog_web" / "data" / "er_err_catalogs"
        output.mkdir(parents=True, exist_ok=True)
        reference = json.loads(
            (output.parent / "er_map_reference_markers_v1.json").read_text(encoding="utf-8")
        )
        with zipfile.ZipFile(archive) as bundle:
            for game, source in (("elden_ring", "er"), ("err", "err")):
                rows = json.loads(bundle.read(f"data/{source}/items_public_v2.json"))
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
                        "description": str(row.get("description") or "").strip(),
                        "caption": str(row.get("caption") or "").strip(),
                        "max_quantity": int(params.get("maxNum") or 0),
                        "price": int(params.get("basicPrice") or 0),
                        "sell_value": int(params.get("sellValue") or 0),
                        "weight": params.get("weight") or 0,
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
                quests = []
                for index, (name, locations) in enumerate(sorted(npc_groups.items(), key=lambda row: row[0].casefold()), 1):
                    key = _route_key("npc", index, name)
                    quest_key = _route_key("quest", index, name)
                    npcs.append({
                        "route_key": key, "name": name, "kind": "NPC",
                        "description": f"Known map appearances for {name}.",
                        "locations": locations, "quest_route_key": quest_key,
                    })
                    quests.append({
                        "route_key": quest_key, "name": f"{name} quest route",
                        "npc_name": name, "npc_route_key": key,
                        "kind": "NPC quest route", "locations": locations,
                        "description": (
                            f"Map appearances connected to {name}. Locations are shown as reference points, "
                            "not as a guaranteed completion order."
                        ),
                    })
                self._write(output / f"{game}_npcs.json", npcs)
                self._write(output / f"{game}_quests.json", quests)
                self.stdout.write(self.style.SUCCESS(
                    f"{game}: {len(goods)} goods, {len(npcs)} NPCs, {len(quests)} quest routes"
                ))

    @staticmethod
    def _write(path, value):
        path.write_text(
            json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )
