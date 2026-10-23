# ShroudQuest Enshrouded mods

This workspace contains source for ShroudQuest EML mods. Nothing in this
directory is deployed to the live Enshrouded server automatically.

## Current server baseline

- Dedicated server revision: `1265863` (`release_1.0`, build `25936466`)
- KFC format: `KFC4`
- Indexed resources: `43,938`
- Runtime: `GE-Proton11-7`
- Live game directory: `/mnt/gamestoreage1/ShroudQuest01/enshrouded/2278520`

The server now uses the reviewed KFC4-compatible EML build and Ember loads
successfully on revision `1265863`. Keep a verified backup before replacing
the loader or installing additional runtime mods.

## First mod: shroudquest-discovery

The discovery mod is read-only with respect to game data. With EML's `export`
capability enabled, it writes:

- `shroudquest/resource-types.txt`
- `shroudquest/balancing-table.txt`
- `shroudquest/summary.txt`

These exports, together with EML's generated `.cache/lua/base.lua` and
`.cache/lua/types.lua`, are the inputs for version-correct balance, item,
recipe, loot, building, localization, and asset mods.

Do not deploy this directory until the server has a verified backup and a
KFC4-compatible EML proxy DLL has been tested against the current dedicated-
server build.

## Reviewed inputs

- Loader bundle: EML/kfc-parser `v0.1.2`; every binary matches the SHA-256
  digest published by the upstream GitHub release.
- Ember archive: readable Lua source with no bundled executables or obvious
  network/process/file-system escape code. Its internal manifest says `2.2.0`,
  although the downloaded ZIP filename says `2.0.0`.
- Progression profiles: see `profiles/`. Only one profile should be copied to
  Ember's `src/User_Config_Overrides.lua` at a time.

See `audit-2026-09-30.md` for the capability and deployment assessment.
The current build-specific analysis is in
`research/kfc-1265863-item-levels.md`; the older Update 8 snapshot remains in
`research/kfc-1024233-item-levels.md` for comparison.

## Wiki exporter

`mods/shroudquest-wiki-export` version 0.11.4 exports items, recipes, skills,
locations, enemy combat components, crafting relationships, quest rewards,
quest titles and objectives, journal recipe unlocks, random-loot eligibility,
gathering inventories, and mineable materials. Client icon export assembles
multipart `UiTextureResource` records before decoding their GPU texture
payloads to PNG. `icon-manifest.csv` identifies the resource part supplying
each required field and reports the result for every referenced icon.
It also exports `item-icon-sources.csv`, `icon-model-manifest.csv`, and
`icon-scene-manifest.csv`. Those files cover model-backed icons that are not
stored as standalone PNG textures and preserve the game's item offset, scale,
exposure, model, scene, mesh, material, and render-content references for the
offline icon-rendering stage.
The skill export preserves the game's node types, class alignments, costs,
rank indices, coordinates, links, effect values, and active/inactive icon
references so the builder can reproduce the real constellation rather than a
synthetic layout. Rust-backed skill configuration variants are inventoried in
`skill-configurations.csv`. With the ShroudQuest EML v0.2.0 safety patch,
`skill-configuration-values.csv` also receives each concrete variant type and
its fallible JSON value so rank-scaled placeholders such as `%k` can be
resolved without recursively crossing Lua userdata metamethods. Safe typed
`uiValues` remain in `skills.csv` as the first player-facing value source.
`WorkshopRegistryResource` and `NpcCollection` produce `workshops.csv`,
`crafting-stations.csv`, and `npcs.csv`; map marker types are read from the
registry's compiled value map.
`item-icon-model-candidates.csv` and `item-icon-entity-candidates.csv` retain
the game's fallback pickup, equipment, placed-entity, and voxel references for
items whose primary `iconModel` field is empty.
The `icon-render/` export contains the referenced compiled model blobs, mesh
layout, model-to-material mapping, decoded material textures at a practical
mip level, and every resource sharing an icon-scene GUID. These are the inputs
for generating model-backed wiki icons without substituting unrelated art.
Version 0.11.4 is an intentional full-render capture with
`EXPORT_RENDER_PAYLOADS` enabled. It exports the compiled model blobs and
material textures needed to build the missing weapon, armour, ammunition,
consumable, and material icons. Expect the export to be substantially larger
and slower than the metadata-only 0.11.3 export. Keep 0.11.3 for ordinary
small follow-up exports after the full icon set has been rendered.
Enemy health remains level-scaled by the game at runtime, while level support,
stamina, damage modifiers, player-count scaling, and damage-type multipliers
are exported directly.
