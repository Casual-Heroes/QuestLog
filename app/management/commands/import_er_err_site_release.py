"""Validate and stage the complete ER/ERR public site-media handoff."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import zipfile

from django.core.management.base import BaseCommand, CommandError
from PIL import Image

from app.questlog_web.er_err_site_release import (
    ARCHIVE_SHA256, RELEASE_ID, SAFE_CATEGORIES, _deduplicate_map_markers,
    clear_release_cache, release_root,
)


REFERENCE_MARKERS_SHA256 = "47703f2271dacc7d69b4e1bec3c3d88237a05d309fd04baa522c6b7b4342a9b2"
MAP_SOURCE_COMMIT = "6b7c3da11de11e53cb84bbb40f7c3fed5377549a"
MAP_PYRAMID_SHA256 = "41bcdc4ef218eaa4387d02c616c9a2588b7690aa104db58744bd255eb796d2b0"
MAP_LAYERS = (
    ("lands_between", "The Lands Between", "M00"),
    ("underground", "Underground", "M01"),
    ("shadow_realm", "Realm of Shadow", "M10"),
)
REFERENCE_KIND_MAP = {"ash": "ash_of_war"}
DUNGEON_WORDS = (
    "dungeon", "catacomb", "cave", "tunnel", "evergaol", "gaol",
    "hero's grave", "heroes' grave", "castle", "palace", "manor",
    "academy", "haligtree", "belurat", "enir-ilim", "shadow keep",
    "stone coffin fissure",
)


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_name(name):
    value = PurePosixPath(name)
    return bool(name) and not value.is_absolute() and ".." not in value.parts and "\\" not in name


def _name_key(value):
    return " ".join(str(value or "").casefold().replace("’", "'").split())


class Command(BaseCommand):
    help = "Validate and stage the immutable ER/ERR item icons and world map."

    def add_arguments(self, parser):
        parser.add_argument("archive")
        parser.add_argument("--activate", action="store_true")
        parser.add_argument("--skip-map-tiles", action="store_true")
        parser.add_argument(
            "--map-pyramid-dir",
            help="Pinned complete-map ctiles directory containing M00/M01/M10/base/6.",
        )

    def handle(self, *args, **options):
        archive = Path(options["archive"]).resolve()
        if not archive.is_file() or _sha256_file(archive) != ARCHIVE_SHA256:
            raise CommandError("The ER/ERR handoff archive hash is not approved.")
        target = release_root()
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{RELEASE_ID}-", dir=target.parent))
        try:
            pyramid = Path(options["map_pyramid_dir"]).resolve() if options.get("map_pyramid_dir") else None
            receipt = self._stage(archive, staging, not options["skip_map_tiles"], pyramid)
            receipt["status"] = "active" if options["activate"] else "staged"
            (staging / "release.json").write_text(
                json.dumps(receipt, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                encoding="utf-8",
            )
            # Gunicorn runs as www-data. These are public, hash-pinned media
            # files, so grant read/traverse without granting any write access.
            staging.chmod(0o755)
            for path in staging.rglob("*"):
                path.chmod(0o755 if path.is_dir() else 0o644)
            if options["activate"]:
                if target.exists():
                    raise CommandError("The immutable release directory already exists.")
                staging.rename(target)
                clear_release_cache()
                self.stdout.write(self.style.SUCCESS(f"Activated {RELEASE_ID}"))
            else:
                self.stdout.write(self.style.SUCCESS(f"Validated staging at {staging}"))
                staging = None
        finally:
            if staging and staging.exists():
                shutil.rmtree(staging)

    def _stage(self, archive, staging, include_map_tiles, pyramid):
        with zipfile.ZipFile(archive) as bundle:
            infos = bundle.infolist()
            names = [row.filename for row in infos]
            if len(names) != len(set(names)) or any(not _safe_name(name) for name in names):
                raise CommandError("The handoff contains duplicate or unsafe paths.")
            if any((row.external_attr >> 16) & 0o170000 == 0o120000 for row in infos):
                raise CommandError("The handoff may not contain symbolic links.")
            package = json.loads(bundle.read("PACKAGE_MANIFEST.json"))
            entries = package.get("entries") or []
            expected_names = {row.get("path") for row in entries}
            if (
                package.get("release_status") != "site_ready"
                or len(entries) != 38597
                or expected_names | {"README.md", "PACKAGE_MANIFEST.json"} != set(names)
            ):
                raise CommandError("The package manifest is incomplete or unexpected.")
            # Validate every source byte once. Staged public files receive their
            # own derivative receipts below and are checked again when served.
            for row in entries:
                path = row.get("path")
                content = bundle.read(path)
                if len(content) != int(row.get("bytes") or -1) or hashlib.sha256(content).hexdigest() != row.get("sha256"):
                    raise CommandError(f"Package receipt mismatch: {path}")

            icon_indexes = {}
            asset_receipts = {"elden_ring": {}, "err": {}}
            for game, source in (("elden_ring", "er"), ("err", "err")):
                assignments = json.loads(bundle.read(f"assets/item_icons/{source}_item_icons.json"))
                grouped = {category: {} for category in SAFE_CATEGORIES}
                for row in assignments:
                    category = row.get("site_category")
                    icons = row.get("icons") or []
                    if category not in SAFE_CATEGORIES or not icons or not row.get("name"):
                        continue
                    source_path = f"assets/item_icons/{icons[0]['asset']}"
                    content = bundle.read(source_path)
                    with Image.open(io.BytesIO(content)) as image:
                        if image.format != "WEBP" or image.size != (512, 512):
                            raise CommandError(f"Invalid public icon: {source_path}")
                    digest = hashlib.sha256(content).hexdigest()
                    key = f"icons/{category}/{digest[:20]}.webp"
                    output = staging / game / key
                    output.parent.mkdir(parents=True, exist_ok=True)
                    if not output.exists():
                        output.write_bytes(content)
                    asset_receipts[game][key] = {
                        "path": f"{game}/{key}", "bytes": len(content),
                        "sha256": digest, "mime": "image/webp",
                    }
                    grouped[category][_name_key(row["name"])] = {
                        "key": key, "stable_id": row.get("stable_id"),
                        "native": icons[0].get("status") == "native",
                    }
                icon_indexes[game] = grouped

            tile_cells = self._tile_cells(pyramid) if include_map_tiles and pyramid else {}
            maps = {}
            for game, source in (("elden_ring", "er"), ("err", "err")):
                payload = self._map_payload(bundle, source, tile_cells)
                payload_path = staging / game / "map.json"
                payload_path.parent.mkdir(parents=True, exist_ok=True)
                payload_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
                maps[game] = {"payload": f"{game}/map.json", "marker_count": len(payload["markers"])}

            if include_map_tiles:
                if not pyramid or not pyramid.is_dir():
                    raise CommandError("--map-pyramid-dir is required for a complete map release.")
                self._stage_map_images(pyramid, staging, asset_receipts)
            return {
                "schema_version": 1, "release_id": RELEASE_ID,
                "archive_sha256": ARCHIVE_SHA256, "icons": icon_indexes,
                "assets": asset_receipts, "maps": maps,
                "map_source": {
                    "repository": "https://github.com/jw-ofs/elden-ring-map",
                    "commit": MAP_SOURCE_COMMIT,
                    "native_tile_pyramid_sha256": MAP_PYRAMID_SHA256,
                },
            }

    def _map_payload(self, bundle, source, tile_cells=None):
        reference_path = Path(__file__).resolve().parents[2] / "questlog_web" / "data" / "er_map_reference_markers_v1.json"
        reference_bytes = reference_path.read_bytes()
        if hashlib.sha256(reference_bytes).hexdigest() != REFERENCE_MARKERS_SHA256:
            raise CommandError("The pinned ER map reference marker catalog changed.")
        reference = json.loads(reference_bytes)
        items = {
            row["stable_id"]: row for row in json.loads(bundle.read(f"data/{source}/items_public_v2.json"))
            if row.get("is_public") is True and not str(row.get("name") or "").startswith("[ERROR]")
        }
        lot_edges = defaultdict(list)
        for row in json.loads(bundle.read(f"data/{source}/item_lot_edges_classified.json")):
            if row.get("reachability") == "reachable_public" and row.get("status") in {"public", "custom_weapon_resolved"}:
                item = items.get(row.get("stable_item_id"))
                if item:
                    lot_edges[(row.get("table"), int(row.get("lot_id") or 0))].append({
                        "id": item["stable_id"], "name": item["name"],
                        "category": self._site_category(item),
                        "quantity": int(row.get("quantity") or 1),
                    })
        markers = []
        layer_by_master = {master: layer for layer, _label, master in MAP_LAYERS}
        for row in reference.get("markers", []):
            layer = layer_by_master.get(row.get("master"))
            if not layer:
                continue
            kind = REFERENCE_KIND_MAP.get(str(row.get("cat") or ""), str(row.get("cat") or ""))
            if not kind:
                continue
            markers.append({
                "id": f"reference:{row.get('id')}", "layer": layer,
                "x": float(row["px"]), "y": float(row["py"]),
                "kind": kind, "kinds": [kind], "label": row.get("name") or "Map marker",
                "description": row.get("desc") or "", "loot": [], "source": "reference",
            })

        dungeon_seen = set()
        for row in json.loads(bundle.read(f"data/{source}/map_coordinate_calibration.json")).get("points", []):
            name = str(row.get("name") or "").strip()
            master = str(row.get("tile_set") or "")
            layer = layer_by_master.get(master)
            if not layer or not name or not any(word in name.casefold() for word in DUNGEON_WORDS):
                continue
            if name.casefold() == "legacy dungeon - unused":
                continue
            x, y = self._display_coordinates(
                float(row.get("pixel_x_l0") or 0),
                float(row.get("pixel_y_l0") or 0),
            )
            if not (0 <= x < 10496 and 0 <= y < 10496):
                continue
            identity = (layer, name.casefold(), round(x, 1), round(y, 1))
            if identity in dungeon_seen:
                continue
            dungeon_seen.add(identity)
            markers.append({
                "id": f"{source}:dungeon:{row.get('point_id')}", "layer": layer,
                "x": round(x, 3), "y": round(y, 3),
                "kind": "dungeon", "kinds": ["dungeon"], "label": name,
                "loot": [], "source": "handoff_calibration",
            })

        for index, row in enumerate(json.loads(bundle.read(f"data/{source}/map_treasure_placements.json"))):
            map_id = str(row.get("map") or "")
            if not (map_id.startswith("m60_") or map_id.startswith("m61_")):
                continue
            parts = map_id.split("_")
            if len(parts) < 3 or not parts[1].isdigit() or not parts[2].isdigit():
                continue
            position = row.get("position") or []
            if len(position) < 3:
                continue
            layer = "lands_between" if map_id.startswith("m60_") else "shadow_realm"
            x = int(parts[1]) * 256 + float(position[0]) - 32 * 256
            y = 64 * 256 - (int(parts[2]) * 256 + float(position[2]))
            x, y = self._display_coordinates(x, y)
            if not (0 <= x < 10496 and 0 <= y < 10496):
                continue
            loot = lot_edges.get(("map", int(row.get("lot_id") or 0)), [])
            kinds = sorted({entry["category"] for entry in loot}) or ["item"]
            markers.append({
                "id": f"{source}:treasure:{index}", "layer": layer,
                "x": round(x, 3), "y": round(y, 3), "kind": kinds[0], "kinds": kinds,
                "label": loot[0]["name"] if len(loot) == 1 else "Treasure",
                "loot": loot[:20], "lot_id": int(row.get("lot_id") or 0),
                "chest": bool(row.get("is_in_chest")), "source": "handoff",
            })
        markers = _deduplicate_map_markers(markers)
        kind_labels = {
            "grace": ("Sites of Grace", "🔥"), "boss": ("Bosses", "👹"),
            "npc": ("NPCs", "🧑"), "dungeon": ("Dungeons", "🏰"),
            "weapon": ("Weapons", "⚔️"), "talisman": ("Talismans", "💍"),
            "armor": ("Armor", "🛡️"), "spell": ("Spells", "🔮"),
            "ash_of_war": ("Ashes of War", "📜"), "spirit": ("Spirit Ashes", "👻"),
            "golden": ("Golden Seeds", "🌱"), "tear": ("Sacred Tears", "💧"),
            "crystal": ("Crystal Tears", "🧪"), "greatrune": ("Great Runes", "💠"),
            "larval": ("Larval Tears", "🐛"), "memory": ("Memory Stones", "🧠"),
            "whetblade": ("Whetblades", "🗡️"), "region": ("Regions", "📍"),
            "item": ("Other Loot", "💰"),
        }
        counts = defaultdict(int)
        for marker in markers:
            for kind in marker.get("kinds", [marker.get("kind")]):
                counts[kind] += 1
        return {
            "game": "elden_ring" if source == "er" else "err",
            "canvas": 10496,
            "layers": [{
                "id": layer, "label": label, "tile_set": master,
                "image_key": f"map/{master}/preview.webp",
                "preview_key": f"map/{master}/preview.webp",
                "tile_key_prefix": f"map/{master}/tiles/6",
                "tile_cells": (tile_cells or {}).get(master, []),
            } for layer, label, master in MAP_LAYERS],
            "kinds": [{"id": kind, "label": label, "icon": icon, "count": counts[kind]}
                      for kind, (label, icon) in kind_labels.items() if counts[kind]],
            "markers": markers,
        }

    @staticmethod
    def _display_coordinates(x, y):
        """Align game-world L0 coordinates to the pinned 41x41 display canvas."""
        return float(x) + 1152.0, float(y) + 128.0

    @staticmethod
    def _site_category(item):
        value = item.get("item_type")
        if value == "weapon": return "weapon"
        if value == "protector": return "armor"
        if value == "accessory": return "talisman"
        if value == "gem": return "ash_of_war"
        if _name_key(item.get("name")) == "arcane-knot crystal tear":
            return "crystal"
        return "item"

    def _stage_map_images(self, pyramid, staging, asset_receipts):
        source_files = sorted(
            (path for _layer, _label, master in MAP_LAYERS
             for path in (pyramid / master / "base" / "6").glob("*/*.webp")),
            key=lambda path: path.relative_to(pyramid).as_posix(),
        )
        source_digest = hashlib.sha256()
        for path in source_files:
            source_digest.update(path.relative_to(pyramid).as_posix().encode("utf-8"))
            source_digest.update(b"\0")
            source_digest.update(hashlib.sha256(path.read_bytes()).hexdigest().encode("ascii"))
            source_digest.update(b"\n")
        if len(source_files) != 2266 or source_digest.hexdigest() != MAP_PYRAMID_SHA256:
            raise CommandError("The complete map pyramid does not match the approved pinned source.")
        for _layer, _label, master in MAP_LAYERS:
            native = pyramid / master / "base" / "6"
            if not native.is_dir():
                raise CommandError(f"Complete map layer is missing: {master}")
            canvas = Image.new("RGBA", (10496, 10496), (0, 0, 0, 0))
            tile_count = 0
            for row_dir in sorted(native.iterdir(), key=lambda path: int(path.name)):
                if not row_dir.is_dir() or not row_dir.name.isdigit():
                    continue
                tile_y = int(row_dir.name)
                for tile_path in sorted(row_dir.glob("*.webp"), key=lambda path: int(path.stem)):
                    if not tile_path.stem.isdigit():
                        continue
                    tile_x = int(tile_path.stem)
                    if not (0 <= tile_x < 41 and 0 <= tile_y < 41):
                        raise CommandError(f"Map tile is outside the 41x41 canvas: {tile_path}")
                    with Image.open(tile_path) as tile:
                        if tile.size != (256, 256) or tile.format != "WEBP":
                            raise CommandError(f"Invalid complete map tile: {tile_path}")
                        canvas.paste(tile.convert("RGBA"), (tile_x * 256, tile_y * 256))
                    tile_count += 1
            if tile_count < 40:
                raise CommandError(f"Complete map layer has too few tiles: {master}")
            preview = canvas.resize((2624, 2624), Image.Resampling.LANCZOS)
            for name, image, quality in (("preview", preview, 84),):
                output = io.BytesIO()
                image.save(output, "WEBP", quality=quality, alpha_quality=100, method=4)
                content = output.getvalue()
                key = f"map/{master}/{name}.webp"
                path = staging / "elden_ring" / key
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
                receipt = {
                    "path": f"elden_ring/{key}", "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(), "mime": "image/webp",
                    "width": image.width, "height": image.height,
                }
                asset_receipts["elden_ring"][key] = receipt
                asset_receipts["err"][key] = receipt
            for source_path in sorted(native.glob("*/*.webp")):
                tile_y = int(source_path.parent.name)
                tile_x = int(source_path.stem)
                content = source_path.read_bytes()
                key = f"map/{master}/tiles/6/{tile_y}/{tile_x}.webp"
                path = staging / "elden_ring" / key
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
                receipt = {
                    "path": f"elden_ring/{key}", "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(), "mime": "image/webp",
                    "width": 256, "height": 256,
                }
                asset_receipts["elden_ring"][key] = receipt
                asset_receipts["err"][key] = receipt
            preview.close()
            canvas.close()

    @staticmethod
    def _tile_cells(pyramid):
        return {
            master: sorted(
                [[int(path.stem), int(path.parent.name)]
                 for path in (pyramid / master / "base" / "6").glob("*/*.webp")]
            )
            for _layer, _label, master in MAP_LAYERS
        }
