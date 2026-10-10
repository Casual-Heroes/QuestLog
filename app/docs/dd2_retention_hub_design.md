# Dragon's Dogma 2 connected hub and retention design

Status: implementation contract

## Product loop

Every supported record follows one continuation loop:

`find -> understand -> save with purpose -> act in a Journey or build -> mark progress -> receive the next action -> resume later`

The public wiki earns discovery. Owned Journey state, builds, notes, progress
and community connections retain useful player context. Engagement is a result
of saved value, not an independent goal.

## Information architecture

```text
Dragon's Dogma 2 Hub
|- Resume Journey
|  |- Current Objective
|  |- Up Next
|  |- Connected Arisen, Main Pawn or party build
|  |- Saved and recently viewed records
|- Search and discovery
|  |- All records
|  |- Category filter
|  |- Recent searches
|  `- Spoiler-safe typo suggestions
|- Knowledge system
|  |- Vocations, skills and augments
|  |- Weapons, armor, rings and enhancements
|  |- Items, materials and acquisition sources
|  |- Enemies, bosses and matchups
|  `- Areas, locations, placements and map markers
|- Planning
|  |- Journey
|  |- Arisen build
|  |- Main Pawn build
|  `- Party plan
`- Community continuation
   |- Find help or players
   |- Share an existing build
   `- Existing community and LFG governance
```

Quest, NPC, affinity, Pawn-badge, merchant schedule and decision capabilities
are modeled as registrable record/capability types, but they must not appear as
player-facing DD2 categories until a build-pinned authority supplies those
records and relationships. The site must never fabricate them or explain that
internal data gap to players.

## Core player flows

### Discover and continue

1. Search across the active DD2 release.
2. Read type, summary and why the result is useful.
3. Open the record and inspect contextual stable-ID relationships.
4. Save it with a purpose and optional private note.
5. Select an owned Journey and choose Current Objective, Up Next or checklist.
6. Optionally connect an owned build.
7. Return to the hub and resume the same Journey, record or build.

### Acquire for a build

1. Open a vocation, skill, augment or equipment record.
2. Open the canonical builder as Arisen, Main Pawn or party planning.
3. Follow acquisition, vendor, location, material and enhancement relations.
4. Add the missing record to the Journey or Up Next.
5. Mark it collected or complete when acquired.

### Prepare for an encounter

1. Open an enemy or boss record.
2. Review verified defenses, status interactions, drops and locations.
3. Open Manual or Saved Build matchup mode.
4. Make preparation the Current Objective or add it to the checklist.
5. Use the existing LFG flow when another player is useful.

### New Game Plus

An NG+ playthrough is a new Journey. Existing builds may be duplicated, but a
single saved build is not silently rebound across two Journeys. Personal wiki
record state is scoped by Journey token so a new cycle starts with an explicit
plan rather than overwriting the previous playthrough.

## Cross-game capability model

Each registered game provides metadata and capabilities, not copied pages.

| Shared contract | Required adapter behavior |
| --- | --- |
| Record registry | Record types, labels, route slug and presenter |
| Relationships | Stable source ID, semantic relation, stable target ID, context payload |
| Player action | Allowed progress states and Journey/build applicability |
| Build role | Game-defined labels such as character, Pawn, companion or party |
| Spoilers | Server projection and reveal policy |
| Search | Safe label, aliases, type, attribution and canonical opaque route |
| Community | Existing post, community-post and LFG destinations only |
| Continuation | Current Objective, Up Next, checklist, completion and resume URL |

DD2 enables vocations, Arisen, Main Pawn, party planning, equipment,
enhancements, enemies, bosses, status and locations. Future DD2 authorities
may enable quests, NPCs, affinity, Pawn specializations and choice outcomes
without replacing shared Journey or record-action storage.

## Shared and DD2-specific data

Shared tables:

- `sl_wiki_releases`: immutable build-pinned publication state.
- `sl_wiki_entities`: compact record projection and spoiler boundary.
- `sl_wiki_relations`: semantic stable-ID graph.
- `sl_wiki_assets`: hash-verified local media.
- `sl_wiki_builds` and versions: owned/shareable build lifecycle.
- `sl_wiki_player_records`: owned record state scoped to an optional Journey.
- `web_journey_states`: Current Objective, Up Next, queue, completions and notes.

`sl_wiki_player_records` stores purpose, note, state, Current Objective and Up
Next flags, checklist membership and an optional owned build connection. It is
not a second bookmark or account system. Journey and build ownership remain in
their existing tables and are checked on every mutation.

DD2-specific adapters validate vocation masks, equipment slots, skill
compatibility, atomic enhancement ranks, planner role and verified calculation
scope. They do not redefine shared auth, search, Journey or community models.

## Page wireframes

### Returning hub

```text
[Breadcrumb]
[Resume Journey: name]
[Current Objective] [Up Next]             [Resume] [Open Build]
[Search all DD2 records] [Category] [Search]
[Saved objective] [Recent build] [Recently viewed]
[Compare] [Acquisition] [Locations] [Build]
[Knowledge categories]
```

### New or signed-out hub

```text
[Breadcrumb]
[Find the next useful step]               [Start Journey] [Plan Build]
[Search all DD2 records] [Category] [Search]
[Compare] [Acquisition] [Locations] [Build]
[Knowledge categories]
```

### Record detail

```text
[Breadcrumb and spoiler-safe title]
[Type, concise summary, applicable structured fields]
[Use this in your Journey]
  [Journey] [Build] [Why this matters] [Private note]
  [Save] [Current Objective] [Up Next] [Checklist] [Complete/Collected]
[Saved context and Open Journey]
[Plan with this] [Find help] [Open Journeys]
[Contextual relationship groups with named relation]
[Next useful related records]
```

### Search

```text
[Query] [Category] [Search]
[Recent searches]
[Type + label + summary + relevance/action]
```

## Component and rendering contracts

- `RecordCard` receives the same label, type, icon, content scope, route and
  spoiler projection in hub, search, indexes and relationships.
- `PlayerRecordAction` accepts only a revealed active-release record, owned
  Journey, owned build, allowlisted action and bounded plain text.
- `ResumeJourney` renders an owned active Journey and its private continuation
  state. It does not expose private state on public pages.
- `BuildLink` opens the canonical game-scoped builder. Build role lives in
  normalized build state as `arisen`, `main_pawn` or `party`.
- `CommunityAction` links to established LFG/community surfaces and never
  creates duplicate feed records.
- Empty components disappear rather than displaying internal availability or
  validation commentary.

## Search and relationship behavior

- Search covers all public registered DD2 entity types.
- Default lookup uses bounded parameterized matching. A no-result query may
  run one bounded similarity pass over safe labels for typo tolerance.
- Category filters are allowlisted by the adapter.
- Recent searches are session-local and bounded to eight.
- Concealed records use only supplied safe labels and never expose their route,
  icon, canonical label, description or relationship metadata.
- Relationship groups use semantic relation names. Reciprocal relationships
  are imported by stable ID; no display-name joins are allowed.
- Direct Journey actions occur on the complete record so a player sees enough
  context before saving a goal.

## Journey, build, Pawn and community integration

- A record can be saved without a Journey, but objective, Up Next and
  checklist actions require an active owned Journey.
- Current Objective and Up Next synchronize with existing Journey state.
- Completing the active record advances the existing Journey plan when the
  labels match and preserves completion history.
- The same record may have distinct state in separate playthroughs.
- Owned builds may be attached as context. DD2 build state explicitly records
  Arisen, Main Pawn or party planning.
- Equipment and vocation records lead to the canonical builder; encounter
  records lead to matchup preparation.
- Help actions use existing LFG creation. Build sharing uses existing build
  visibility and tokens. No hub-only posting system exists.

## Performance and caching

- Hub continuation uses one bounded Journey query, one bounded private-record
  query and one bounded build query after the primary page data.
- Recently viewed records and searches are bounded session lists.
- Entity lists use keyset pagination; search and similarity results are capped.
- Assets remain immutable, local, manifest-backed and ETagged.
- Private continuation responses are not shared-cacheable. Public entity data
  is projected before response caching.
- No normal request calls a third-party game-data service.

## Implementation sequence

1. Add generic owned player-record storage and authorization.
2. Connect record actions to existing Journey Current Objective and Up Next.
3. Add resume-first hub context, saved/recent records and builds.
4. Add DD2 Arisen, Main Pawn and party build roles.
5. Add category search, recent search and safe typo tolerance.
6. Add record-level build and existing LFG continuation actions.
7. Add authority-backed quest, NPC, Pawn and merchant adapters only when those
   datasets have build-pinned contracts.
8. Validate the end-to-end return loop on staging and measure successful
   continuation rather than page views.

## Page audit

| Page | Immediate accomplishment | Saved state | Next useful action | Return reason |
| --- | --- | --- | --- | --- |
| Hub | Resume or find a goal | Recent searches/views, Journey/build state | Resume Journey or open record | Continue objective, build or saved record |
| Search | Find a relevant record | Recent query | Open complete record | Reuse discovery trail |
| Record | Understand and plan | Purpose, note, state, Journey/build link | Current Objective, Up Next, build or help | Mark progress or continue plan |
| Builder | Improve Arisen, Pawn or party | Versioned build and Journey link | Acquire missing pieces | Refine or resume saved build |
| Matchup | Prepare for an encounter | Saved build and Journey objective | Find drops, locations or help | Return after build or progress changes |
| Journey | Decide what happens now and next | Plan, queue, notes and completions | Open connected record/build | Continue the playthrough |

No page ends with only a route back to a list. Each provides at least one
continuation into Journey, build, acquisition, encounter preparation or help.

## Acceptance tests

The retention loop passes when an owner can:

1. Search for an authority-backed DD2 record with category filtering or a
   minor typo.
2. Understand its type and summary in results.
3. Open its complete spoiler-safe record.
4. Save it with a bounded purpose and private note.
5. Make it Current Objective or Up Next in an owned DD2 Journey.
6. Connect an owned DD2 build and select Arisen, Main Pawn or party planning.
7. Follow contextual acquisition, enhancement, vendor/location and encounter
   relations supplied by the active release.
8. Mark the record collected, completed, failed or skipped.
9. Open the next relevant relation, build, Journey or LFG action.
10. Leave and return to the hub, where the Journey, objective, saved record,
    recent record and build resume paths remain available.

Security tests must also prove cross-owner Journey/build IDs fail, concealed
records cannot be saved before reveal, text and arrays stay bounded, CSRF is
required, and public pages never serialize private player state.

Journey deletion removes Journey-scoped record context. The approved
irreversible full-account deletion expansion removes DD2 player records, build
versions and builds in dependency order. Dedicated tests cover the complete,
absent and partially installed wiki schemas.
