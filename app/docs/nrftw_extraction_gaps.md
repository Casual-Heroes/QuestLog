# NRFTW extraction gaps for QuestLog realm, map, and build features

This is the next extractor contract for the Early Access snapshot. The current
nine-feed release is strong reference data, but several records are engine
definitions without the joins needed for player-facing tools. Emit stable decimal
string IDs and explicit `null` values. Do not make the website infer relationships
from internal-name prefixes.

## 1. Realm and save-state feed

Provide a sanitized, versioned schema plus at least one personal-data-removed save
fixture containing:

- realm identity, build/version, creation/update timestamps, difficulty, and host;
- completed and active town projects, start/completion timestamps, and vendor tiers;
- active/completed bounties, challenges, activities, outbreaks, and world events;
- event reset/expiry timestamps and daily/weekly rotation identifiers;
- defeated bosses and variants, opened one-time objects, unlocked shortcuts,
  discovered whispers, activated fast-travel points, and quest state;
- character-to-realm membership and the state shared between co-op players.

Every saved value must join a stable ID in the public definition feeds. Document
whether each field is character-scoped, realm-scoped, account-scoped, or temporary.

## 2. Activities, projects, rewards, and loot

Normalize these joins:

```text
activity -> display type enum -> region/location -> completion criteria
         -> reward table(s) -> loot source(s) -> item/filter rows
town project -> ordered stage -> activity -> timer -> materials -> unlock result
world event -> player-facing event -> states -> region -> enemies/bosses -> rewards
loot source -> every boss/activity/vendor/object/reward consumer
```

Include authoritative enum labels for `ActivityType`, boon `Type`, item/loot
`Filter`, rarity masks, project `Source`, event states, and all other numeric public
categories. Include refresh cadence, player-count routing, prerequisites, and
availability conditions in normalized form.

Audit activity localization joins. For example, activity
`3194094232532922417` has internal name `whittackerVendorLevel4` but currently
inherits the English display name `Grinnich Level 4`. QuestLog falls back to the
internal activity name for upgrade/restock records until this is corrected.

## 3. Vendors

For every vendor and tier provide:

- localized name, role/services, region, named location, and map coordinates;
- unlock quest/activity and required town project;
- stock/reward table joins for every level, including fixed and randomized items;
- buy/sell/barter multipliers, quantities, rarity rules, and restock schedule;
- crafting/refining/upgrade services unlocked at each tier;
- icon or portrait source when genuinely present.

## 4. Interactive map

Provide a map-safe feed for regions and points of interest:

- localized area/subarea names and parent hierarchy;
- a usable world-to-map transform and legal/source map background assets;
- POI type enum, coordinates, floor/layer, region, display name, icon, and notes;
- fire pits/fast travel, cooking and crafting stations, vendors, bosses/enemies,
  quests, whispers, chests, doors, elevators, ladders, gathering/material nodes,
  housing, and other meaningful interactives;
- respawn/reset behavior and the stable save flag for trackable POIs;
- region-to-enemy, boss, material, activity, quest, and event joins.

Raw collision, navigation, mesh, or cinematic data is not needed.

## 5. Character and builder calculations

The current calculation feed only supplies intrinsic weapon stats. Add verified:

- character attributes, level progression, requirements, and derived-stat curves;
- equipment capacity and burden thresholds;
- weight, armor, poise, resistances, requirements, and upgrade stats for armor,
  shields, quivers, rings, and all other equipped items;
- weapon `Class` enum labels (rune compatibility uses this field, not
  `ItemType.WeaponType`);
- rune action/focus costs, gems, sockets, enchantments, rarity, quality, interval
  rolls, and status-effect application;
- status-effect definitions, buildup/decay, duration, stacking, resistances, and
  icons;
- fixture-tested final-stat examples from known characters/builds.

Boons/Echoes are temporary Crucible-run modifiers. Export their normalized modifier
effects, Trace costs, prerequisites/exclusions, rarity/tier, stacking rules, and
run-lifetime state. They should feed a separate Crucible-run planner rather than the
permanent equipment build.

## 6. Quests, gestures, whispers, and guides

Provide localized quest definitions and ordered steps, prerequisites, branching,
NPCs, regions/coordinates, rewards, failure/reset behavior, and save-state keys.
Provide gestures with unlock source and icon. Provide whispers with localized title,
text/audio metadata, region/coordinates, prerequisites, and discovery save flag.

## 7. Rune presentation cleanup

The current modifier feed has 262 internal rune records but only 250 distinct
localized presentations. Examples include 11 records resolving to `Skyfall Shot`
and two resolving to `Armageddon`. Emit:

- one canonical public rune record per actual obtainable rune;
- aliases/internal action records in a separate `aliases` collection;
- an authoritative rune -> weapon `Class` join;
- corrected localization joins where an internal action accidentally inherits a
  different rune's name and description;
- whether each alias is obtainable, legacy, test-only, or an action implementation.

QuestLog currently collapses exact localized aliases for display and retains one
canonical stable ID. The extractor should make that decision authoritative.
