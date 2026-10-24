#!/usr/bin/env python3
"""Merge player-facing client localization into server-authoritative CSV data."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import tempfile
from pathlib import Path


MERGE_SPECS = {
    "items.csv": {
        "keys": ("guid", "part"),
        "fields": ("name", "caption", "description", "lore", "acquisition_hint"),
        # Multiple ranked spells intentionally share the same UiImage. Preserve
        # every item's reference so the site can attach the one exported PNG to
        # all ranks instead of only the manifest's sample item.
        "optional_fields": (
            "icon_ref", "icon_model_ref", "icon_scene_ref",
            "icon_render_offset", "icon_render_cooking_scale",
            "icon_render_global_scale", "override_scene_exposure",
            "fit_to_model_bounds", "icon_source_kind",
        ),
    },
    "recipes.csv": {
        "keys": ("recipe_guid",),
        "fields": ("name",),
    },
    "skills.csv": {
        "keys": ("tree_guid", "skill_id"),
        "fields": ("name", "description"),
        "optional_fields": (
            "per_level_description", "node_type", "class_type", "cost",
            "max_level", "level_index", "position_x", "position_y",
            "inactive_icon_ref", "active_icon_ref", "active_item_ref",
            "active_item_id", "ui_value_localizations", "ui_values",
            "ui_value_formats", "ui_value_signed", "config_values",
        ),
    },
    "spawns.csv": {
        "keys": ("logic_guid", "config_id", "template_ref"),
        "fields": ("name",),
    },
    "enemy-stats.csv": {
        "keys": ("template_guid",),
        "fields": ("boss_name",),
    },
    "journal-quests.csv": {
        "keys": ("registry_guid", "quest_id"),
        "fields": ("name", "referenced_document_name"),
    },
    "quest-entries.csv": {
        "keys": ("registry_guid", "quest_id", "position"),
        "fields": ("name", "text"),
    },
    "journal-item-sets.csv": {
        "keys": ("registry_guid", "set_id"),
        "fields": ("category_name", "set_name"),
    },
}


COMPANION_CSVS = {
    "skill-links.csv": (
        "tree_guid", "link_id", "source_skill_id", "target_skill_id",
        "bidirectional",
    ),
    "skill-icon-sources.csv": (
        "tree_guid", "skill_id", "state", "icon_ref",
    ),
    "icon-manifest.csv": (
        "sample_item_guid", "icon_ref", "icon_guid", "part_count",
        "data_part", "width_part", "height_part", "format_part", "width",
        "height", "format", "content_size", "status", "path",
    ),
}


OPTIONAL_COMPANION_CSVS = {
    "skill-configurations.csv": (
        "tree_guid", "skill_id", "simple_count", "scaled_count",
        "opaque_value",
    ),
    "skill-configuration-values.csv": (
        "tree_guid", "skill_id", "group", "position", "variant_type",
        "value_json", "status", "error",
    ),
    "crafting-stations.csv": (
        "guid", "part", "crafting_prop_guid", "crafting_prop_id", "name",
        "item_ref", "item_id",
    ),
    "workshops.csv": (
        "registry_guid", "kind", "is_npc", "hidden_in_journal",
        "workshop_guid", "workshop_id", "name", "item_ref", "item_id",
        "upgrade_item_categories", "upgrade_weapon_types",
        "upgrade_class_alignments",
    ),
    "npcs.csv": (
        "collection_guid", "npc_id", "name", "debug_name",
        "is_crafting_assistant", "roaming_range", "workshop_id",
        "workshop_label", "item_ref", "item_id", "character_preset_ref",
        "character_preset_id",
    ),
    "map-marker-types.csv": (
        "registry_guid", "marker_id", "name", "sorting_category",
        "sorting_weight", "highlightable", "fast_travel", "custom_marker",
        "show_label", "show_range", "show_above_fog", "filterable",
        "icon_ref", "muted_icon_ref", "icon_display_size",
        "minimize_above_zoom", "hide_above_zoom", "scale_with_zoom",
    ),
}


ICON_PATH = re.compile(r"icons/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.png")


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or ()), list(reader)


def row_key(row: dict[str, str], fields: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(row[field] for field in fields)


def write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    output_mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent,
    )
    try:
        # mkstemp deliberately creates 0600 files. Preserve the checked-in
        # data file's mode so the Gunicorn service account can read the
        # atomically replaced export after a site reload.
        os.fchmod(descriptor, output_mode)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def install_companion_csv(client_export: Path, server_data: Path, filename: str) -> int:
    expected_fields = (COMPANION_CSVS | OPTIONAL_COMPANION_CSVS)[filename]
    source = client_export / filename
    fields, rows = read_csv(source)
    if tuple(fields) != expected_fields:
        raise ValueError(f"{filename}: unexpected columns")

    if filename == "skill-links.csv":
        _, skill_rows = read_csv(client_export / "skills.csv")
        skills = {(row["tree_guid"], row["skill_id"]) for row in skill_rows}
        for row in rows:
            tree_guid = row["tree_guid"]
            if ((tree_guid, row["source_skill_id"]) not in skills
                    or (tree_guid, row["target_skill_id"]) not in skills):
                raise ValueError("skill-links.csv: link references an unknown skill")
    elif filename in {
        "skill-icon-sources.csv", "skill-configurations.csv",
        "skill-configuration-values.csv",
    }:
        _, skill_rows = read_csv(client_export / "skills.csv")
        skills = {(row["tree_guid"], row["skill_id"]) for row in skill_rows}
        if any((row["tree_guid"], row["skill_id"]) not in skills for row in rows):
            raise ValueError(f"{filename}: row references an unknown skill")
        if filename == "skill-configuration-values.csv":
            seen = set()
            for row in rows:
                if row["group"] not in {"simple", "scaled"}:
                    raise ValueError(f"{filename}: invalid configuration group")
                key = (
                    row["tree_guid"], row["skill_id"], row["group"],
                    row["position"],
                )
                if key in seen:
                    raise ValueError(f"{filename}: duplicate configuration row")
                seen.add(key)
                if row["status"] == "exported":
                    if not row["variant_type"] or not row["value_json"]:
                        raise ValueError(f"{filename}: incomplete exported value")
                    try:
                        json.loads(row["value_json"])
                    except json.JSONDecodeError as error:
                        raise ValueError(
                            f"{filename}: invalid variant JSON",
                        ) from error
    elif filename == "icon-manifest.csv":
        for row in rows:
            if row["status"] != "exported_png":
                continue
            relative = row["path"]
            if not ICON_PATH.fullmatch(relative):
                raise ValueError(f"icon-manifest.csv: unsafe icon path {relative!r}")
            icon = client_export / relative
            if not icon.is_file() or icon.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
                raise ValueError(f"icon-manifest.csv: invalid PNG {relative!r}")

    write_csv(server_data / filename, fields, rows)
    return len(rows)


def install_icons(client_export: Path, static_icons: Path) -> int:
    _, rows = read_csv(client_export / "icon-manifest.csv")
    exported = [row for row in rows if row["status"] == "exported_png"]
    expected_names = {Path(row["path"]).name for row in exported}
    static_icons.mkdir(parents=True, exist_ok=True)
    for row in exported:
        source = client_export / row["path"]
        target = static_icons / source.name
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{source.name}.", suffix=".tmp", dir=static_icons,
        )
        try:
            with os.fdopen(descriptor, "wb") as handle, source.open("rb") as source_handle:
                shutil.copyfileobj(source_handle, handle)
            os.chmod(temporary_name, 0o644)
            os.replace(temporary_name, target)
        except Exception:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass
            raise

    # Only remove UUID-named PNGs previously managed by this importer. Other
    # hand-authored/static artwork in the directory is outside its authority.
    for existing in static_icons.glob("*.png"):
        if ICON_PATH.fullmatch(f"icons/{existing.name}") and existing.name not in expected_names:
            existing.unlink()
    return len(exported)


def merge_file(server_path: Path, client_path: Path, spec: dict) -> dict[str, int]:
    server_fields, server_rows = read_csv(server_path)
    client_fields, client_rows = read_csv(client_path)
    keys = spec["keys"]
    merge_fields = list(spec["fields"])

    required = set(keys) | set(merge_fields)
    if not required.issubset(server_fields) or not required.issubset(client_fields):
        raise ValueError(f"{server_path.name}: expected columns are missing")
    for field in spec.get("optional_fields", ()):
        if field not in client_fields:
            continue
        merge_fields.append(field)
        if field not in server_fields:
            server_fields.append(field)
            for row in server_rows:
                row[field] = ""

    server_keys = {row_key(row, keys) for row in server_rows}
    client_by_key = {row_key(row, keys): row for row in client_rows}
    client_keys = set(client_by_key)
    if len(client_by_key) != len(client_rows):
        raise ValueError(f"{server_path.name}: duplicate client stable key")
    if server_keys != client_keys:
        raise ValueError(
            f"{server_path.name}: stable-key mismatch "
            f"(server-only={len(server_keys - client_keys)}, "
            f"client-only={len(client_keys - server_keys)})"
        )

    changes = {field: 0 for field in merge_fields}
    for server_row in server_rows:
        client_row = client_by_key[row_key(server_row, keys)]
        for field in merge_fields:
            client_value = client_row.get(field, "").strip()
            if client_value and server_row.get(field, "") != client_value:
                server_row[field] = client_value
                changes[field] += 1

    write_csv(server_path, server_fields, server_rows)
    return changes


def update_summary(
    path: Path,
    client_revision: str,
    translations: int,
    asset_status: dict[str, str],
    client_summary: dict[str, str],
) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    values = dict(line.split("=", 1) for line in lines if "=" in line)
    values["client_localization_revision"] = client_revision
    values["translations"] = str(translations)
    values["client_ui_texture_resources"] = asset_status.get(
        "ui_texture_resources", "0",
    )
    values["exported_icons"] = asset_status.get("exported_icons", "0")
    client_count_keys = (
        "skill_links", "skill_icons", "skill_configurations", "crafting_stations",
        "skill_configuration_values", "workshops", "npcs", "map_marker_types",
    )
    for key in client_count_keys:
        if key in client_summary:
            values[key] = client_summary[key]
    ordered_keys = [line.split("=", 1)[0] for line in lines if "=" in line]
    if "client_localization_revision" not in ordered_keys:
        ordered_keys.insert(1, "client_localization_revision")
    for key in client_count_keys:
        if key in values and key not in ordered_keys:
            ordered_keys.append(key)
    path.write_text(
        "".join(f"{key}={values[key]}\n" for key in ordered_keys),
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("server_data", type=Path)
    parser.add_argument("client_export", type=Path)
    parser.add_argument("--client-revision", required=True)
    parser.add_argument(
        "--static-icons", type=Path,
        help="Install validated direct PNG icons into this static directory.",
    )
    args = parser.parse_args()

    asset_status = args.client_export / "asset-status.txt"
    status = dict(
        line.split("=", 1)
        for line in asset_status.read_text(encoding="utf-8").splitlines()
        if "=" in line
    )
    translations = int(status.get("translations", "0"))
    if translations <= 0:
        raise ValueError("client export contains no localization entries")
    client_summary = dict(
        line.split("=", 1)
        for line in (args.client_export / "summary.txt").read_text(
            encoding="utf-8",
        ).splitlines()
        if "=" in line
    )

    for filename, spec in MERGE_SPECS.items():
        changes = merge_file(
            args.server_data / filename,
            args.client_export / filename,
            spec,
        )
        details = ", ".join(f"{field}={count}" for field, count in changes.items())
        print(f"{filename}: {details}")

    for filename in COMPANION_CSVS:
        count = install_companion_csv(args.client_export, args.server_data, filename)
        print(f"{filename}: installed={count}")
    for filename in OPTIONAL_COMPANION_CSVS:
        if not (args.client_export / filename).is_file():
            continue
        count = install_companion_csv(args.client_export, args.server_data, filename)
        print(f"{filename}: installed={count}")

    if args.static_icons:
        icon_count = install_icons(args.client_export, args.static_icons)
        print(f"icons: installed={icon_count}")

    update_summary(
        args.server_data / "summary.txt", args.client_revision, translations,
        status, client_summary,
    )
    print(
        f"summary.txt: client_localization_revision={args.client_revision}, "
        f"translations={translations}"
    )


if __name__ == "__main__":
    main()
