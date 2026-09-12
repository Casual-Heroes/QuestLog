# Elden Ring Reforged regulation audit  -  August 17, 2026

## Source of truth

- Archive: `/home/fulldata/EldenTracker/regulation-bin.zip`
- Archive SHA-256: `96bfea4160e21458c83fdc4bc41f92336f03f4eb1136e0d5e4485a64b39d81e1`
- Reforged regulation version: `11611000`
- DLC marker: `DLC02`
- Contents: 196 extracted regulation parameter files (88,345,401 bytes)
- Converted `GameAreaParam.param.xml` SHA-256: `32c4cf8168e714dc774553a5abadbd8d5b2790ada3b6479ad49c54a94bfd971a`

The binary parameters were converted with the existing WitchyBND/Paramdex workflow. No community wiki values were used to override regulation values.

## Builder data audit

Rebuilding QuestLog's ERR builder data from the supplied regulation produced the same authoritative catalogs and calculation inputs already checked into QuestLog:

| Data | Regulation-backed count | Result |
| --- | ---: | --- |
| Weapons | 528 regulation weapons plus the explicit Immortal Coil companion | Match |
| Weapon/affinity variants | 6,302 | Match |
| Armor | 723 | Match |
| Classes | 14 | Match |
| Talismans | 153 regulation entries | Match |
| Attack-element corrections | 81 | Match |
| Calculation curves | 34 plus 3 derived curves | Match |
| Reinforcement tables | 34 | Match |
| Weapon weights | Complete | Match |

The strict runtime scaling audit also passed:

- 529 ERR weapon names
- 6,302 variants
- 160,357 calculated upgrade rows
- zero invalid scaling rows
- zero catalog weapons missing regulation data
- zero regulation weapons missing from the catalog

As a concrete check, Meteoric Ore Blade resolves to Strength B-, Dexterity E, Intelligence C with the regulation coefficients `1.35`, `0.22`, and `1.08`.

AoW compatibility, affinity legality, Somber/Legendary Enkindling rules, and FP
metadata are sourced from the exact ERR regulation tables. The August 18 native
skill and all-pairs follow-up audit found and corrected the remaining stale
database fallback that showed Starscourge Greatswords as `No Skill`:

- 530 ERR database weapon rows audited (528 builder weapons plus `Unarmed` and
  one normalized alias row).
- 530/530 resolve an exact `EquipParamWeapon` rule and native
  `SwordArtsParam` ID.
- 111 inventory Ashes of War and 1,710 exact Enkindling variant rows checked.
- 11,026 ordinary weapon/Ash compatibility pairs checked.
- 529/529 builder weapons have reinforcement ceilings matched to their exact
  builder regulation entry.
- 233 locked `+10` weapon rules are eligible for the compatible Legendary
  Enkindling path; zero non-`+10` weapons are eligible.
- 45 locked `+25` weapon rules remain fixed and are not treated as Somber.
- Zero weapons without a compatible option in an enabled mounting path.
- Starscourge Greatswords resolves weapon row `4050000` to Sword Arts row
  `1032`, `Starcaller Cry`, including its L2 and R2 follow-up FP inputs.
- ERR Dual Catalysts now use the union of the exact Glintstone Staff and Sacred
  Seal compatibility flags instead of the non-regulation label `Dual Catalyst`.

Sixty native Sword Arts rows intentionally have blank Paramdex labels. Their
numeric IDs, costs, and compatibility remain regulation-backed while the
player-facing name falls back to QuestLog's curated ERR skill catalog.
Descriptions remain editorial/message-text data rather than being inferred from
parameter values.

## Boss regions

`GameAreaParam` contains named encounter rows in the form `[area] boss`. QuestLog now has a conservative synchronizer that uses those rows to correct boss regions and locations without guessing:

- 209 named encounter rows map to a QuestLog macro region.
- `Finger Ruins / Fallingstar Beast` remains intentionally unresolved because the parameter label does not say which Finger Ruins it represents.

```bash
python manage.py sync_err_boss_regions_from_regulation \
  --param-dir /tmp/ERR-current-regulation-bin --json

python manage.py sync_err_boss_regions_from_regulation \
  --param-dir /tmp/ERR-current-regulation-bin --apply
```

The dry run reports every proposed correction first. Apply mode updates both the ERR boss registry and existing ERR session boss rows sharing the same `boss_key`.

Matching rules are intentionally strict:

- Unique boss names may be matched directly.
- Repeated boss names require matching location evidence.
- The immutable location in `boss_key` is retained as fallback evidence when several encounters share a display label such as `Minor Erdtree`; this keeps repeat audits deterministic.
- Unresolved rows are left unchanged.
- Legacy dungeons remain readable locations but are grouped under the correct run-tracker macro region.
- Existing useful locations such as `Castle Ensis` are preserved when the parameter only identifies the broader region.

This corrects proven inherited errors such as Necromancer Garris being assigned to Hidden Path to the Haligtree instead of Sage's Cave. It does not fabricate a location for encounters that the parameter cannot identify uniquely.

## Rune Piece locations

This archive is not enough to publish trustworthy Rune Piece locations by itself.

What it provides:

- `ItemLotParam_map` and `ItemLotParam_enemy`: item-lot contents by numeric goods ID.
- `ShopLineupParam`: shop inventory by numeric goods ID.
- `WorldMapPointParam`: map marker/grace coordinates.
- `GameAreaParam`: named encounter/area evidence.

What it does not provide:

- ERR FMG message text that maps an added item's displayed name, such as a Rune Piece, to its numeric goods ID.
- MSB map placement records that connect a map pickup/object to an item lot and region.
- Event scripts that award items outside ordinary map lots.

Therefore, QuestLog must not infer Rune Piece locations from nearby IDs or marker coordinates. The next complete extraction needs ERR's FMG text bundles plus MSB and event data. Once the Rune Piece goods IDs are known, the item-lot and shop parameters in this archive can be joined to those placement sources and turned into exact, cited locations.

## Verification

Focused AoW/weapon/builder suite: 102 tests passed. The broader SoulsLike
regression pass (excluding two pre-existing NRFTW layout assertions unrelated
to regulation data) passed 253 tests across saving, loading, desktop routes,
history, calculations, boss data, AoW/Enkindling rules, and write security.

The only emitted Django system warning was the existing `admin_tools.W001` template-loader warning; it is unrelated to ERR data.
