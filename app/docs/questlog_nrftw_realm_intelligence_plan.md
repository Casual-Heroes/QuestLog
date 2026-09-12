# QuestLog NRFTW realm and Intelligence plan

Status: product contract drafted; shared run adapter implemented August 30, 2026
Game key: `no_rest_for_the_wicked`
Ruleset: `early_access` (version-pinned; never silently interpreted as 1.0)

## The product decision

No Rest for the Wicked should use the same QuestLog Intelligence vocabulary as
ER/ERR where the evidence is genuinely the same. It should not inherit Elden
Ring assumptions where the game is structurally different.

The durable hierarchy is:

```text
Realm
  -> Character journey
       -> Play session
            -> Activity / encounter
                 -> Timestamped evidence
       -> Immutable build revisions
  -> Shared realm progress and history
```

- A **realm** is the persistent world and shared progression container.
- A **journey** follows one character/build story over time.
- A **play session** is one sitting inside that journey.
- An **activity** says what happened during the sitting: exploration, a boss,
  Crucible, farming, a town project, or a future 1.0 endgame mode.
- A **build revision** changes the loadout without creating a new journey.

This prevents a town upgrade from being treated as a build change and prevents
a respec from pretending the player began a new realm.

## What NRFTW can use now

NRFTW already records its journeys, play sessions, selected bosses, deaths,
clears, survival, item checklist, and account-owned versioned builds in shared
QuestLog stores.

The NRFTW Intelligence adapter now also:

- accepts NRFTW in the shared run-comparison and boss-wall loaders;
- exposes NRFTW as its own scope in the longitudinal Intelligence dashboard;
- preserves `early_access` as its own ruleset instead of calling it vanilla;
- pins the exact NRFTW catalog/build revision when a linked run begins;
- opens a new immutable performance segment when that linked build is saved;
- resolves NRFTW attributes and equipment for comparison surfaces;
- presents the complete saved NRFTW loadout on revision comparisons and
  includes Focus in stat-change and early-correlation evidence;
- keeps ER, ERR, and NRFTW comparison candidates isolated from each other.

That gives NRFTW the same honest questions that are already useful in ERR:

- Was this sitting better than the last one?
- Is a specific boss becoming a real wall?
- Did deaths or clears change after this exact build revision?
- Is the current journey progressing differently from an earlier journey?

Older NRFTW runs cannot receive invented historical build boundaries. New
linked runs create the evidence prospectively.

## Realm MVP: what a player should actually see

### 1. Realm home

- realm name, game build, difficulty, owner, members, and privacy;
- last successful sync and the source of every fact;
- one clear **What should we do next?** panel;
- recent meaningful changes since the member's previous session;
- current boss pressure and planned group activity.

### 2. Town plan

Each project is one of three visibly different states:

- **Planned**  -  the group wants to do it;
- **Confirmed manually**  -  a member marked the in-game state;
- **Synced**  -  a local reader observed it in a validated save revision.

The project card can show current stage, prerequisites, material goal,
contributed/available quantities when explicitly shared, timer, unlock result,
and which vendor or service changes. QuestLog must never blur a wish list into
verified inventory.

### 3. Realm history

The useful feed is not every item pickup. It is a concise change log:

- town project started or completed;
- vendor tier changed;
- boss/variant defeated;
- shortcut, whisper, recipe, fast-travel point, or major area unlocked;
- bounty, challenge, outbreak, or world event completed;
- member joined or left;
- game build/catalog version changed.

The default view answers, **What changed while I was away?**

### 4. Activities

NRFTW needs typed activities rather than one generic death run:

- campaign/exploration;
- boss attempt;
- Crucible;
- farming route;
- town-project push;
- future Horde/1.0 endgame activity.

Each type keeps the shared envelope - realm, journey, session, members, start,
end, visibility, notes, and tracking health - then adds only its own validated
metrics. Crucible can track chambers, Echoes, completion, and rewards; farming
can track target materials and confirmed yield.

### 5. Realm + build Intelligence

The strongest NRFTW answers combine layers without confusing them:

- Did a build revision reduce deaths against the same boss?
- Was that evidence recorded in the same realm, difficulty, party size, and
  catalog release?
- Did a town/vendor upgrade unlock the tool the group was waiting for?
- Which planned project removes the most current blockers?
- What remains incomplete before the next shared goal?

Difficulty, party size, realm, activity type, catalog release, and tracking
coverage are comparison dimensions - not footnotes.

## Required sanitized sync contract

The site must not accept raw `.cerim`/save files. A local reader should send a
bounded, versioned projection only after the format is validated against more
than one fixture:

```json
{
  "schema_version": "nrftw.realm-state.v1",
  "game_build": "...",
  "catalog_release_id": "...",
  "realm_ref": "locally-pseudonymized-id",
  "state_revision": 42,
  "observed_at": 0,
  "scope": {
    "realm": {},
    "characters": [],
    "progress": [],
    "activities": []
  }
}
```

Acceptance rules:

- idempotent on realm reference plus state revision;
- reject older or duplicate revisions without duplicating events;
- every catalog fact uses a stable ID and pinned catalog release;
- every field declares realm, character, account, or temporary scope;
- retain the last valid state when a newer payload fails validation;
- no Steam ID, platform token, local path, raw save bytes, or private inventory
  unless the member explicitly chooses a bounded sharing mode;
- all realm records private by default.

## Data still blocking a truthful realm tracker

The current extracted release is rich enough for reference pages and planning,
but not authoritative enough for live realm state. Before implementation needs
to claim synchronization, the extractor must provide:

- stable save-state keys and a sanitized fixture;
- project stage -> material -> timer -> unlock joins;
- vendor -> tier -> stock/service/project joins;
- boss, shortcut, fast-travel, quest, activity, and event save flags;
- character-vs-realm-vs-account ownership for every saved field;
- reset/rotation identifiers and timestamps;
- party-size, difficulty, and realm metadata needed for fair comparisons.

Until then, a realm prototype may support **planned** and **manually confirmed**
state, but it must not label either one as synced.

## Phase 7: monetization without holding player data hostage

Phase 7 in the strategic handoff is a monetization prototype, not permission to
paywall the new realm foundation.

### Always free

- create and use a private realm;
- current realm state and meaningful history;
- manual confirmations and corrections;
- members, privacy, sharing controls, export, and deletion;
- basic session, run, boss-wall, and build-revision evidence;
- source/provenance and tracking-health visibility.

### QuestLog+ candidates worth testing

- advanced cross-session and cross-realm reports;
- deterministic **best next project** and resource-shortfall planning;
- catalog/patch migration impact across saved builds and realms;
- deeper build/activity/difficulty/party-size cohort analysis;
- scheduled personal reports and cached natural-language explanations grounded
  in the deterministic contracts;
- longer-range forecasts and scenario planning, not ownership of the history.

### Community Pro candidates

- larger shared planning boards and granular coordinator roles;
- scheduled realm nights, recurring project pushes, and operational summaries;
- configurable Discord delivery and acknowledgement status;
- community-wide anonymized activity summaries with minimum sample sizes;
- moderation/audit controls for shared confirmations.

Do not build the paywall first. Instrument entry into these advanced views,
offer a clearly labeled preview, and measure whether members return to them or
ask to use them again. AI is optional explanation over computed facts and must
have a separate opt-out and disclosure.

## Delivery order

1. Smoke-test a fresh linked NRFTW run: two play sessions, focused boss deaths,
   a saved build revision, clear, and run comparison.
2. Add adapter contract tests to every future NRFTW release fixture.
3. Design the private realm tables and manual planning UI against synthetic
   data; do not imply save sync.
4. Complete the missing extractor/save-state contract and provenance checks.
5. Add idempotent realm snapshot ingestion and derive append-only changes.
6. Add typed activities, then town/vendor/resource planning.
7. Run Phase 7 willingness tests on advanced planning and reports only after
   the free loop is genuinely useful.
