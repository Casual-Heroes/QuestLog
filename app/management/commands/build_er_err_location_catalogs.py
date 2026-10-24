"""Build ER/ERR interior-location catalogs from the approved site handoff."""

from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile

from django.core.management.base import BaseCommand, CommandError
from django.utils.text import slugify

from app.elden_ring.catalogs import catalog_root
from app.questlog_web.er_err_site_release import ARCHIVE_SHA256


INTERIOR_PREFIXES = ("30", "31", "32", "34", "35", "39")


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _map_id(row_id):
    value = str(row_id or "").zfill(8)
    return f"m{value[0:2]}_{value[2:4]}_{value[4:6]}_{value[6:8]}"


def _name_key(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _valid_name(value):
    value = str(value or "").strip()
    return value and value != "%null%" and not value.startswith("[ERROR]")


class Command(BaseCommand):
    help = "Generate source-backed ER/ERR dungeon and interior location catalogs."

    def add_arguments(self, parser):
        parser.add_argument("archive")

    def handle(self, *args, **options):
        archive = Path(options["archive"]).resolve()
        if not archive.is_file() or _sha256(archive) != ARCHIVE_SHA256:
            raise CommandError("The ER/ERR handoff archive hash is not approved.")
        legacy_data = Path(__file__).resolve().parents[2] / "questlog_web" / "data"
        boss_payload = json.loads(
            (legacy_data / "soulslike_boss_combat_v1.json").read_text(encoding="utf-8")
        )["games"]
        with zipfile.ZipFile(archive) as bundle:
            for game, source in (("elden_ring", "er"), ("err", "err")):
                output = catalog_root(game)
                output.mkdir(parents=True, exist_ok=True)
                records = self._records(bundle, source, game, boss_payload[game]["bosses"])
                payload = {
                    "schema": "questlog.er-err-locations.v1",
                    "game": game,
                    "source_archive_sha256": ARCHIVE_SHA256,
                    "records": records,
                }
                target = output / f"{game}_locations.json"
                target.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
                self.stdout.write(self.style.SUCCESS(f"{game}: {len(records)} locations -> {target}"))

    def _records(self, bundle, source, game, boss_rows):
        maps = self._named_maps(bundle, source)
        npc_names = self._npc_names(bundle, source)
        placements = defaultdict(Counter)
        for row in json.loads(bundle.read(f"data/{source}/npc_drop_placements_v2.json")):
            map_name = row.get("map")
            name = npc_names.get(int(row.get("npc_param_id") or 0), "")
            if map_name in maps and _valid_name(name):
                placements[map_name][name] += 1

        bosses = defaultdict(list)
        for key, row in boss_rows.items():
            match = re.match(r"^(.+?)\s+\(([^()]*)\)$", key)
            if not match:
                continue
            location_key = _name_key(match.group(2))
            location = next((name for name in maps.values() if _name_key(name) == location_key), None)
            if location:
                bosses[location].append({"key": key, "name": row.get("name") or match.group(1)})

        items = self._items(bundle, source, maps)
        records = []
        for map_name, name in sorted(maps.items(), key=lambda value: value[1].casefold()):
            location_bosses = sorted(bosses.get(name, ()), key=lambda row: row["name"].casefold())
            boss_name_keys = {_name_key(row["name"]) for row in location_bosses}
            enemies = [
                {"name": enemy, "placement_count": count}
                for enemy, count in sorted(placements.get(map_name, {}).items(), key=lambda row: row[0].casefold())
                if _name_key(enemy) not in boss_name_keys
            ]
            records.append({
                "route_key": f"location-{map_name}-{slugify(name)}",
                "name": name,
                "kind": self._kind(name),
                "description": f"Explore {name}, including its encounters and fixed treasure.",
                "map_id": map_name,
                "bosses": location_bosses,
                "enemies": enemies,
                "items": items.get(map_name, []),
            })
        return records

    def _named_maps(self, bundle, source):
        root = ET.fromstring(bundle.read(f"evidence/params/{source}/MapDefaultInfoParam.param.xml"))
        result = {}
        for row in root.findall("./rows/row"):
            row_id, name = row.attrib.get("id", ""), row.attrib.get("paramdexName", "")
            if row_id.startswith(INTERIOR_PREFIXES) and _valid_name(name):
                result[_map_id(row_id)] = name.strip()
        return result

    def _npc_names(self, bundle, source):
        root = ET.fromstring(bundle.read(f"evidence/params/{source}/NpcParam.param.xml"))
        return {
            int(row.attrib["id"]): row.attrib.get("paramdexName", "").strip()
            for row in root.findall("./rows/row") if row.attrib.get("id", "").isdigit()
        }

    def _items(self, bundle, source, maps):
        public = {
            row.get("stable_id"): row
            for row in json.loads(bundle.read(f"data/{source}/items_public_v2.json"))
            if row.get("is_public") is True and _valid_name(row.get("name"))
        }
        edges = defaultdict(list)
        for row in json.loads(bundle.read(f"data/{source}/item_lot_edges_classified.json")):
            if row.get("table") == "map" and row.get("status") == "public" and row.get("stable_item_id") in public:
                edges[int(row.get("lot_id") or 0)].append(row)
        grouped = defaultdict(dict)
        for placement in json.loads(bundle.read(f"data/{source}/map_treasure_placements.json")):
            map_name = placement.get("map")
            if map_name not in maps:
                continue
            for edge in edges.get(int(placement.get("lot_id") or 0), ()):
                item = public[edge["stable_item_id"]]
                current = grouped[map_name].setdefault(edge["stable_item_id"], {
                    "stable_id": edge["stable_item_id"],
                    "item_type": item.get("item_type"),
                    "name": item["name"],
                    "description": item.get("description") or "",
                    "placement_count": 0,
                    "quantity": 0,
                    "in_chest": False,
                })
                current["placement_count"] += 1
                current["quantity"] += max(1, int(edge.get("quantity") or 1))
                current["in_chest"] = current["in_chest"] or bool(placement.get("is_in_chest"))
        return {
            map_name: sorted(rows.values(), key=lambda row: row["name"].casefold())
            for map_name, rows in grouped.items()
        }

    @staticmethod
    def _kind(name):
        lowered = name.casefold()
        if "catacomb" in lowered or "grave" in lowered or "tomb" in lowered:
            return "Catacomb or hero grave"
        if "cave" in lowered:
            return "Cave"
        if "tunnel" in lowered or "precipice" in lowered:
            return "Tunnel or mine"
        if "tower" in lowered:
            return "Divine Tower"
        return "Interior location"
