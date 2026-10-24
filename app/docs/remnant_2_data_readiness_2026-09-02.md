# Remnant 2 data readiness decision

Date: 2026-09-02
Status: **Wait for the full game-data and image export before rebuilding the database or calculator**

## Status addendum — 2026-10-02

This document records the decision made before the replacement handoff arrived.
The repository now contains the version-pinned Remnant II build `16320528`
catalog, release manifests, readiness gates, and original exported image set.
The shared builder, reference APIs, saved builds, and return-status hub were
subsequently enabled against that release adapter.

Remnant II must therefore be classified as a Soulslike product with a hub,
Journeys, and a builder—not as a builder/database-only game. Public legacy
Journey records remain available through Community Journeys. The personal
Remnant II Journey pages and Journey write APIs are still deliberately
unregistered, so restoring Journey creation requires its own authorization,
CSRF, data-contract, and regression review rather than a landing-page link.

The historical analysis below remains useful as the provenance and release-gate
record; its statements about the replacement package being absent are no longer
the current repository state.

## Decision

QuestLog can preserve and display existing public Remnant 2 builds and journeys when the legacy tables exist. It should not reactivate the old builder, reference APIs, collection writes, or calculator as the foundation of the returning product.

The legacy code is a useful domain/schema sketch. It is not a verified game-data package.

## What exists today

`views_r2.py` describes legacy tables and presentation fields for:

- archetypes, skills, perks, and traits;
- long guns, hand guns, melee weapons, weapon mods, and mutators;
- armor, rings, amulets, relics, relic fragments, and fusion fragments;
- bosses, worlds, zones, drops, builds, and run state.

The repository does not contain a Remnant 2 regulation/game export, source hash manifest, patch identity, upgrade curves, formula contract, relationship manifest, or an original image asset package. The TEST database also does not currently contain the legacy `r2_*` tables.

A read-only production inventory found legacy reference rows (estimated InnoDB counts): 14 archetypes, 42 skills, 70 perks, 40 traits, 112 weapons, 99 mods, 66 mutators, 114 armor pieces, 225 rings, 103 amulets, 27 relics, 45 relic fragments, 22 fusion fragments, and 67 bosses. The production `r2_builds`, `r2_runs`, build-equipment, run-boss, and run-item tables currently contain zero rows. This means there is no member build/journey migration pressure: the old catalog can remain offline until the sourced replacement is ready.

The legacy public/write routes are intentionally disabled. The return-status hub remains safe and useful because it degrades when those tables are absent.

## Why the existing material is insufficient

The old weapon shape has only damage, critical chance, weakspot bonus, stagger, type, DLC, image path, and a linked mod. It cannot prove:

- weapon upgrade progression or max-level values;
- fire rate, magazine, reload, range/falloff, ammo, and handling values;
- mod power generation and mod-specific formulas;
- mutator level progression and level-10 behavior;
- archetype level, skill, perk, trait, relic, ring, and amulet interactions;
- additive versus multiplicative stacking order;
- armor, encumbrance, stamina, health, damage reduction, status, and difficulty calculations;
- patch/DLC ownership, source provenance, or whether a value is current.

Reactivating it would create the exact failure mode QuestLog is avoiding elsewhere: polished output whose source and calculation scope cannot be verified.

## Minimum handoff required

The new scan should include:

1. A patch/game version and DLC manifest.
2. Stable source IDs and names for every record.
3. Weapons and every upgrade level, with all combat and handling fields.
4. Mods and mutators, including ranks, conditions, cooldowns, durations, and formulas.
5. Archetypes, levels, skills, perks, traits, and cross-record references.
6. Armor, rings, amulets, relics, fragments, consumables, materials, quests, bosses, worlds, zones, and acquisition/drop relationships.
7. Global curves/constants and enough raw fields to reconstruct the character sheet.
8. Original images mapped to stable record IDs, including an asset hash manifest.
9. A generated file-hash manifest for the complete handoff.

## Import gates

Before enabling a Remnant 2 feature in production:

- validate record counts, IDs, foreign references, duplicate names, and image coverage;
- pin every API response to a source version and manifest hash;
- classify each displayed field as sourced, calculated, verified in game, editorial, or unknown;
- compare representative weapon, armor, archetype, and total-build outputs against in-game screenshots;
- define and test stacking/rounding order rather than inferring it in the UI;
- place all query categories, filters, sorts, and dynamic persistence tables behind explicit allowlists;
- enforce object ownership on private builds/journeys and rate-limit public catalog endpoints;
- ship the read-only database before enabling saves or collection mutation.

## Safe phased return

1. Preserve the return-status hub and any verifiably public legacy journey/build records.
2. Import the immutable versioned data package into TEST.
3. Launch a read-only shared Game Database using the same UX contract as ER/ERR/NRFTW/MS2.
4. Add calculator contracts and “Against My Build” only after in-game parity tests pass.
5. Migrate legacy builds into the new schema with explicit `legacy/unverified` provenance.
6. Re-enable build and journey writes only after authorization and CSRF regression tests pass.

Until the full scan arrives, the correct action is to keep Remnant 2 visibly returning without presenting legacy values as current game truth.
