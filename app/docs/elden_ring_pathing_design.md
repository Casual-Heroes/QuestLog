# Get Stronger: ER and ERR build-aware pathing

Status: design decision; route recommendations remain disabled until the route
catalog is populated and verified.

## Product placement

The primary workspace is **SoulsLike > Get Stronger**, with game-pinned routes:

- `/soulslike/pathing/elden-ring/`
- `/soulslike/pathing/elden-ring-reforged/`

The same workspace opens with context from three entry points:

- **Build Planner > Get Stronger** carries the selected saved build.
- **Boss Matchup > Come Back Stronger** carries the build and target boss.
- **Database item > Plan a Route** carries the build and desired item.

An approved result can be copied into the selected Journey as checklist steps.
Opening the planner or calculating a route never changes the build or Journey.

## Player workflow

1. Choose a saved build. The game is locked from that build and cannot be
   switched silently.
2. Confirm the current checkpoint: active Journey progress when available, or
   a manually selected Site of Grace/region.
3. Choose the problem: dying too quickly, low damage, need levels, need upgrade
   materials, need a build item, or prepare for a selected boss.
4. Choose guidance style: minimal spoilers, named stops, or full directions.
5. Choose route preference: balanced growth, fastest power gain, lowest risk,
   exploration without farming, or repeatable rune farming.
6. Review the diagnosis and ordered route. Each step shows why it helps this
   build, prerequisites, expected gain, risk, and evidence status.
7. Optionally approve **Add these steps to my Journey**.

This workflow is intentionally more specific than "leave and come back
stronger." It must identify what is currently weak, define what "stronger"
means for this build, and provide a return-ready checkpoint.

## Outcome

QuestLog will recommend the next useful route for a saved build, not a generic
walkthrough. A request such as "help this build get stronger before Fire Giant"
must combine the character's current progression, attributes, equipped loadout,
missing build items, upgrade state, and target encounter.

Elden Ring (`elden_ring`) and Elden Ring Reforged (`err`) are separate data
products. A route request is pinned to exactly one game and one data release.
Nodes, edges, items, requirements, calculations, and evidence from the other
game are rejected rather than used as fallbacks.

## Route products

The first release should support four explicit goals:

1. Get one or more build items.
2. Reach a target boss or region.
3. Gain levels or upgrade materials before a target.
4. Strengthen the active build by resolving its largest verified weakness.

The diagnosis is ordered before route generation:

1. unmet weapon requirements or overloaded equipment;
2. weapon upgrade and affinity opportunity;
3. survivability attributes and defensive loadout;
4. flask capacity/potency and supported permanent upgrades;
5. missing core build items;
6. target-specific damage, status, and defense matchup;
7. level or rune needs after higher-impact upgrades are considered.

The result is a short ordered checklist with prerequisites, expected rewards,
optional detours, irreversible-choice warnings, and the reason each step helps
the selected build. "Fastest" is never presented without its optimization
target: estimated time, fewest required encounters, lowest risk, or most build
power gained.

## Version-pinned data contract

Every route record requires:

- `game`: `elden_ring` or `err`;
- `release`: the exact regulation or mod release supported by the record;
- stable node and edge IDs namespaced by game and release;
- region, landmark, checkpoint, and destination labels;
- traversal prerequisites and state changes;
- item, rune, upgrade-material, boss, or unlock rewards;
- estimated time and risk bands, stored as estimates rather than facts;
- missable, quest-impacting, multiplayer, DLC, and New Game Plus flags;
- source provenance, verification state, reviewer, and verification time.

The current combat datasets remain authoritative for calculations. Route data
may refer to their stable regulation IDs, but it must not duplicate or silently
override weapon math.

## Planner inputs

The planner receives an immutable snapshot containing:

- authenticated user and isolated saved-build ID;
- game and release pin;
- allocated and deterministic effective attributes;
- all six equipped weapon slots, affinity, upgrade, Ash of War, and ERR
  Enkindling state;
- armor, talismans, spells, Fortunes, Binding Runes, and selected temporary
  effects with the same boundaries as the combat calculator;
- owned and missing build items;
- discovered checkpoints, defeated bosses, current region, and Journey state;
- requested goal and optimization preference.

It returns a proposal only. It cannot edit the build, Journey, inventory, or
progress state without the user's explicit approval.

## Planning rules

1. Resolve the build snapshot and game lane before reading route data.
2. Reject mixed-game IDs and release mismatches.
3. Determine the minimum prerequisite graph for the requested goal.
4. Score valid paths using the user's selected optimization target.
5. Use the version-pinned weapon and boss calculators to score build impact.
6. Explain assumptions and surface missing progression data.
7. Offer alternatives when route estimates are close or a route changes a
   quest state.
8. Never invent coordinates, drop locations, unlock conditions, or travel
   times. Unverified edges are labeled and excluded from default "fastest"
   results.

## First implementation slices

1. Add the isolated route schema and import validator.
2. Populate verified checkpoints, region transitions, major boss gates, and
   upgrade-material access for one game release at a time.
3. Connect saved-build collection items to route rewards.
4. Ship a deterministic route preview with no AI or automatic writes.
5. Add natural-language intent parsing only after deterministic results and
   cross-game isolation tests pass.

## Acceptance gates

- An ER request cannot read any ERR route or regulation row, and vice versa.
- Replaying a request against the same snapshot and release is deterministic.
- Every displayed acquisition step has provenance and a verification state.
- Build-aware strength recommendations show the exact calculator inputs and
  the measured improvement over the equipped baseline.
- Missing or stale route data produces a clear boundary, not a guessed answer.
- No route result mutates user data before a separately authenticated approval.
