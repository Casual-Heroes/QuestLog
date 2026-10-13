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
    ARCHIVE_SHA256, RELEASE_ID, SAFE_CATEGORIES, clear_release_cache,
    release_root,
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

    def handle(self, *args, **options):
        archive = Path(options["archive"]).resolve()
        if not archive.is_file() or _sha256_file(archive) != ARCHIVE_SHA256:
            raise CommandError("The ER/ERR handoff archive hash is not approved.")
        target = release_root()
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{RELEASE_ID}-", dir=target.parent))
        try:
            receipt = self._stage(archive, staging, not options["skip_map_tiles"])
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

    def _stage(self, archive, staging, include_map_tiles):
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

            maps = {}
            for game, source in (("elden_ring", "er"), ("err", "err")):
                payload = self._map_payload(bundle, source)
                payload_path = staging / game / "map.json"
                payload_path.parent.mkdir(parents=True, exist_ok=True)
                payload_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
                maps[game] = {"payload": f"{game}/map.json", "marker_count": len(payload["markers"])}

            if include_map_tiles:
                self._stage_tiles(bundle, staging, asset_receipts)
            return {
                "schema_version": 1, "release_id": RELEASE_ID,
                "archive_sha256": ARCHIVE_SHA256, "icons": icon_indexes,
                "assets": asset_receipts, "maps": maps,
            }

    def _map_payload(self, bundle, source):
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
            if not (0 <= x < 10496 and 0 <= y < 10496):
                continue
            loot = lot_edges.get(("map", int(row.get("lot_id") or 0)), [])
            markers.append({
                "id": f"{source}:treasure:{index}", "layer": layer,
                "x": round(x, 3), "y": round(y, 3), "kind": "treasure",
                "label": loot[0]["name"] if len(loot) == 1 else "Treasure",
                "loot": loot[:20], "lot_id": int(row.get("lot_id") or 0),
                "chest": bool(row.get("is_in_chest")),
            })
        return {
            "game": "elden_ring" if source == "er" else "err",
            "canvas": 10496,
            "layers": [
                {"id": "lands_between", "label": "The Lands Between", "tile_set": "M00"},
                {"id": "shadow_realm", "label": "Realm of Shadow", "tile_set": "M10"},
            ],
            "markers": markers,
        }

    @staticmethod
    def _site_category(item):
        value = item.get("item_type")
        if value == "weapon": return "weapon"
        if value == "protector": return "armor"
        if value == "accessory": return "talisman"
        if value == "gem": return "ash_of_war"
        return "item"

    def _stage_tiles(self, bundle, staging, asset_receipts):
        manifest = json.loads(bundle.read("data/er/map_tile_manifest_v2.json"))
        by_basename = {
            PurePosixPath(name).name: name for name in bundle.namelist()
            if name.startswith("assets/map_tiles/") and name.endswith(".dds")
        }
        for row in manifest:
            if (
                row.get("variant") != "00000000"
                or row.get("level") not in {"L0", "L2"}
                or row.get("map_set") not in {"M00", "M10"}
            ):
                continue
            basename = Path(str(row.get("file") or "").replace("\\", "/")).name
            source_path = by_basename.get(basename)
            if not source_path:
                raise CommandError(f"Missing map tile: {basename}")
            with Image.open(io.BytesIO(bundle.read(source_path))) as image:
                converted = io.BytesIO()
                image.convert("RGBA").save(converted, "WEBP", lossless=True, method=4)
            content = converted.getvalue()
            key = f"map/{row['map_set']}/{row['level']}/{int(row['x'])}/{int(row['y'])}.webp"
            output = staging / "elden_ring" / key
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(content)
            digest = hashlib.sha256(content).hexdigest()
            receipt = {"path": f"elden_ring/{key}", "bytes": len(content), "sha256": digest, "mime": "image/webp"}
            asset_receipts["elden_ring"][key] = receipt
            # ERR intentionally inherits this exact frozen ER tile corpus.
            asset_receipts["err"][key] = receipt
