"""Validate and install the ERR Rune Piece and Ember Piece map supplement."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import tempfile

from django.core.management.base import BaseCommand, CommandError

from app.questlog_web.er_err_site_release import (
    ERR_PIECE_EXCLUDED_INTERIOR_COUNTS as EXCLUDED_INTERIOR_COUNTS,
    ERR_PIECE_EXCLUDED_INVALID_WORLD_MARKERS as EXCLUDED_INVALID_WORLD_MARKERS,
    ERR_PIECE_WORLD_COUNTS as WORLD_MARKER_COUNTS,
    clear_release_cache,
    release_root,
)
from app.management.commands.import_er_err_site_release import Command as SiteReleaseImportCommand


FULL_SHA256 = "b2b920a953a53cb66ef1dfd6837808e1f21270bec30ace74e8d19aa7a03ec7cc"
EMBER_SHA256 = "c195bd14a5c46e0254bbadb2282372d027ef3fec975ed322ce1200a1bc2c7a73"
PIECE_RULES = {
    "rune_piece": {
        "name": "Rune Piece", "item_id": 800010,
        "stable_item_id": "err:goods:800010",
    },
    "ember_piece": {
        "name": "Ember Piece", "item_id": 850010,
        "stable_item_id": "err:goods:850010",
    },
}
LAYER_BY_TILE_SET = {"M00": "lands_between", "M10": "shadow_realm"}

# M01 is not one continuous world-coordinate projection. Its atlas places the
# playable m12 submaps in separate positions. These offsets are recovered from
# exact item-lot placements that also exist in the handoff's M01 reference
# marker set (x is preserved and world z is inverted on the map image).
UNDERGROUND_MAP_TRANSFORMS = {
    "m12_01_00_00": (2376.0, 4537.0),  # Ainsel River / Lake of Rot
    "m12_02_00_00": (3840.0, 8192.0),  # Siofra River
    "m12_03_00_00": (4831.0, 2916.0),  # Deeproot Depths
    "m12_05_00_00": (4016.0, 8034.0),  # Mohgwyn Palace
    "m12_07_00_00": (3840.0, 8192.0),  # Nokron (shared Siofra atlas)
}


def _is_exact_world_coordinate(coordinate):
    return (
        isinstance(coordinate, dict)
        and coordinate.get("projection") == "direct_256_grid"
        and coordinate.get("tile_set") in LAYER_BY_TILE_SET
    )


def _underground_coordinates(row):
    offsets = UNDERGROUND_MAP_TRANSFORMS.get(str(row.get("map_id") or ""))
    local = row.get("local_xyz")
    if not offsets or not isinstance(local, list) or len(local) != 3:
        return None
    try:
        world_x, world_z = float(local[0]), float(local[2])
    except (TypeError, ValueError):
        return None
    x = world_x + offsets[0]
    y = offsets[1] - world_z
    if not math.isfinite(x) or not math.isfinite(y):
        return None
    return x, y


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _direction(dx, dy):
    horizontal = "east" if dx >= 0 else "west"
    vertical = "south" if dy >= 0 else "north"
    if abs(dx) > abs(dy) * 2:
        return horizontal
    if abs(dy) > abs(dx) * 2:
        return vertical
    return f"{vertical}{horizontal}"


class Command(BaseCommand):
    help = "Validate and install the ERR 2.3.5.3 Rune/Ember Piece map markers."

    def add_arguments(self, parser):
        parser.add_argument("full_catalog")
        parser.add_argument("ember_catalog")

    def handle(self, *args, **options):
        full_path = Path(options["full_catalog"]).resolve()
        ember_path = Path(options["ember_catalog"]).resolve()
        if not full_path.is_file() or _sha256(full_path) != FULL_SHA256:
            raise CommandError("The complete ERR piece catalog is not the approved handoff.")
        if not ember_path.is_file() or _sha256(ember_path) != EMBER_SHA256:
            raise CommandError("The Ember Piece catalog is not the approved handoff.")
        try:
            full = json.loads(full_path.read_text(encoding="utf-8"))
            ember = json.loads(ember_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise CommandError("The piece catalogs are not valid UTF-8 JSON.") from error
        if not isinstance(full, list) or not isinstance(ember, list):
            raise CommandError("The piece catalogs must be JSON arrays.")
        ember_ids = {str(row.get("marker_id") or "") for row in ember}
        full_ember_ids = {
            str(row.get("marker_id") or "") for row in full
            if row.get("category") == "ember_piece"
        }
        if len(full) != 1396 or len(ember) != 279 or ember_ids != full_ember_ids:
            raise CommandError("The Ember catalog is not an exact subset of the full catalog.")

        map_path = release_root() / "err" / "map.json"
        try:
            base_map = json.loads(map_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise CommandError("The active ERR map is unavailable for location matching.") from error
        graces = {"lands_between": [], "underground": [], "shadow_realm": []}
        for row in base_map.get("markers", []):
            layer = row.get("layer")
            if row.get("kind") != "grace" or layer not in graces:
                continue
            try:
                grace_x, grace_y = float(row["x"]), float(row["y"])
            except (KeyError, TypeError, ValueError):
                continue
            graces[layer].append({**row, "x": grace_x, "y": grace_y})
        if not all(graces.values()):
            raise CommandError("The active ERR map has no Sites of Grace for a supported layer.")

        markers = []
        seen = set()
        skipped_interior = {kind: 0 for kind in PIECE_RULES}
        for row in full:
            kind = str(row.get("category") or "")
            rule = PIECE_RULES.get(kind)
            if (
                not rule or row.get("game") != "err"
                or row.get("build") != "2.3.5.3"
                or row.get("name") != rule["name"]
                or row.get("item_id") != rule["item_id"]
                or row.get("stable_item_id") != rule["stable_item_id"]
            ):
                raise CommandError("A piece marker has unexpected game or item identity data.")
            marker_id = str(row.get("marker_id") or "")
            if not marker_id or marker_id in seen:
                raise CommandError("The piece catalog contains a missing or duplicate marker ID.")
            seen.add(marker_id)
            if marker_id in EXCLUDED_INVALID_WORLD_MARKERS:
                continue
            coordinate = row.get("site_coordinate")
            # Interior maps do not share the overworld tile coordinate space.
            # The handoff's legacy anchor path is useful for identifying the
            # nearest region, but it is not an exact pickup coordinate and must
            # never be rendered as a world-map marker.
            underground = _underground_coordinates(row)
            if not _is_exact_world_coordinate(coordinate) and underground is None:
                skipped_interior[kind] += 1
                continue
            if underground is not None:
                layer = "underground"
                x, y = underground
            else:
                layer = LAYER_BY_TILE_SET.get(str(coordinate.get("tile_set") or ""))
                try:
                    # Apply the same native-L0 to padded-canvas conversion as
                    # every marker in the active complete-site map release.
                    x, y = SiteReleaseImportCommand._display_coordinates(
                        coordinate["pixel_x_l0"], coordinate["pixel_y_l0"],
                    )
                except (KeyError, TypeError, ValueError) as error:
                    raise CommandError("A projected piece marker has invalid coordinates.") from error
            if not layer or not math.isfinite(x) or not math.isfinite(y):
                raise CommandError("A projected piece marker is outside the supported map layers.")
            nearest = min(
                graces[layer],
                key=lambda grace: math.hypot(x - grace["x"], y - grace["y"]),
            )
            direction = _direction(x - nearest["x"], y - nearest["y"])
            grace_name = str(nearest.get("label") or "nearest Site of Grace")
            area = str(nearest.get("description") or (
                "Realm of Shadow" if layer == "shadow_realm" else "The Lands Between"
            ))
            markers.append({
                "id": marker_id,
                "layer": layer,
                "x": round(x, 3),
                "y": round(y, 3),
                "kind": kind,
                "kinds": [kind],
                "label": rule["name"],
                "description": (
                    "Collect this glowing world pickup to strengthen shadowed curios."
                    if kind == "ember_piece"
                    else "Collect this glowing world pickup for use in runeforging."
                ),
                "location": f"{area} — {direction.title()} of {grace_name}",
                "nearest_grace": grace_name,
                "how_to_get": (
                    f"Start at {grace_name}, travel {direction}, and collect the "
                    f"glowing {rule['name']} at the marked position."
                ),
                "loot": [{
                    "id": rule["stable_item_id"],
                    "name": rule["name"],
                    "category": "item",
                    "quantity": 1,
                }],
                "source": str(row.get("source_kind") or "piece_handoff"),
            })
        marker_counts = {
            kind: sum(marker["kind"] == kind for marker in markers)
            for kind in PIECE_RULES
        }
        if (
            marker_counts != WORLD_MARKER_COUNTS
            or skipped_interior != EXCLUDED_INTERIOR_COUNTS
        ):
            raise CommandError("The exact-world/interior piece counts do not match the handoff.")

        payload = {
            "schema_version": 5,
            "game": "err",
            "build": "2.3.5.3",
            "source_sha256": FULL_SHA256,
            "excluded_interior_markers": skipped_interior,
            "excluded_invalid_world_markers": EXCLUDED_INVALID_WORLD_MARKERS,
            "markers": markers,
        }
        target = release_root() / "err" / "piece_markers.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent,
            prefix=".piece-markers-", suffix=".json", delete=False,
        ) as stream:
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
            temporary = Path(stream.name)
        temporary.chmod(0o644)
        temporary.replace(target)
        clear_release_cache()
        self.stdout.write(self.style.SUCCESS(
            f"Installed {len(markers)} exact ERR world-map piece markers; "
            f"kept {sum(skipped_interior.values())} interior-only and "
            f"{len(EXCLUDED_INVALID_WORLD_MARKERS)} invalid world record off the map."
        ))
