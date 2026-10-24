"""Install the immutable ERR 2.3.6.3 v2 catalog and map handoff.

The release is regulation-only.  ER media, complete map imagery, reference
markers, and the separately validated exact shard supplement are inherited
from the active 2.3.5.3 release.  ERR item facts, icons, lot membership, and
treasure markers are rebuilt from the new handoff.
"""

from __future__ import annotations

from collections import defaultdict
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import zipfile

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from PIL import Image

from app.elden_ring.catalogs import catalog_root
from app.management.commands.build_er_err_reference_catalogs import (
    GOODS_TYPE_LABELS,
    _clean_game_text,
    _route_key,
)


SITE_ARCHIVE_SHA256 = "c0f871079d3b0dff73a580116aa5682e09ced5f727007c3f9b1935f477b35013"
DELTA_ARCHIVE_SHA256 = "c26979d978465860f0d2cfd2017ef07fa8299ce3954dabbcfd5479df41205aa1"
PACKAGE_ROOT = "err_2_3_6_3_site_eldentracker_handoff_v2/"
BASE_RELEASE_ID = "er-25080141-err-2.3.6.3-complete-site-v6"
RELEASE_ID = "er-25080141-err-2.3.6.3-complete-site-v7"
EXPECTED_PUBLIC_ITEMS = 14873
EXPECTED_TREASURE_RECORDS = 4113
EXPECTED_CHANGED_MAP_LOT_IDS = {
    2231, 12010450, 12020065, 12020066, 12020067, 12020068, 212010450,
}


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _name_key(value):
    return " ".join(str(value or "").casefold().replace("’", "'").split())


def _safe_member(name):
    value = PurePosixPath(name)
    return bool(name) and not value.is_absolute() and ".." not in value.parts and "\\" not in name


class Command(BaseCommand):
    help = "Validate and install the ERR 2.3.6.3 site/EldenTracker handoff."

    def add_arguments(self, parser):
        parser.add_argument("site_archive")
        parser.add_argument("--delta-archive")
        parser.add_argument("--activate", action="store_true")

    def handle(self, *args, **options):
        site_archive = Path(options["site_archive"]).resolve()
        delta_archive = (
            Path(options["delta_archive"]).resolve()
            if options.get("delta_archive") else None
        )
        if not site_archive.is_file() or _sha256_file(site_archive) != SITE_ARCHIVE_SHA256:
            raise CommandError("The ERR 2.3.6.3 site handoff hash is not approved.")
        if delta_archive and (
            not delta_archive.is_file()
            or _sha256_file(delta_archive) != DELTA_ARCHIVE_SHA256
        ):
            raise CommandError("The ERR 2.3.6.3 regulation delta hash is not approved.")

        release_parent = (
            Path(settings.BASE_DIR) / "app" / "runtime_data" / "er_err_site"
        ).resolve()
        base = release_parent / BASE_RELEASE_ID
        target = release_parent / RELEASE_ID
        if not base.is_dir():
            raise CommandError(f"The required base release is missing: {base}")
        if target.exists() and options["activate"]:
            raise CommandError("The immutable ERR 2.3.6.3 release already exists.")

        staging = Path(tempfile.mkdtemp(prefix=f".{RELEASE_ID}-", dir=release_parent))
        catalog_payload = None
        try:
            shutil.copytree(base, staging, copy_function=os.link, dirs_exist_ok=True)
            with zipfile.ZipFile(site_archive) as bundle:
                self._verify_site_bundle(bundle)
                if delta_archive:
                    self._verify_delta_copy(bundle, delta_archive)
                catalog_payload = self._build_goods_catalog(bundle)
                receipt = self._update_release(bundle, staging)

            receipt["status"] = "active" if options["activate"] else "staged"
            self._atomic_json(staging / "release.json", receipt)
            if options["activate"]:
                staging.rename(target)
                self._atomic_json(
                    catalog_root("err") / "err_goods.json", catalog_payload,
                )
                self.stdout.write(self.style.SUCCESS(
                    f"Activated {RELEASE_ID}: {len(catalog_payload)} goods and "
                    f"{receipt['maps']['err']['marker_count']} base ERR map markers."
                ))
                staging = None
            else:
                self.stdout.write(self.style.SUCCESS(
                    "Validated ERR 2.3.6.3 staging; no files were activated."
                ))
        finally:
            if staging and staging.exists():
                shutil.rmtree(staging)

    def _verify_site_bundle(self, bundle):
        names = bundle.namelist()
        if len(names) != len(set(names)) or any(not _safe_member(name) for name in names):
            raise CommandError("The site handoff contains duplicate or unsafe paths.")
        if any((row.external_attr >> 16) & 0o170000 == 0o120000 for row in bundle.infolist()):
            raise CommandError("The site handoff may not contain symbolic links.")
        manifest = json.loads(bundle.read(PACKAGE_ROOT + "manifest.json"))
        if manifest.get("release") != "ERR 2.3.6.3":
            raise CommandError("The site handoff release label is unexpected.")
        entries = manifest.get("files") or {}
        expected_names = {PACKAGE_ROOT + name for name in entries}
        self_manifests = {
            PACKAGE_ROOT + "manifest.json",
            PACKAGE_ROOT + "audit/full_regulation_delta/manifest.json",
            PACKAGE_ROOT + "data/piece_markers_active/manifest.json",
        }
        if expected_names | self_manifests != set(names):
            raise CommandError("The site handoff manifest inventory is incomplete.")
        for relative, metadata in entries.items():
            content = bundle.read(PACKAGE_ROOT + relative)
            if (
                len(content) != int(metadata.get("bytes") or -1)
                or hashlib.sha256(content).hexdigest() != metadata.get("sha256")
            ):
                raise CommandError(f"Site handoff receipt mismatch: {relative}")
        release_gate = json.loads(bundle.read(
            PACKAGE_ROOT + "data/normalized/site_release_validation.json"
        ))
        if (
            release_gate.get("release_status") != "site_ready"
            or int(release_gate.get("counts", {}).get("public_items") or 0)
            != EXPECTED_PUBLIC_ITEMS
            or int(release_gate.get("counts", {}).get("treasure_events") or 0)
            != EXPECTED_TREASURE_RECORDS
            or not all((release_gate.get("checks") or {}).values())
        ):
            raise CommandError("The ERR 2.3.6.3 site release gate did not pass.")

    def _verify_delta_copy(self, bundle, delta_path):
        with zipfile.ZipFile(delta_path) as delta:
            embedded = PACKAGE_ROOT + "audit/full_regulation_delta/"
            embedded_names = {
                name[len(embedded):] for name in bundle.namelist()
                if name.startswith(embedded) and not name.endswith("/")
            }
            if set(delta.namelist()) != embedded_names:
                raise CommandError("The standalone regulation delta inventory differs from the site handoff.")
            for name in delta.namelist():
                if delta.read(name) != bundle.read(embedded + name):
                    raise CommandError(f"Regulation delta differs from embedded copy: {name}")

    def _build_goods_catalog(self, bundle):
        prefix = PACKAGE_ROOT + "data/normalized/"
        items = json.loads(bundle.read(prefix + "items_public_v2.json"))
        previous_path = catalog_root("err") / "err_goods.json"
        previous = json.loads(previous_path.read_text(encoding="utf-8"))
        previous_rows = previous.get("records", previous) if isinstance(previous, dict) else previous
        prior_hp = {
            row.get("stable_id"): row.get("base_spirit_hp")
            for row in previous_rows if isinstance(row, dict) and row.get("base_spirit_hp") is not None
        }

        event_sources = defaultdict(set)
        for filename in (
            "event_item_lot_awards_complete.json",
            "event_parameterized_awards_resolved.json",
        ):
            for row in json.loads(bundle.read(prefix + filename)):
                lot_id = row.get("item_lot")
                source = str(row.get("event_file") or "")
                if isinstance(lot_id, int) and source:
                    event_sources[lot_id].add(source)
        event_locations = defaultdict(list)
        edges = json.loads(bundle.read(prefix + "item_lot_edges_classified.json"))
        for edge in edges:
            if (
                edge.get("reachability") != "reachable_public"
                or "event_award" not in (edge.get("reachable_from") or [])
            ):
                continue
            for source in sorted(event_sources.get(int(edge.get("lot_id") or 0), ())):
                location = self._event_map_location(source)
                if location:
                    event_locations[edge.get("stable_item_id")].append(location)

        acquisitions = defaultdict(list)
        for row in json.loads(bundle.read(prefix + "shop_recipe_acquisitions_classified.json")):
            if not row.get("site_visible") or row.get("status") != "public":
                continue
            stable_id = row.get("stable_item_id")
            if not stable_id:
                continue
            acquisitions[stable_id].append({
                "type": row.get("acquisition_type") or "purchase",
                "label": "Merchant purchase" if row.get("table") == "shop" else "Crafting recipe",
                "price": max(0, int(row.get("price") or 0)),
                "quantity": max(1, int(row.get("quantity") or 1)),
                "source_id": int(row.get("row_id") or 0),
            })

        goods = []
        for row in items:
            name = str(row.get("name") or "").strip()
            if (
                row.get("item_type") != "goods" or row.get("is_public") is not True
                or not name or name.startswith("[ERROR]") or name == "%null%"
            ):
                continue
            params = row.get("param") or {}
            goods_type = int(params.get("goodsType") or 0)
            stable_id = row.get("stable_id")
            goods.append({
                "route_key": _route_key("goods", row["id"], name),
                "stable_id": stable_id, "id": int(row["id"]), "name": name,
                "kind": GOODS_TYPE_LABELS.get(goods_type, "Item"),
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
                "base_spirit_hp": prior_hp.get(stable_id),
                "event_locations": event_locations.get(stable_id, []),
                "acquisitions": acquisitions.get(stable_id, []),
            })
        canonical = {}
        for row in goods:
            key = _name_key(row["name"])
            current = canonical.get(key)
            score = (bool(row["caption"]), bool(row["description"]), -row["id"])
            old_score = (
                (bool(current["caption"]), bool(current["description"]), -current["id"])
                if current else None
            )
            if current is None or score > old_score:
                canonical[key] = row
        result = sorted(canonical.values(), key=lambda row: (row["name"].casefold(), row["id"]))
        if len(result) != 4250:
            raise CommandError(f"Unexpected ERR 2.3.6.3 canonical goods count: {len(result)}")
        return result

    def _update_release(self, bundle, staging):
        receipt = json.loads((staging / "release.json").read_text(encoding="utf-8"))
        receipt.update({
            "release_id": RELEASE_ID,
            "archive_sha256": SITE_ARCHIVE_SHA256,
            "source_release": "ERR 2.3.6.3",
            "source_baseline": "ERR 2.3.5.3",
            "regulation_delta_sha256": DELTA_ARCHIVE_SHA256,
        })
        self._install_new_icons(bundle, staging, receipt)
        payload = self._build_map(bundle, staging)
        self._atomic_json(staging / "err" / "map.json", payload)
        receipt["maps"]["err"].update({
            "payload": "err/map.json", "marker_count": len(payload["markers"]),
            "regulation_version": "2.3.6.3",
        })
        return receipt

    def _install_new_icons(self, bundle, staging, receipt):
        rows = json.loads(bundle.read(
            PACKAGE_ROOT + "data/site_icons/err_item_icons.json"
        ))
        by_stable_id = {row.get("stable_id"): row for row in rows}
        required = {
            "err:goods:8722": "item",
            "err:weapon:32400000": "weapon",
        }
        for stable_id, category in required.items():
            source = by_stable_id.get(stable_id)
            if not source or not source.get("icons"):
                raise CommandError(f"The required ERR icon row is missing: {stable_id}")
            icon = source["icons"][0]
            member = PACKAGE_ROOT + "data/site_icons/" + icon["asset"]
            content = bundle.read(member)
            with Image.open(io.BytesIO(content)) as image:
                if image.format != "WEBP" or image.size != (512, 512):
                    raise CommandError(
                        f"The {source.get('name') or stable_id} icon is not a valid 512px WebP asset."
                    )
            digest = hashlib.sha256(content).hexdigest()
            key = f"icons/{category}/{digest[:20]}.webp"
            output = staging / "err" / key
            if not output.exists():
                self._atomic_bytes(output, content)
            receipt.setdefault("assets", {}).setdefault("err", {})[key] = {
                "path": f"err/{key}", "bytes": len(content),
                "sha256": digest, "mime": "image/webp",
            }
            receipt.setdefault("icons", {}).setdefault("err", {}).setdefault(category, {})[
                _name_key(source["name"])
            ] = {
                "key": key, "stable_id": source["stable_id"], "native": True,
            }

    def _build_map(self, bundle, staging):
        payload = json.loads((staging / "err" / "map.json").read_text(encoding="utf-8"))
        prefix = PACKAGE_ROOT + "data/normalized/"
        treasure_rows = json.loads(bundle.read(prefix + "map_treasure_placements.json"))
        if len(treasure_rows) != EXPECTED_TREASURE_RECORDS:
            raise CommandError("Unexpected treasure placement count.")

        delta = json.loads(bundle.read(
            PACKAGE_ROOT + "audit/full_regulation_delta/deltas/ItemLotParam_map.json"
        ))
        changed_lot_ids = {
            int(row["id"])
            for section in ("added", "removed", "changed")
            for row in delta.get(section, [])
        }
        if changed_lot_ids != EXPECTED_CHANGED_MAP_LOT_IDS:
            raise CommandError("The audited ERR map-lot change set is unexpected.")
        changed_world_placements = [
            row for row in treasure_rows
            if int(row.get("lot_id") or 0) in changed_lot_ids
            and str(row.get("map") or "").startswith(("m60_", "m61_"))
        ]
        if changed_world_placements:
            raise CommandError(
                "ERR 2.3.6.3 has changed overworld placements; a calibrated "
                "map migration is required instead of carrying geometry forward."
            )

        # The release audit proves that none of the changed lot rows are placed
        # on an m60/m61 world map. Preserve the complete v5 payload byte-for-row,
        # including its reference markers and manually verified calibration.
        payload["regulation_version"] = "2.3.6.3"
        payload["geometry_source"] = "ERR 2.3.5.3 (verified unchanged)"
        return payload

    @staticmethod
    def _event_map_location(filename):
        import re
        match = re.search(r"m(60|61)_(\d{2})_(\d{2})_\d{2}", str(filename))
        if not match:
            return None
        area, grid_x, grid_z = match.groups()
        return {
            "layer": "lands_between" if area == "60" else "shadow_realm",
            "world": "The Lands Between" if area == "60" else "Realm of Shadow",
            "x": float(int(grid_x) * 256 - 32 * 256 + 1152),
            "y": float(64 * 256 - int(grid_z) * 256 + 128),
            "label": "Acquisition area",
            "description": "The game event identifies this map area, but not an exact pickup point.",
            "precision": "map_area",
        }

    @staticmethod
    def _atomic_json(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=f".{path.name}-", suffix=".tmp", delete=False,
        ) as stream:
            json.dump(value, stream, ensure_ascii=False, separators=(",", ":"))
            temporary = Path(stream.name)
        temporary.chmod(0o644)
        temporary.replace(path)

    @staticmethod
    def _atomic_bytes(path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=f".{path.name}-",
            suffix=".tmp", delete=False,
        ) as stream:
            stream.write(content)
            temporary = Path(stream.name)
        temporary.chmod(0o644)
        temporary.replace(path)
