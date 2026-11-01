# Crimson Desert Alfador API

## Purpose

This read-only, owner-bound API lets Alfador answer questions from QuestLog's
promoted Crimson Desert release without receiving arbitrary database or
filesystem access. The contract is stable across game and DLC releases; the
release adapter and evidence change, while endpoint paths and response schemas
remain versioned and compatible.

Current release: `1.0.0.2976`.

## Current verified coverage

- 295 weapons.
- 2,123 armor records.
- 62 accessories.
- 16 companion-equipment records.
- 89 mount/vehicle-equipment records.
- 3,627 consumables, materials, and tools.
- Enhancement-tier display stats.
- Stores, prices, stock semantics, refinement paths, and materials.
- Sockets, passive-skill identities, equipment slots, rarity, icons, and exact
  QuestLog item links.
- Owner-scoped saved builds and Crimson Desert Journeys.

The promoted release does not currently contain player-facing world-location
records. The stable `locations`, `loot`, and `world-rewards` domains therefore
return no records and advertise `awaiting_promoted_evidence`. They are ready for
the upcoming DLC import without requiring a controller route change.

## Discovery and data endpoints

All endpoints require the existing Corvus bearer token.

```text
GET /api/v1/corvus/crimson-desert/manifest/
GET /api/v1/corvus/crimson-desert/{domain}/?q={query}&limit=25&offset=0
GET /api/v1/corvus/crimson-desert/journeys/
GET /api/v1/corvus/me/builds/crimson_desert/{build_id}/analysis/
```

Available domains include:

```text
equipment weapons armor accessories companions mounts items
consumables materials tools stores refinement sockets passive-skills
stats slots rarities release calculation-contract
locations loot world-rewards
```

The existing generic game catalog remains available:

```text
GET /api/v1/corvus/games/crimson_desert/categories/
GET /api/v1/corvus/games/crimson_desert/search/?q=Earthsplitter
GET /api/v1/corvus/games/crimson_desert/records/
GET /api/v1/corvus/games/crimson_desert/records/{record_id}/
```

Generic search results now carry exact item-detail browser actions and the same
store/refinement acquisition evidence as the dedicated domain API.

## Item calculations

Use item analysis for questions such as “How much Attack does Earthsplitter
provide at +0?” Enhancement values are selected tier values; they are not
increments that should be added together.

```http
POST /api/v1/corvus/crimson-desert/item-analysis/
Content-Type: application/json

{
  "item_id": "15100",
  "enhancement_level": 0
}
```

The response contains the complete player-facing item, acquisition evidence,
the selected enhancement row, and verified values. `DDD` is an Attack
contribution and `DPV` is a Defense contribution. Neither is represented as
damage after defense or a complete character-sheet total.

Up to four items can be compared:

```http
POST /api/v1/corvus/crimson-desert/item-compare/
Content-Type: application/json

{
  "items": [
    {"item_id": "15100", "enhancement_level": 0},
    {"item_id": "1000082", "enhancement_level": 0}
  ]
}
```

The API returns a verified stat matrix and intentionally does not declare a
universal winner.

## Build calculations

Non-persistent snapshot analysis and comparison use the same release adapter as
the website builder:

```text
POST /api/v1/corvus/crimson-desert/build-analysis/
POST /api/v1/corvus/crimson-desert/build-compare/
```

Saved-build access is owner-bound on every query. Hydrated responses contain
names, descriptions, selected tiers, stats, acquisition evidence, and exact
database links rather than bare item IDs.

Verified component sums are labeled as selected item components. They are not
silently promoted to complete character-sheet totals.

## Acquisition answers

For “Where is this item?” Alfador must use the acquisition object:

- `verified`: one or more store or refinement methods are supplied.
- `insufficient_data`: no promoted acquisition method is available.
- `world_location_status: not_in_promoted_release`: do not invent a region,
  coordinate, enemy, chest, or quest.

When the DLC handoff promotes locations, loot, or rewards, those records enter
the existing domains and item acquisition relationships. The controller keeps
using the same routes.

## Explicit calculation boundaries

This release does not support:

- Boss matchups.
- Damage after defense.
- DPS or attack timing.
- Critical combat simulation.
- Status-proc simulation.
- Conditional or percentage loadout stacking.
- Treating unknown values as zero.

These are evidence boundaries, not missing model instructions. A future release
may expand them only after its calculation contract is validated and promoted.

## DLC promotion requirements

Each new release must:

1. Receive a distinct release ID and pinned checksums.
2. Pass importer, catalog, relationship, and calculation-contract validation.
3. Preserve prior releases rather than merging records silently.
4. Advertise its coverage and unsupported domains through the manifest.
5. Keep stable IDs or publish explicit replacement relationships.
6. Verify representative weapons, armor, stores, refinement, locations, and
   Journey-linked builds before activation.

Alfador should cache by release ID, endpoint schema, build revision, and request
parameters. It must invalidate that cache when the manifest release changes.
