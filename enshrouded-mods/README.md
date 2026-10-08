# ShroudQuest Enshrouded mods

This workspace contains source for ShroudQuest EML mods. Nothing in this
directory is deployed to the live Enshrouded server automatically.

## Current server baseline

- Dedicated server revision: `1024233` (`0.9.1.2`, Update 8)
- KFC format: `KFC3`
- Indexed resources: `42,599`
- Runtime: `GE-Proton11-7`
- Live game directory: `/mnt/gamestoreage1/ShroudQuest01/enshrouded/2278520`

## First mod: shroudquest-discovery

The discovery mod is read-only with respect to game data. With EML's `export`
capability enabled, it writes:

- `shroudquest/resource-types.txt`
- `shroudquest/balancing-table.txt`
- `shroudquest/summary.txt`

These exports, together with EML's generated `.cache/lua/base.lua` and
`.cache/lua/types.lua`, are the inputs for version-correct balance, item,
recipe, loot, building, localization, and asset mods.

Do not deploy this directory until the server has a verified backup and the
EML proxy DLL has been tested against the current dedicated-server build.

## Reviewed inputs

- Loader bundle: EML/kfc-parser `v0.1.2`; every binary matches the SHA-256
  digest published by the upstream GitHub release.
- Ember archive: readable Lua source with no bundled executables or obvious
  network/process/file-system escape code. Its internal manifest says `2.2.0`,
  although the downloaded ZIP filename says `2.0.0`.
- Progression profiles: see `profiles/`. Only one profile should be copied to
  Ember's `src/User_Config_Overrides.lua` at a time.

See `audit-2026-09-30.md` for the capability and deployment assessment.
The build-specific item analysis is in
`research/kfc-1024233-item-levels.md`.
