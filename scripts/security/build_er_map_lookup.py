"""Compile base equipment evidence from the reviewed 1.17.3 static pair into a new directory."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import sys

from app.corvus_gateway import views
from app.questlog_web.er_base_map import prepare_equipment

BASE_INDEX = "e32fb45dd1654f82ac249f1dd18f17678553ea34b4874ce72886b7f4ce1ff4a0"
BASE_PACK = "ab1b60fc53ee2be1e943b5d8b4cad40e8c09bd6038ed60c79a18c7db4de23aca"
CATEGORIES = {"weapons", "armor", "talismans"}


def encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def compile_pair(source: Path, output: Path) -> None:
    data = (source / "records.json").read_bytes()
    raw = (source / "index.json").read_bytes()
    if sha256(data).hexdigest() != BASE_PACK or sha256(raw).hexdigest() != BASE_INDEX:
        raise ValueError("Unreviewed input")
    index = json.loads(raw)
    spans = {}
    replacements = {}

    def register(span):
        spans.setdefault(tuple(span), []).append(span)

    def read(span):
        start, size = span
        return json.loads(data[start:start + size])

    for entry in index["records"]:
        register(entry["raw"])
        register(entry["public"])
        if entry["category"] not in CATEGORIES:
            continue
        row = read(entry["raw"])
        old = read(entry["public"])
        if row["stable_id"] != entry["key"] or old["name"] != row["name"]:
            raise ValueError("Equipment identity mismatch")
        prepare_equipment([row])
        if not old["location_evidence"].get("map_url") and not any(
            loc.get("site_projection") or loc.get("site_xy") for loc in row["exact_locations"]
        ):
            continue
        updated = views._record_with_evidence("elden_ring", row)
        old["location_evidence"] = views._location_evidence(updated)
        if len(row["exact_locations"]) == 1 and row["exact_locations"][0].get("location_name"):
            row["acquisition_summary"] = updated["acquisition_summary"]
        old["relationships"] = views._record_relationships(updated)
        old["data"] = views._json_safe(updated)
        replacements[tuple(entry["raw"])] = encode(row)
        replacements[tuple(entry["public"])] = encode(old)
    for category, group in index["analysis"].items():
        for fields in group.values():
            for span in fields.values():
                register(span)
                if category in CATEGORIES and tuple(span) not in replacements:
                    row = read(span)
                    prepare_equipment([row])
                    replacements[tuple(span)] = encode(row)
    pack = bytearray(b"[")
    end = 0
    for key, refs in sorted(spans.items()):
        start, size = key
        if start != end + 1:
            raise ValueError("Incomplete input coverage")
        end = start + size
        if start > 1:
            pack.extend(b",")
        blob = replacements.get(key, data[start:end])
        for ref in refs:
            ref[:] = [len(pack), len(blob)]
        pack.extend(blob)
    if end != len(data) - 1:
        raise ValueError("Unexpected trailing data")
    pack.extend(b"]")
    index["pack_sha256"] = sha256(pack).hexdigest()
    output.mkdir(parents=True, exist_ok=False)
    (output / "records.json").write_bytes(pack)
    (output / "index.json").write_bytes(encode(index))
    print("Compiled", len(spans), "spans,", len(replacements), "equipment spans")
    print(sha256(encode(index)).hexdigest(), index["pack_sha256"], len(pack))


if __name__ == "__main__":
    compile_pair(Path(sys.argv[1]), Path(sys.argv[2]))
