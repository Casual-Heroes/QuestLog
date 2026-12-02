"""Account-backed Crimson Desert loadouts and immutable revisions."""

from __future__ import annotations

import json

from sqlalchemy import text

from app.public_errors import PublicInputError
from .release import BUILD, BUILDER_SLOTS, equipment_by_id


BUILD_TABLE = "cd_builds"
VERSION_TABLE = "cd_build_versions"
SLOT_KEYS = {key for _group, key, _label, _description in BUILDER_SLOTS}


def canonical_snapshot(snapshot):
    return json.dumps(
        snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )


def normalize_snapshot(payload):
    """Keep only catalog-backed equipment that is valid for its saved slot."""
    payload = payload if isinstance(payload, dict) else {}
    catalog = equipment_by_id()
    normalized_slots = {}
    raw_slots = payload.get("slots") or {}
    if not isinstance(raw_slots, dict):
        raise PublicInputError("The saved loadout is not valid.")
    for slot, raw in raw_slots.items():
        slot = str(slot or "").strip().casefold()
        if slot not in SLOT_KEYS or not isinstance(raw, dict):
            continue
        nested=raw.get('item') if isinstance(raw.get('item'),dict) else {}
        item_id = str(raw.get("id") or nested.get("id") or "").strip()
        item = catalog.get(item_id)
        if not item or slot not in item.get("slots", ()):
            raise PublicInputError("One selected item does not fit its loadout slot.")
        tiers = item.get("stats_by_tier") or ()
        try:
            tier = int(raw.get("tier") or 0)
        except (TypeError, ValueError):
            tier = 0
        tier = max(0, min(tier, max(0, len(tiers) - 1)))
        normalized_slots[slot] = {"id": item_id, "tier": tier}
    name = " ".join(str(payload.get("name") or "").split())[:200]
    description = str(payload.get("description") or "").strip()[:2000]
    return {
        "schema_version": 1,
        "source_build": BUILD,
        "name": name or "Crimson Desert Build",
        "description": description,
        "is_public": bool(payload.get("is_public")),
        "slots": normalized_slots,
    }


def snapshot_from_row(row):
    if not row:
        return {}
    raw = row.get("snapshot_json") if hasattr(row, "get") else None
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def read_snapshot(snapshot):
    """Resolve historical selections without deleting them or reviving raw gear."""
    snapshot=snapshot if isinstance(snapshot,dict) else {}
    raw=snapshot.get('slots') or {}
    if not isinstance(raw,dict):raise ValueError('The saved loadout is not valid.')
    catalog=equipment_by_id();valid={};unavailable=[]
    for slot,selection in raw.items():
        if slot not in SLOT_KEYS or not isinstance(selection,dict):continue
        nested=selection.get('item') if isinstance(selection.get('item'),dict) else {}
        key=str(selection.get('id') or nested.get('id') or '')
        item=catalog.get(key)
        if item is None or slot not in item.get('slots',()):
            unavailable.append({'slot':slot,'id':key,'status':'unavailable_player_equipment'})
        else:valid[slot]=selection
    return normalize_snapshot({**snapshot,'slots':valid}),unavailable


def present_snapshot(snapshot):
    snapshot,unavailable = read_snapshot(snapshot)
    catalog = equipment_by_id()
    slots = {}
    for slot, selection in snapshot["slots"].items():
        item = catalog.get(selection["id"])
        if item:
            slots[slot] = {"item": item, "tier": selection["tier"]}
    count=len(slots)
    for row in unavailable:slots[row['slot']]={'item':None,'id':row['id'],'status':row['status']}
    return {**snapshot, "slots": slots, "equipped_count": count,'unavailable_count':len(unavailable)}


def record_version(db, build_id, snapshot, created_at, reason="save"):
    payload_json = canonical_snapshot(snapshot)
    latest = db.execute(text(f"""
        SELECT version_number, snapshot_json
        FROM {VERSION_TABLE}
        WHERE build_id=:build_id
        ORDER BY version_number DESC LIMIT 1
    """), {"build_id": build_id}).mappings().first()
    if latest and str(latest["snapshot_json"] or "") == payload_json:
        return int(latest["version_number"]), False
    version = int(latest["version_number"] if latest else 0) + 1
    db.execute(text(f"""
        INSERT INTO {VERSION_TABLE}
            (build_id, version_number, snapshot_json, changes_json,
             change_reason, created_at)
        VALUES
            (:build_id, :version, :snapshot, :changes, :reason, :created_at)
    """), {
        "build_id": build_id,
        "version": version,
        "snapshot": payload_json,
        "changes": json.dumps(["Loadout saved"]),
        "reason": str(reason or "save")[:32],
        "created_at": int(created_at),
    })
    return version, True
