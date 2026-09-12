# Mortal Shell II site integration plan

Status: reference library, manual journeys, and versioned build planner active August 31, 2026
Game key: `mortal_shell_2`
Steam app: `2584270`
Current handoff build: `25005568`

## Authority reviewed

The complete source instructions were reviewed from:

- `/home/fulldata/EldenTracker/README.md`
- `/home/fulldata/EldenTracker/SITE_INTEGRATION.md`
- `/home/fulldata/EldenTracker/SITE_HANDOFF.md`

The normalized handoff was supplied as
`mortal-shell-2-normalized-build-25005568.zip`. QuestLog verified every declared
artifact hash and byte length before activating release
`25005568-91eb60ab95e8`. The active release contains 250 datasets and 4,806
normalized rows, including the purpose-built 16-weapon/336-level weapon
progression feed. The original package remains the authority; QuestLog does not
substitute prose, another game, or guessed values for missing source data.

## First site slice

- Mortal Shell II is registered as its own SoulsLike game identity.
- Steam app ID and both common title spellings resolve to that identity.
- `/soulslike/mortal-shell-2/` is the canonical game home.
- The game home starts a real Mortal Shell II journey without routing through an
  Elden Ring builder.
- Manual sessions, pause/resume, deaths, survival time, session comparison, and
  journey comparison use the shared QuestLog tracker and Intelligence engine.
- Mortal Shell II uses `game=mortal_shell_2` and `game_mode=retail` throughout
  run creation, history, personal run cards, and Intelligence filters.
- Named boss interfaces use Mortal Shell II canonical IDs; the tracker never
  falls back to Elden Ring records.
- The player pages lead with decisions and comparisons; raw handoff status is
  kept out of the normal navigation.
- The build planner exposes source-backed weapon progression and compatibility.
  It does not claim unvalidated damage, DPS, status, or defense totals.
- Mortal Shell II inherits the canonical `soulslike_builder.html` page shell.
  The title, game selector, action bar, build-name field, mobile tabs, responsive
  three-column grid, and shared visual system remain owned by that one template.
  Game adapters may replace only the mechanic-specific builder panel and
  calculations; they must not introduce another standalone builder page or
  redesign the shared builder chrome.
- No cooked media is served.
- Runtime activation requires exact Steam/internal build identity and a verified
  manifest marker.

## Import boundary

Runtime data belongs below `app/runtime_data/mortal_shell_2/`, which is ignored
by Git. An importer must:

1. verify the package root and all release-manifest hashes;
2. reject the wrong Steam or internal build identity;
3. reject `blocked_raw_export` inventory entries while treating documented empty
   shipped tables and `not_datatable_export` records as informational;
4. retain source table/package, stable source row/object ID, schema version, raw
   values, and build identity;
5. store localization separately and join it by namespace/key;
6. stage the release before atomically changing `active.json`;
7. preserve previous releases instead of overwriting them.

`import_mortal_shell_2_release` now enforces this boundary. It validates the
build identities, every manifest artifact hash and byte length, normalized
dataset envelopes, blocked inventory status, path safety, file size, and total
release size. It then stages an immutable release and optionally switches the
active pointer atomically:

```bash
python manage.py import_mortal_shell_2_release \
  /path/to/build_25005568/normalized_tables --activate
```

Activation records the package as `staged`; it does not mark reference pages,
formula calculations, or media as ready. Those gates change only after their
own implementation and validation passes.

The player-readable status is available at
`/soulslike/mortal-shell-2/data/`.

## Product delivery order

### Phase A  -  reference foundation

- release provenance/data-status page; **implemented**
- manifest-bound searchable dataset index; **implemented**
- verified `DT_WeaponProgression` 16-weapon roster browser; **implemented**
- exact per-weapon level 0–20 progression pages; **implemented**
- weapon-specific upgrade-pool joins to named Tarstones; **implemented for 15
  weapons with unambiguous source pools; Simple Lute remains explicitly empty**
- 8-shell roster with canonical memory coverage; **implemented**
- all 77 melee, sidearm, and support Tarstones; **implemented**
- shell abilities, upgrade pools, seals, and compatibility browsers;
- boss/miniboss, quest, achievement, shop, item, and lore reference pages;
- keyed locale selection with English fallback only for empty values.

### Phase B  -  QuestLog journey adapter

- Mortal Shell II journey identity and manual ruleset; **implemented**
- play sessions, pause/resume, manual death evidence, and survival time;
  **implemented**
- session comparison and journey comparison; **implemented**
- canonical tracker identities for 12 bosses and 40 minibosses; **implemented**
- boss/miniboss location joins; pending world-reference validation
- focused attempt and clear evidence using those canonical IDs; tracker-ready
- exact shell, weapon-level, and compatible-Tarstone loadout snapshots;
  **implemented with immutable revisions**
- boss walls and revision evidence;
- visible source coverage and confidence.

Run history remains QuestLog-owned user data linked to extracted reference IDs.
It must never be presented as something recovered from the cooked game package.

### Phase C  -  validated builder

- canonical ER/ERR/NRFTW builder shell with a Mortal Shell II mechanic panel;
  **implemented**
- weapon/shell planner using exact source joins; **implemented**
- raw progression curves used for level previews and revision summaries;
  **implemented**
- owned build library, public share page, Current/Old viewer history, and full
  owner history; **implemented**
- calculated damage, DPS, status buildup, and defense only after multiple retail
  observations validate the runtime formulas;
- every derived value carries validation status.

#### Shell progression contract

The builder keeps the two extracted progression systems separate:

- `MaxBondingPoints=27` and `TierThresholds=[1,5,15,27]` are permanent
  Glimpse investment for Bond Tiers I–IV. Glimpses unlock three ability paths
  per tier and cannot be refunded or transferred.
- `StartingMaxShellPoints` is the refundable ability capacity. It is
  shell-specific: Tiel/Thorn/Gragu 40; Eredrim/Necrophage/Smert 42; and
  Genessa/KnightLady 44.
- each saved loadout records Bond Tier/Glimpses separately from assigned Shell
  Point ranks. Ability selection must respect both its required Bond Tier and
  the selected Shell's point capacity.
- the first Glimpse awakens Bond Tier I and unlocks the first three ability
  paths. Glimpses never award Shell Points; leveling with Gloom awards the
  separately refundable Shell Points used on those unlocked paths.

The roughly 90-Glimpse playthrough supply is player-facing planning guidance,
not an extracted hard cap and therefore is never used as a validator.

#### Tarstone calculation contract

- every equipped Tarstone keeps its selected source level and exact decoded
  effect values in the build snapshot;
- values are grouped into player-facing Damage, Critical, Break, Stagger,
  Resolve, Defense, Resistance, Health/Sustain, Infusion, Economy, or Utility
  impacts;
- scoped effects are calculated and displayed on their real trigger. A
  finisher, on-kill effect, low-health bonus, or special move must never be
  added to the loadout as an unconditional global stat;
- source ratios are made player-readable where their meaning is proven (for
  example `0.3` Gloom bonus is shown as `30%` and `0.7` damage reduction as
  `70%`). Effects without a decoded numeric value remain visible but are not
  invented or folded into a total.

### Phase D  -  approved media

- generate PNG/WebP derivatives only for referenced UI media;
- retain dimensions, crop/alpha handling, source hash, and derivative hash;
- publish only after the media readiness gate changes to ready.

## Shared Intelligence requirements

Mortal Shell II should consume the same deterministic QuestLog contracts used
by ER/ERR and NRFTW. Its adapter must provide:

- canonical boss/encounter identities;
- session start/end and tracking-health evidence;
- death and clear counters or explicit manual confirmation;
- shell, weapon, sidearm, seal, tarstone, and build-revision snapshots;
- game build, difficulty/mode, and party-size dimensions where available.

The analytics engine should remain shared. Mortal Shell II language and game
mechanics must not be translated into Elden Ring or NRFTW fields.
