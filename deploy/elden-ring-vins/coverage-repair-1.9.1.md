# Vins 1.9.1 coverage repair and precise exporter follow-up

November 7, 2026. Source and isolated runtime-data installation; production
Python/template reload remains an owner action. No ER/ERR data substitution,
player writes, credential changes, commits or service restarts.

## Installed and connected

- Preserved the original catalog and its source archive checksums.
- Decoded the supplied CharaInitParam, BaseChrSelectMenuParam and NpcParam using
  checksum-pinned Paramdex layouts and validated PARAM offsets/versions.
- Installed a separate content-addressed derived release. Its records include
  all 3,292 startup rows, 20 menu rows and 7,154 NPC rows. No original export was
  overwritten. Embedded source NPC evidence matches 21,420 field comparisons.
- Connected 15 menu entries with both startup/origin joins. Five legacy CNT menu
  entries have no startup rows and remain explicitly excluded from normal class
  selection, not silently converted into vanilla classes.
- Published Magic, affinity, Crystal Tear and Spirit Ash reference categories
  and matching game-bound API records. Spirit counts include upgrade variants.
- Startup loadout joins revealed player equipment absent from the original
  projected catalog. Added only the explicit source references: 14 weapons,
  ten armor pieces and four talismans. Current totals are 478/630/131 respectively.
  Resolved custom-weapon preset IDs through EquipParamCustomWeapon, not numeric
  offsets, retaining base identity, affinity, reinforcement and Gem references.
  All starting-equipment identities resolve; spells/custom skills remain reference
  data, not an implied full spell/skill simulator in the equipment workspace.
- Weapon calculations now accept verified affinity variants, expose numeric
  scaling coefficients and source-backed weapon status buildup. Per-hit attack
  sequences, proc thresholds, spell damage and full conditional build simulation
  are not claimed by these reference calculations.
- Every one of the 257 published bosses now has a mapped base NPC profile.
  Resolved all missing NPC-profile joins in linked phase contracts using exact
  same-map actor references or globally unique supplied Enemy identities.
- Full transitions, effects, health-flow models and decoded NPC rows are retained
  for detail/API field paging. Shared encounters use the matching primary actor
  for each boss listing rather than borrowing the first actor's health pool.
- List responses contain compact coverage instead of repeating full encounter
  contracts. Class selection preserves current equipment unless the player
  separately confirms applying source-resolved starting items.

Source layouts supply field definitions, not gameplay values from another game.
The decoder pins the primary Paramdex and SoulsFormats revisions in source.
It fails closed for different archives, layouts, sizes, checksums and identities.

## Exact additional extraction needed

The requested narrow supplement arrived November 7:
`erv_1_9_1_localization_supplement.zip`. All 15 class and 28 promoted equipment
text records join the installed source IDs. Its payload SHA256 is
`94da0bce0bd3dc698575466752d26975d0d844f05cd109b2fc97aefdd7d34321`.
The subsequent `erv_1_9_1_complete_handoff.zip` supplied both original packed
banks. Their hashes match the code-pinned item/menu bank hashes; every archive
member passes its manifest checksum. The localization pointer is now selected
on disk. Worker reload and live/browser verification remain pending owner action.
No new regulation export is required for this localization.

The installer verifies archive member hashes, the pinned text payload, exact
menu/startup/text and equipment joins, and both source-bank checksums. Use:

```bash
chwebsiteprj/bin/python manage.py install_erv_localization \
  /mnt/gamestoreage1/modding/EldenRingMods/erv/erv_1_9_1_complete_handoff.zip \
  --activate
```

Only after successful activation should the owner restart QuestLog to clear
worker projection caches. This command never restarts services. Text overlays
preserve raw labels, IDs, numerical fields, acquisition evidence and ER/ERR
isolation; shared catalogs, class presets and API records consume the same rows.

Original exporter request (now fulfilled by this staged supplement):

1. Export the effective Vins English FMG bank(s) referenced by
   BaseChrSelectMenuParam.textId, with source bank/name, ID, localized name and
   class description. Include the menu-to-text joins and source checksums.
2. `coverage-1.9.1.json` lists all 15 exact menu IDs, text IDs and startup IDs.
   Raw menu labels are editor metadata and do not reliably identify the current
   Vins class. For example, menu 2000's raw label is Vagabond, but its active
   startup row is 3102. Do not replace these joins with vanilla defaults.
3. Confirm which menu entries are selectable in the current game if runtime
   availability differs. Preserve legacy CNT classification rather than guessing.
4. The report's `additional_starting_equipment_labels` lists 28 promoted item
   IDs with raw regulation labels. Supply their effective English item names/
   descriptions to replace raw labels with verified localized player text.

No full regulation/map re-export is needed for the recovered boss profiles.
No unresolved NPC-profile join remains in the published contracts at this
receipt. That is not proof that every runtime phase transition, resident effect,
immunity, NG multiplier or effective HP/damage calculation is implemented.

## Reproduce the coverage receipt

```bash
cd /srv/ch-webserver
chwebsiteprj/bin/python manage.py audit_erv_coverage --skip-checks
```

This is read-only and outputs public game evidence, never player records or
credentials. The report includes category counts, source identities, excluded
CNT entries, exact localization IDs and any unresolved runtime joins.

The native Desktop all-game API remains a separate deployment/consent boundary.
Corvus receives the same Vins reference records through its existing game-bound
catalog/search/detail and record-data paths. New categories do not grant write
authority, widen a client token, or enable full build/boss simulations.

## ERR desktop map repair, separate game

The public err_maps producer now builds schema 2 from the normalized ERR atlas
and validated acquisition releases instead of publishing the obsolete 2.3.2.2
MSB graph. Current acquisition version is 2.3.8.1; exact source category versions
and inherited geometry remain explicit provenance, never relabelled as newly
extracted geometry. The corrected payload has 20,428 markers and 602 weapon
acquisition records. Its shape is questlog.err.normalized-atlas.v2.

Desktop must support this schema explicitly: canvas/layers/kinds/markers/records
replace the old raw maps graph. The public reference JSON cache validates the
specific ERR schema-2 contract; it does not automatically update Desktop's map
renderer or execute downloaded code. Unsupported clients retain their verified
old cache and must display its actual version, not pretend it is current.

## Activation

The versioned Vins asset is collected independently. Owner restarts QuestLog
after reviewing the candidate, then checks restricted Vins classes, Magic,
weapons and boss detail pages, and the public data manifest/download hash.
Keep Vins' existing hub restriction. No public-access or service policy changed.
Source tests and collected assets are not live authenticated route acceptance.

Final regression receipt: 394 tests passed with no skips, including both opt-in
nginx/socket integration tests and the pinned real-handoff decoder tests. Source
matching includes 21,420 NPC-field comparisons, 155,000 armor-field comparisons,
and 381 talisman-field comparisons. The existing admin_tools.W001 warning remains.
Node syntax and diff whitespace checks passed. No full interactive browser test
is claimed: local Chromium could not start because libnspr4.so is unavailable.
