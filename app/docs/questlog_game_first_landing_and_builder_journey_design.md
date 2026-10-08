# QuestLog game-first landing and builder/Journey design

Status: approved design direction; first landing implementation complete
locally, pending browser review and deployment verification.

Parent control:
`app/docs/questlog_redesign_audit_and_change_control.md`.

This document defines two connected changes:

1. a public landing page that exposes supported games as honest, direct Game
   Hub destinations; and
2. one reusable contract connecting every eligible builder to Journeys,
   objectives, and future game integrations.

It does not authorize deletion, deployment, repository cleanup, commit, push,
or migration of existing tracker/build records.

## 1. Product decision

QuestLog is game-first at entry and player-context-first after selection.

The visitor should be able to answer these questions without registering:

- Is my game supported?
- What can QuestLog do for it today?
- Which page should I open?
- Why is QuestLog useful beyond a database or builder?

The durable product loop is:

`Game Hub -> Journey <-> Build -> Objective -> Find a Group / Community`

Game Hubs describe capabilities. Journeys preserve the player's context.
Builders support the Journey without becoming Journey editors. Play Together
uses the existing game/objective context instead of asking the player to start
again from an empty form.

## 2. Current-system audit

### Existing landing registry

`app/questlog_web/landing_context.py` already contains a server-owned mapping
for eight promoted games and their landing actions. This must be adapted rather
than replaced. It currently mixes several concerns:

- public marketing copy;
- search aliases;
- capability actions;
- broad destination categories;
- Journey demonstration examples.

It is landing-specific and is not yet authoritative for hub cards, builders,
My QuestLog, navigation, or future-game lifecycle decisions.

### Existing live hub destinations

| Game | Current canonical destination | Current audited position |
| --- | --- | --- |
| Elden Ring | `/soulslike/elden-ring/` | live hub, shared builder, Journeys, tracker data |
| Elden Ring Reforged | `/soulslike/err/` | live hub, shared builder, Journeys, tracker data |
| Mortal Shell II | `/soulslike/mortal-shell-2/` | live hub, build/reference/Journey mechanics |
| Remnant II | `/soulslike/r2/` | live dedicated hub and builder; Journey writes use a separate gated model |
| No Rest for the Wicked | `/soulslike/nrftw/` | live hub and builder; shared Journey source support exists |
| Crimson Desert | `/soulslike/crimson-desert/` | live preview hub, database, builder, and manual Journey creation |
| Final Fantasy XIV | `/ffxiv/tools/` | live utility suite; not full Journey parity |
| Enshrouded | `/survival/` | live server/community lane; not full Journey parity |
| Soulframe | none yet | planned supported game |

Remnant II's current landing build action must be re-audited during
implementation. The dedicated R2 builder is not assumed to be equivalent to
the shared `/soulslike/builder/?game=remnant_2` action merely because that
action exists in the landing mapping.

### Existing builder/Journey behavior

- Elden Ring and Reforged share a mature builder and Start Run flow.
- Crimson Desert already saves builds and starts a manual Journey.
- Mortal Shell II can start a Journey from build detail, but the builder entry
  and return flow are inconsistent.
- NRFTW has a dedicated builder and compatible Journey records but no coherent
  builder-to-Journey handoff.
- Remnant II has a dedicated builder and separate run storage/release gates; it
  requires an adapter instead of pretending to be a shared Soulslike record.
- ESO build files and routes remain present, but the product is sunset and is
  outside the new contract.

## 3. Canonical supported-game registry

Create one server-owned registry module; do not create separate hard-coded
lists for landing, My QuestLog, builders, or navigation.

Each entry requires:

```text
key
name
aliases
lifecycle: live | growing | planned | labs | sunset
publicly_listed
hub_route_name
hub_path_fallback
artwork_key
artwork_provenance
accent
capabilities[]
journey_support: full | manual | planned | none
journey_source_adapter
builder_support: full | planned | none
builder_route_name
play_together_support
community_support
landing_summary
primary_action_label
sort_order
```

The registry stores claims and route identifiers, not rendered HTML. Routes
must resolve server-side during automated tests. A registry entry cannot claim
a capability simply because a template or unfinished API exists.

### Lifecycle behavior

- **Live**: may appear in the primary supported-game grid.
- **Growing**: may appear in the primary grid with explicit limited-capability
  language.
- **Planned**: appears in a separate Coming Next area only when the owner wants
  roadmap visibility; it cannot use live CTAs.
- **Labs**: appears only to eligible testers inside Labs.
- **Sunset**: excluded from promotional discovery and new integrations.

### Approved lifecycle decisions

- Live/growing public set: Elden Ring, Elden Ring Reforged, Mortal Shell II,
  Remnant II, No Rest for the Wicked, Crimson Desert, FFXIV, and Enshrouded.
- Planned supported game: Soulframe.
- Controlled sunset: Palworld and ESO product/build surfaces.
- Soulframe is not deleted from My QuestLog planning or documentation while its
  hub is being designed.

## 4. Public landing information architecture

The page order is:

1. concise product hero with one authentic Journey proof;
2. supported-game cover grid with direct Hub and capability links;
3. connected Journey / Build / Find a Group explanation;
4. privacy and account action.

This order is deliberate: first show the core product working, then let the
visitor choose a supported game, then explain the wider connected system. The
Journey proof is not a game picker and the grid is not buried below generic
feature marketing.

The grid replaces the current chip-led picker as the primary game handoff.
Search remains available below the visible cards for keyboard access and
unlisted catalogue discovery.

### Hero

The hero answers what and why in one headline and one supporting paragraph.
It does not enumerate every capability and does not repeat another explanatory
paragraph below it.

Proposed message structure:

- eyebrow: `Your games. Your builds. Your next objective.`
- headline: `Keep every playthrough moving.`
- explanation: QuestLog connects what the player is doing, the build being
  used, and the people needed for the next objective.
- primary action: `Choose your game`, scrolling to the grid;
- secondary action: `Sign in`.

Final copy remains subject to the five-second comprehension test and must not
be changed casually during implementation.

### Supported-game grid

Heading: `Choose your game.`

Supporting sentence: `Open a Game Hub to see exactly what QuestLog supports
today.`

Every live/growing card contains:

- game artwork and accessible game name;
- lifecycle/capability badge;
- a one-sentence player outcome;
- no more than four verified capability labels;
- one primary CTA: `Open <Game> Hub`;
- an entire-card link only when nested actions are absent;
- server-rendered route and text.

Cards do not open an intermediate marketing drawer and do not replace the
Journey proof in JavaScript. The first click goes to the actual hub.

Proposed honest capability labels:

| Game | Badge | Labels |
| --- | --- | --- |
| Elden Ring | Live Tracking | Journeys, Builds, Live Tracking, Bosses |
| Elden Ring Reforged | Live Tracking | Journeys, Reforged Builds, Live Tracking, Overlays |
| Mortal Shell II | Journey + Build | Journeys, Builds, Bosses, Reference |
| Remnant II | Journey + Build | Builds, Archetypes, Equipment, Shared Journeys |
| No Rest for the Wicked | Journey + Build | Journeys, Builds, Items, World Reference |
| Crimson Desert | Preview | Builds, Database, Manual Journeys, Objectives |
| Final Fantasy XIV | Utility Suite | Character Tools, Planning, Collections, Free Company |
| Enshrouded | Community / Server | Servers, Groups, Players, Communities |

The retired `Full Journey` label confused Journey availability with tracker
automation. Every listed Soulslike/RPG game supports Journeys and builds. ER
and ERR use `Live Tracking` because their tracker can update Journey evidence.
Released supported games use `Journey + Build` for manual progress plus their
game-specific builders. Crimson Desert uses `Preview` to communicate its
pre-release state while retaining explicit Journey and build capability chips.
FFXIV remains a structurally different utility suite. Enshrouded remains
community/server support until its Journey and build experience is released.

### Planned lane

Soulframe appears below the supported grid in a visually quieter `Coming Next`
area. Its card states `Planned` and may describe the intended direction only as
planning, not as an available feature. Until a real hub exists, its action is
`Follow development` or no action—not a link to unrelated players or LFG.

### Authentic proof

The real Journey proof remains one example of connected value, not the game
selector. It should demonstrate:

- current objective;
- Up Next;
- build;
- selected game-specific progress evidence;
- an authentic public Journey link.

When genuine shared objective fields are absent, they stay absent. Marketing
copy or mock objectives are never inserted into a card labeled real.

### Guest and member behavior

- Guests see the product landing page.
- `Start a Journey` opens a private device-local Journey workspace for a
  Journey-capable game; it does not force registration. Device-local drafts do
  not imply publishing or account synchronization.
- `Plan a Build` continues to open the public builder and use its established
  private-device storage contract.
- A signed-in member who authenticates from the landing page returns to My
  QuestLog.
- Signed-in requests to the product root continue to redirect to My QuestLog.
- Game cards remain publicly accessible and do not require registration merely
  to understand the product.

The detailed guest Journey storage, access, and rollback contract is defined
in `app/docs/anonymous_device_journeys.md`.

## 5. Standard Game Hub contract

Every promoted card must land on a page that answers:

- What can I do for this game?
- What should I open first?
- What is available today?
- What requires an account?
- What is still planned?

Hub section order:

1. game identity and honest status;
2. Continue/Start Journey when supported;
3. Build tools when supported;
4. game-specific databases, trackers, maps, utilities, or references;
5. Play Together and players when supported;
6. community resources;
7. clearly separated planned capabilities.

Empty or unreleased sections are suppressed. A standardized hub contract does
not force every game to have identical tools.

## 6. Builder/Journey connection contract

Builders stay focused on building. They expose compact Journey actions but do
not embed the full Journey Planner.

### No Journey connected

Account builders show:

- `Start a Journey with this build`
- `Attach to an existing Journey`

Starting asks only for:

- Journey name;
- optional first objective;
- objective type: Session Quest, Long-term Goal, or Challenge;
- Journey public/private choice.

The existing explicit `Save privately` and `Save & Publish` build controls
remain separate. Publishing a build never publishes a Journey or objective.

### Journey connected

The compact connection component shows:

- Journey name;
- Current Objective when present;
- Up Next when present;
- `Open Journey`;
- `Manage plan`;
- `Add an objective`.

`Add an objective` opens a small focused action or the dedicated Planner; it
does not reveal the whole queue and notes inside the builder.

### Journey-first flow

The reverse relationship remains valid:

- create a build for this Journey;
- attach an owned build;
- replace the connected build with explicit confirmation;
- continue without a build.

Build-first and Journey-first flows must produce the same server-authoritative
relationship.

### Reusable component contract

The shared component receives server-generated data only:

```text
game_key
owned_build_id/token
connected_journey_token
connected_journey_name
current_objective
next_objective
allowed_actions[]
return_path
```

The browser cannot supply owner ID, table name, adapter name, or arbitrary
redirect destination.

## 7. Journey source adapters

Objective services must stop assuming every future Journey resides in
`sl_collection_sessions`, while existing records remain authoritative.

Required adapter interface:

```text
get_owned_source(user_id, token, for_update=False)
get_public_source(token)
canonical_source_id(source)
game_key(source)
linked_build(source)
supports_objectives(source)
```

Initial adapters:

- shared Soulslike source: Elden Ring, Reforged, NRFTW, Mortal Shell II, and
  Crimson Desert records already using `sl_collection_sessions`;
- Remnant II source: its separate run model after the release gate is audited;
- future manual/generic source: separate design phase, not silently created in
  this implementation.

Adapters are allowlisted server-side. Client-supplied source/table identifiers
are rejected.

## 8. Per-builder rollout

### Reference: Elden Ring and Reforged

- adapt the existing Start Run modal;
- add optional first-objective seed;
- show connected Journey state after creation/load;
- preserve tracker, build revision, matchup, and overlay contracts.

### Crimson Desert

- preserve the working manual Start Journey flow;
- add the same optional objective seed and connected component;
- do not claim automatic game-state tracking;
- preserve build privacy as a separate choice.

### NRFTW

- add the missing builder-to-Journey handoff using the shared source adapter;
- preserve its versioned builder JavaScript and current save API;
- do not rebuild the builder.

### Mortal Shell II

- make builder and build-detail entry points consistent;
- preserve the existing shared Journey creation path;
- do not duplicate objective logic in its form view.

### Remnant II

- correct the canonical builder route first;
- audit its disabled write routes and separate run storage;
- implement the adapter only after its release gate is understood;
- until then, offer no misleading Start Journey action from the builder.

### Future games, including Soulframe

A future builder cannot become publicly Journey-capable until it provides:

- a live Game Hub;
- a registry entry with audited claims;
- an allowlisted source adapter;
- owner-scoped build persistence;
- explicit build and Journey privacy;
- Start and Attach behaviors;
- negative authorization and route tests;
- a rollback path.

## 9. ESO and Palworld sunset boundaries

- Remove them from promotional registries and game-first discovery.
- Do not add the builder/Journey connection component.
- Do not delete routes, code, records, guild workflows, media, or data in this
  phase.
- Inventory inbound links, active users, records, admin dependencies, bots,
  jobs, and redirects in a separate sunset audit.
- Existing community history must not be destroyed merely because the public
  product surface is sunset.

## 10. Security and privacy requirements

- Login, verified-account, CSRF, ownership, rate-limit, and input-bound checks
  remain server-authoritative.
- Attach actions verify ownership of both Journey and build in one transaction.
- Cross-game attachment is rejected unless a future audited mapping explicitly
  allows it.
- Public build, public Journey, and public objective are independent choices.
- Return paths are same-origin allowlisted server paths.
- Objective seed text is normalized plain text and uses existing bounds/types.
- Adapter/source names are never trusted from the browser.
- Public registries contain no owner identifiers, private counts, draft routes,
  or unpublished data.
- Game artwork requires documented provenance and redistribution permission;
  unknown provenance blocks commit/push under the repository reconciliation
  policy.
- No third-party copy, layout implementation, code, database, or assets are
  imported while adopting a game-first information architecture.

## 11. Accessibility, responsive behavior, and SEO

- Game cards are keyboard reachable with visible focus states.
- Artwork has meaningful or deliberately empty alternative text without
  duplicating the linked game name.
- Badge meaning is present in text, not color alone.
- Capability labels wrap without horizontal scrolling.
- The supported-game directory uses two compact columns on mobile, three at
  small widths, four at large widths, and six on wide desktop screens. Card
  copy and secondary links stay readable without horizontal scrolling.
- Reduced-motion preferences disable nonessential card motion.
- Server-render game names, summaries, hub links, and lifecycle labels.
- The landing title/description name the supported-game value rather than only
  the abstract QuestLog brand.
- Each Game Hub owns canonical metadata for its game/capabilities.

## 12. Measurement contract

Track bounded first-party events without private objective/build contents:

- supported game card viewed;
- game hub opened from landing;
- builder opened from hub;
- Journey started from builder;
- existing Journey attached to build;
- first objective created;
- objective completed;
- Journey revisited within seven days;
- Find a Group opened from an objective;
- unavailable/planned card selected.

Event payloads use allowlisted game key, action, lifecycle, surface, and coarse
result only. They exclude objective text, notes, build contents, usernames,
tokens, and URLs.

## 13. Implementation order and gates

1. Add and test the canonical registry without changing rendered behavior.
2. Audit every registered hub route and capability claim.
3. Render the new landing grid from the registry.
4. Validate every guest card destination before removing the old picker flow.
5. Standardize hub capability presentation incrementally.
6. Extract the shared Journey source interface around existing behavior.
7. Build the reusable builder/Journey component.
8. Integrate ER/ERR as the reference.
9. Integrate Crimson Desert.
10. Integrate NRFTW.
11. Integrate Mortal Shell II.
12. Audit and adapt Remnant II.
13. Apply the contract to future builders, including Soulframe when live.
14. Perform public/member desktop, mobile, keyboard, privacy, negative-auth,
    route, deployment, and five-second comprehension validation.
15. Reconcile the repository and copyright-sensitive game data before any
    commit or push.

No old picker, registry, or builder path is removed until the replacement has
passed its route, rendering, authorization, and rollback gates.

## 14. Acceptance criteria

- A guest can identify every currently supported game without typing.
- Every live card opens the correct canonical Game Hub.
- Every card accurately distinguishes full Journey support from utilities,
  community/server support, growing support, and planned support.
- Soulframe remains documented and visibly planned without false live claims.
- ESO and Palworld are absent from promoted discovery without data deletion.
- Builders use one connection contract rather than per-game objective systems.
- The complete Planner never appears inside a builder.
- A build can start or attach to a Journey only after server-side ownership and
  same-game validation.
- Existing builders, builds, Journeys, trackers, overlays, revisions, and
  privacy choices continue to work.
- Automated and manual validation evidence is recorded before release.

## 15. Rollback

Landing rollback restores the previous server-owned game picker while keeping
the new registry dormant. Builder rollback removes the shared connection UI and
new create/attach calls without deleting any build, Journey, objective, or
adapter-bound state. Additive registry/adapter code may remain inactive.

Dropping data, deleting sunset code, or rewriting Journey/build relationships
is never part of automatic rollback.
