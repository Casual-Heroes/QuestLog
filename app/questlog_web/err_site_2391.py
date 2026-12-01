"""Public catalog and atlas additions backed by the ERR 2.3.9.1 handoff."""
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
from pathlib import Path

from .err_crystal_tear_locations import crystal_tear_reward_markers

ROOT = Path(__file__).resolve().parents[1] / 'runtime_data/err_map_site/releases/err-2.3.9.1-site-v1'
SHA256 = '1957992e683a77d00605b901eecebaf3dc44944bbc28bd33f71d67041309afc7'
ACQUISITION_ROOT = ROOT.parent / "err-2.3.9.1-source-acquisitions-v34"
ACQUISITION_SHA256 = 'fac6e633214aaf4992da41fd1bd46d5a6a527f0516fa8ce00074df81f244cbf6'


@lru_cache(maxsize=1)
def _content():
    raw = (ROOT / 'catalog.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise RuntimeError('ERR 2.3.9.1 site catalog checksum mismatch')
    return json.loads(raw)


@lru_cache(maxsize=1)
def _source_acquisitions():
    raw = (ACQUISITION_ROOT / "catalog-acquisitions.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != ACQUISITION_SHA256:
        raise RuntimeError("ERR 2.3.9.1 acquisition checksum mismatch")
    data = json.loads(raw)
    if data["provenance"]["version"] != "2.3.9.1":
        raise RuntimeError("ERR source acquisition release mismatch")
    return data


def apply_goods(rows):
    indexed = {row.get('stable_id'): row for row in rows}
    for source in _content()['goods']:
        current = indexed.get(source['stable_id'])
        if current is None:
            rows.append(deepcopy(source))
            continue
        updated = deepcopy(source)
        updated.pop('route_key')
        current.update(updated)
    for current in rows:
        update = _content()['text_updates'].get(str(current.get('id')))
        if update:
            current.update(update)
        notes = {
            "err:goods:5421": {
                "source_type": "quest_reward", "source_id": 1048570200,
                "label": "Ordina, Liturgical Town",
                "description": "Complete the puzzle in Ordina, Liturgical Town to receive Lesser Evergaol.",
            },
            "err:goods:8868": {
                "source_type": "map_pickup", "source_id": 21000620,
                "label": "Shadow Keep, Church District",
                "description": "Drain the Church District in Shadow Keep, then search the newly accessible area for the prayerbook.",
            },
        }.get(current.get("stable_id"))
        if notes:
            current["acquisitions"] = [*(current.get("acquisitions") or ()), notes]
        source_acquisitions = _source_acquisitions()["acquisitions"].get(current["stable_id"])
        if source_acquisitions:
            current["acquisitions"] = [*(current.get("acquisitions") or ()),
                                       *deepcopy(source_acquisitions)]
    _apply_spirit_tuning(rows)
    from .err_23101 import update_goods
    return update_goods(rows)


def map_markers():
    from app.elden_ring_reforged.spell_acquisitions import spell_markers

    return deepcopy([
        *_content()['markers'], *_source_acquisitions()['markers'], *crystal_tear_reward_markers(), *spell_markers(),
    ])

def apply_builder_spells(payload):
    # Keep historical names addressable for existing saved builds.
    for name, spell in _content()['builder_spells'].items():
        payload['magic'].setdefault(name, deepcopy(spell))
    return payload

def _apply_spirit_tuning(rows):
    """Resolve upgraded Ash acquisition from the current regulation links."""
    from .err_combat_release import category_payload

    spirits = {int(row["id"]): row for row in rows
               if row.get("kind") in {"Spirit Ash", "Named Spirit Ash"}}
    regulation = {source["id"]: source["fields"] for source in category_payload("goods")["rows"]}
    previous_by_target = {}
    originals_by_depleted = {}
    for source in category_payload("goods")["rows"]:
        previous_id = source["id"]
        target_id = source["fields"].get("reinforceGoodsId")
        if previous_id in spirits and target_id in spirits:
            previous_by_target.setdefault(target_id, []).append(previous_id)
        fields = source["fields"]
        depleted_id = fields.get("refId_default")
        depleted = regulation.get(depleted_id, {})
        if (previous_id in spirits and depleted_id in spirits
                and fields.get("useLimitSummonBuddy") == 1
                and depleted.get("isRemoveItem_forGameClear") == 1
                and depleted.get("iconId") == fields.get("iconId") != 0
                and spirits[depleted_id]["name"] == f"Depleted {spirits[previous_id]['name']}"):
            originals_by_depleted.setdefault(depleted_id, []).append(previous_id)
    for depleted_id, original_ids in originals_by_depleted.items():
        target = spirits[depleted_id]
        if len(original_ids) != 1 or target.get("acquisitions"):
            continue
        original = spirits[original_ids[0]]
        target["acquisitions"] = [{
            "source_type": "depleted_form",
            "label": original["name"],
            "description": f"This is the depleted form of {original['name']}. See that ash for acquisition.",
            "url": f"/soulslike/database/elden-ring-reforged/goods/{original['route_key']}/",
            "source_id": original_ids[0],
        }]
    for target_id, previous_ids in previous_by_target.items():
        target = spirits[target_id]
        if len(previous_ids) != 1 or target.get("acquisitions"):
            continue
        previous = spirits[previous_ids[0]]
        if previous["name"] == target["name"]:
            continue
        target["acquisitions"] = [{
            "source_type": "spirit_tuning",
            "label": "Roderika, Spirit Tuner · Roundtable Hold",
            "description": f"Have Roderika upgrade {previous['name']} to obtain {target['name']}.",
            "url": "/soulslike/database/elden-ring-reforged/npcs/npc-115-roderika-spirit-tuner/",
            "source_id": previous_ids[0],
        }]
