# LoadoutDB Review and QuestLog SoulsLike Database Direction

Reviewed September 2, 2026. Reference pages:

- https://loadoutdb.com/
- https://loadoutdb.com/lords-of-the-fallen
- https://loadoutdb.com/lords-of-the-fallen/planner
- https://loadoutdb.com/lords-of-the-fallen/builds
- https://loadoutdb.com/lords-of-the-fallen/weapons
- https://loadoutdb.com/lords-of-the-fallen/armor
- https://loadoutdb.com/lords-of-the-fallen/runes
- https://loadoutdb.com/lords-of-the-fallen/bosses
- https://loadoutdb.com/lords-of-the-fallen/changes

## Product conclusion

QuestLog should add the same kind of regulation-backed, searchable knowledge
layer for Elden Ring, Elden Ring Reforged, No Rest for the Wicked, and Mortal
Shell II. It must use one shared design and shared component system.

It should not become a disconnected database clone. Every record should connect
to the QuestLog loop:

`Find it -> compare it -> add it to a build -> collect it in a journey -> see how it performed`

## What LoadoutDB gets right

1. The game database is immediately understandable. Category names and record
   counts tell the user what exists before they click.
2. Tables answer comparison questions directly. Search, category filters,
   upgrade-state toggles, and sortable columns make “which item is better?” a
   data operation instead of a wiki hunt.
3. The planner ranks every compatible weapon at the player's current stats.
   Equipped items and the wider database use the same calculation.
4. Detail pages explain the item, not merely list fields. Weapon pages include
   upgrade levels, damage, scaling, requirements, guard values, status values,
   upgrade cost, acquisition, and a direct planner action.
5. Boss pages distinguish absorption, raw defence, status thresholds,
   immunities, phases, drops, and location. Explanations say how to interpret
   the values.
6. Provenance is visible. Datamined, modelled, verified-in-game, and unknown
   values are not presented as equally certain.
7. Simple and advanced detail modes let one page serve normal players and data
   researchers.
8. Build guides use the same calculator as the planner and explain tradeoffs,
   runner-up choices, starting class efficiency, armor, and acquisition path.
9. Patch pages are produced from data diffs rather than depending only on patch
   notes.
10. Stable item and category URLs make the database useful for search and
    direct sharing.

## What QuestLog should improve rather than copy

1. LoadoutDB is calculation-first but has no persistent character journey.
   QuestLog can show whether an item is owned, wanted, equipped, tested, or used
   to defeat a boss.
2. Static build guides are theory. QuestLog can add evidence states:
   Theorycrafted, Currently Testing, Boss Cleared, and Completed Journey.
3. A boss page should evaluate the selected or active build against that boss,
   not stop at generic weaknesses.
4. QuestLog already has saved builds, revisions, sessions, boss walls,
   collections, and tracker data. Database actions must update those objects
   instead of creating another isolated list.
5. LoadoutDB's pending-game cards can become stale. QuestLog should only expose
   live player tools in primary navigation; incomplete tools remain unlisted.
6. We should adopt interaction patterns, not copy LoadoutDB assets, wording,
   branding, source code, or exact visual design.

## Shared information architecture

Player-facing name: **Game Database**. Supporting language can call it the
Arsenal when the page is equipment-focused.

One shared page shell provides:

- Game selector in the same position on every page.
- Patch/release badge and data-source summary.
- Search across the current game.
- Category navigation.
- Simple / Full Data preference remembered for the account or browser.
- Source-confidence badges with a common meaning.
- Add to Build, Add to Items to Collect, Mark Collected, and Compare actions
  when those actions are valid.

The shared category vocabulary is adapted, not forced:

| Shared concept | Elden Ring | ERR | NRFTW | Mortal Shell II |
| --- | --- | --- | --- | --- |
| Weapons | Weapons | Weapons | Weapons | Weapons |
| Defense | Armor | Armor | Armor and shields | Shells |
| Build modifiers | Talismans | Talismans, fortunes, curios, binding runes | Rings, runes, gems, modifiers | Tarstones and shell upgrades |
| Abilities | Sorceries, incantations, Ashes of War | Magic, Ashes of War, Enkindling | Runes and actions | Weapon actions and shell abilities |
| Encounters | Bosses | Bosses | Bosses | Bosses and minibosses |
| World acquisition | Items and map entities | Items and ERR map entities | World, crafting, gathering | Items and known placements |
| Patch history | Vanilla diffs | Vanilla vs ERR and ERR version diffs | Steam-build snapshots | Retail-build snapshots |

## Page contracts

### Game Database home

- Game identity, active patch, verified data counts, and last import date.
- Category cards with counts and a plain-language description.
- Continue the active build or journey when available.
- Recent patch changes and known data gaps.
- No raw ingestion/admin status in the player-facing page.

### Category list

- Immediate search and meaningful filters.
- Sortable columns; selected sort survives pagination and sharing.
- Base, maximum, and Current Build calculation modes when applicable.
- Dense desktop table and readable mobile cards built from the same fields.
- Columns are game-specific but the control placement does not move.
- Each row exposes Compare, Add to Build, and collection state without hiding
  the link to its full detail page.

### Item detail

- Identity, category, requirements, weight, slots, and acquisition.
- Upgrade curve and calculation at the selected build's stats.
- Every decoded effect itemized, including negative or conditional effects.
- Source/confidence badge beside the relevant group, not one vague badge for
  the entire page.
- Compare with equipped item.
- Add to active build or Items to Collect.
- Builds and journeys that used the item, subject to privacy.
- Internal keys and raw coefficients only in Full Data mode.

### Boss detail

- Health, phases, defense/absorption, status thresholds, immunities, drops,
  location, and patch identity.
- Explain whether lower or higher is better for every resistance model.
- **Against My Build** panel: effective damage lanes, useful statuses,
  ineffective effects, requirement failures, and owned alternatives.
- Continue or focus the boss in the active journey.
- Community builds that actually cleared the boss, separated from untested
  theorycraft.

### Planner database panel

- Rank all weapons for the current attributes, upgrade level, affinity, and
  active effects.
- Separate incomparable groups such as melee, casting tools, shields, and
  ranged weapons.
- Filter to currently usable, currently owned, or obtainable-before-current-
  progress items.
- Show the delta against the equipped item rather than only a raw total.
- Selecting a row previews it; an explicit action equips it.

### Build guide / community build

- Calculated character summary and loadout.
- Why the pieces work together.
- Strengths, weaknesses, and conditional effects.
- Acquisition order based on the player's stated progression.
- Alternatives ranked by the same calculator.
- Journey evidence and boss-clear history when available.
- One action to copy the build into the Workshop and one to start a Journey.

### Patch changes

- Filter by version and category.
- Added, removed, and changed values shown as before -> after.
- Separate vanilla changes, ERR changes, and vanilla-vs-ERR differences.
- Deep links to affected records and builds using them.
- Warn owners when a saved build depends on a changed item.

## Existing QuestLog data readiness

QuestLog already has enough source material to start without inventing a second
data pipeline:

- Elden Ring 1.17: 480 weapon records, 723 armor records, 153 talismans,
  245 magic records, 12 classes, reinforcement data, AEC rows, and calculated
  curves in the active regulation export.
- ERR 2.3.3.2: 529 weapon records, 723 armor records, 153 talismans,
  210 magic records, 14 classes, reinforcement data, AEC rows, calculated
  curves, binding runes, fortunes, curios, Enkindling, and map entities.
- NRFTW: validated catalog, entities, modifiers, balance, calculations, media,
  world, systems, gathering, quests, equipment, boss, and calculator datasets.
- Mortal Shell II: 4,806 normalized rows across the active retail handoff,
  including weapons, level values, shells, shell abilities, Tarstones, items,
  and explicitly joined boss combat profiles.

The API layer already exposes most ER/ERR builder categories. The first task is
therefore a presentation/read-model project, not a new extraction project.

## Delivery sequence in TEST

### Phase A: shared foundation and ER/ERR weapons

1. Add the shared Game Database shell and consistent game/category navigation.
2. Build the shared table, search, filter, sort, comparison, and provenance
   components.
3. Launch ER and ERR weapon lists and weapon detail pages from their pinned
   regulation exports.
4. Add Current Build ranking and Compare with Equipped to the builder.

### Phase B: full ER/ERR database

1. Armor, talismans, magic, Ashes of War, classes, bosses, and upgrade data.
2. ERR-only fortunes, curios, binding runes, Enkindling, and map acquisition.
3. Vanilla vs ERR and version-to-version patch changes.

### Phase C: unify NRFTW and Mortal Shell II

1. Move existing NRFTW and MS2 lists/details onto the shared page shell.
2. Preserve their game-specific mechanics and existing stable URLs.
3. Add missing comparisons, source badges, collection actions, and builder
   integration.

### Phase D: journey evidence

1. Against My Build boss analysis.
2. Owned, wanted, equipped, and tested states on database records.
3. Proven-in-play community builds and boss-clear evidence.
4. Saved-build alerts when imported regulation changes affect the loadout.

## Acceptance rules

- No category is exposed in primary navigation until it has useful records.
- Unknown values display as Unknown with a reason; they are never guessed or
  silently shown as zero.
- Important combat values stay visible in Simple mode. Full Data adds source
  detail and coefficients rather than revealing basic usefulness.
- All four games use the same control order, typography hierarchy, card/table
  behavior, and action language.
- Calculations call the same functions and data used by the builder and API.
- Existing stable links redirect or remain valid.
- Desktop app data continues to come from the versioned manifest API.

## TEST implementation status  -  September 2, 2026

Phase A is now implemented in TEST as a complete vertical slice:

- `/soulslike/database/` is a server-rendered ER/ERR database home with
  regulation identity, verified category counts, shared navigation, provenance
  explanations, and the QuestLog Find -> Compare -> Build -> Collect -> Prove
  loop.

### Boss combat data boundary

The shared ER/ERR boss page now has a version-pinned combat profile contract
for HP, stance/poise, base defence, damage negation, status thresholds,
immunities, and phases. The API reports profile coverage and the UI explains
how to interpret lower negation and lower status thresholds.

Boss combat values must not be copied from a wiki or borrowed from an older
regulation. The new ER 1.17 and ERR 2.3.3.2 raw archives include `NpcParam`,
`GameAreaParam`, `ClearCountCorrectParam`, `SpEffectParam`, and the other raw
parameter tables. They do not include English FMG/message bundles or matching
new maps/event files. QuestLog therefore publishes exact `NpcParam` base HP,
stance, defenses, damage negation, and status thresholds where the identity
join is unambiguous. Final encounter HP remains explicitly outside the
verified scope because map/event scaling is not present.

The loader rejects a boss combat dataset whose declared regulation version
does not exactly match ER 1.17 or ERR 2.3.3.2. This is a deliberate safeguard
against cross-regulation calculations.
- Searchable list views exist for weapons, armor, talismans, magic, Ashes of
  War, classes, Spirit Ashes, Crystal Tears, and bosses. They share control
  placement, desktop tables, mobile cards, filters, sorting, and Simple / Full
  Data presentation.
- Stable weapon URLs render every affinity, base-to-maximum attack,
  maximum-upgrade scaling grades, requirements, damage split, and deterministic
  AR from the active regulation contract.
- The canonical ER/ERR builder now ranks all weapons at the current effective
  attributes, separates melee/ranged/casting/shield groups, filters by usable
  requirements, compares against a selected equipped slot, links to the weapon
  detail page, and equips the recommended affinity only after an explicit
  action.
- A saved build can be attached to the database. Its permitted API read supplies
  calculator attributes and a current-weapon comparison without weakening the
  existing private-build ownership check.
- An attached, owned build can add a regulation-verified weapon to Items to
  Collect for its active linked Journey. The operation is additive and reports
  clearly when the build has no active Journey.
- Carian Sorcery Sword now calculates from supplied AEC row `20010800`; it is no
  longer excluded from verified vanilla 1.17 comparison.

The following remain intentionally outside Phase A rather than being guessed:

- Weapon status buildup, motion values, attack speed, temporary buffs, and
  conditional effects are not folded into sheet AR. The current compact builder
  contract does not contain enough joined behavior data to rank all of these
  dimensions accurately.
- Regulation exports verify equipment parameters but not every placed pickup.
  Acquisition stays labeled Catalog/Unverified until map and entity extraction
  establishes it.
- Category lists currently use a progressively enhanced client-side table after
  the server-rendered database home. Server-rendered pagination and shared item
  detail pages beyond weapons belong to Phase B.
- Items-to-Collect actions beyond weapons and Mark Collected still require the
  same active-Journey and ownership-safe write contract. They must not be
  implemented as anonymous token-only mutations.

### Boss matchup vertical slice

The first Phase D slice is now implemented in TEST for Elden Ring 1.17 and
Elden Ring Reforged 2.3.3.2:

- Every boss with an unambiguous regulation identity has a dedicated matchup
  page linked from the database boss list.
- The page translates regulation fields into player-facing damage openings,
  resisted damage lanes, physical attack-type modifiers, status thresholds,
  immunities, base HP, and stance.
- A player can enter attributes or attach a permitted saved build. QuestLog
  recalculates every requirement-valid weapon and affinity with the same
  regulation calculator used by the builder, then applies that boss's damage
  negation to each damage channel.
- Equipped weapons are called out separately so the result answers both
  "what is strongest at these attributes?" and "how does my current weapon fit
  this encounter?"
- The JSON endpoint is rate-limited, uses explicit input bounds, preserves the
  existing saved-build authorization boundary, and returns a private cache
  policy.

The matchup score is deliberately named **negation-adjusted maximum-upgrade
sheet AR**. It is not presented as exact hit damage. Flat defence, motion
values, slash/strike/pierce weapon classification, attack speed, status buildup,
temporary effects, and player execution are excluded until those joins are
verified from the supplied game data. Status thresholds are therefore shown as
a separate tactical dimension instead of being mixed into an invented all-in
one score.

The canonical ER/ERR Builder now consumes this same contract directly. Weapon
Finder includes an optional Target Boss control populated only by combat
profiles verified for the active regulation. Selecting a target replaces the
general sheet-AR ordering with boss-adjusted ordering without changing the
existing weapon group, search, usable-requirement, equipped-slot comparison,
weapon detail, or equip actions. Boss pages carry their target into the Builder,
and the Builder links back to the complete boss explanation. The selected boss
is temporary comparison context rather than permanent build equipment.

ER and ERR remain distinct public data identities throughout this flow. Clients
request `game=elden_ring` or `game=err`; only the boss-registry boundary knows
that legacy run storage represents ERR as `game='elden_ring', game_mode='err'`.
The response reports the public product and exact regulation source. A base-game
boss may correctly exist in both products, but its ER and ERR combat profiles
are loaded from their respective 1.17 and 2.3.3.2 exports and are never used as
fallbacks for one another.
