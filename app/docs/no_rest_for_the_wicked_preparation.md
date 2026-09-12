# No Rest for the Wicked: QuestLog preparation plan

Status: versioned catalog, builder, journeys, and first Intelligence adapter implemented; realm sync pending
Updated: 2026-08-30
Target game key: `no_rest_for_the_wicked`

The current realm and Intelligence boundary is maintained in
`app/docs/questlog_nrftw_realm_intelligence_plan.md`.

## Executive decision

Build the Wicked integration as the first versioned, realm-aware QuestLog game
module. Do not add Wicked as another branch in the Elden Ring/Reforged tables.
The existing implementation is effective for two closely related catalogs, but
its per-game build tables and repeated `elden_ring`/`err` allowlists will become
expensive and error-prone as soon as a structurally different game is added.

Do not present an Early Access calculator as the October 2026 1.0 builder.
Moon Studios has announced a reimagined class and progression system, new
equipment, 15+ regions, additional bosses, horde and endgame content, and
persistent cross-platform realms for 1.0. The current builder is intentionally
version-pinned to Steam build `22928553`, labels itself Early Access, and limits
its calculations to intrinsic weapon progression that the imported snapshot
actually contains.

## Current snapshot and production activation

Steam build `22928553` is an April 2026 Early Access snapshot. The importer
validates archive paths, hashes, identifiers, joins, counts, PNG dimensions,
and a pinned Claymore calculation fixture. Those checks establish integrity,
not official provenance or 1.0 accuracy.

The imported runtime package is deliberately excluded from Git. Deploying the
application code alone therefore leaves the public site in its unavailable
state. Production activation requires the exact validated ZIP to be transferred
through a private deployment channel and imported on the application server:

```bash
chwebsiteprj/bin/python manage.py import_nrftw_release /secure/path/nrftw-snapshot.zip
```

The command stages and validates the complete package before atomically moving
the active pointer. After activation, verify the hub, item catalog, builder data
API, one Claymore progression response, and an item image. Never commit the ZIP,
expanded datasets, or extracted game artwork to the public repository.

Create the shared, game-agnostic build table once per database before enabling
account saves:

```bash
chwebsiteprj/bin/python manage.py ensure_soulslike_builds_v2
```

NRFTW then appears as a third mode at `/soulslike/builder/?game=nrftw` and uses
the same planner-level Save, Reset, My Builds, stable-ID rename, sharing, and
delete flow as Elden Ring and Reforged. The old dedicated NRFTW builder URL
permanently redirects to the shared planner.

The present snapshot contains weapons, shields, runes, items, entities, gems,
enchantments, balance sections, calculations, and mapped item images. It does
not contain armor or ring records. Stable top-level IDs are decimal strings;
raw nested numeric GUID values are not used because some exceed JavaScript's
exact integer range.

Raw NRFTW archives are not advertised through QuestLog's public data manifest
or bulk-download endpoint. Public pages query them server-side, and the builder
receives a bounded projection containing names, stable IDs, compatibility data,
and intrinsic progression only. This reduces accidental redistribution and
keeps imported prose and unused raw fields out of browser responses.

## Run, Realm, and save-state boundary

QuestLog can create manual NRFTW runs from a version-pinned account build. A
run receives the selected equipment checklist and the boss variants in the
active entity release. Deaths, session timing, boss completion, and checklist
state use the existing SoulsLike run service.

Realm and character save synchronization remains a local-client task. The
current site release contains no `.cerimal` save fixture, so the site must not
guess offsets or accept raw save uploads. The local reader should publish a
sanitized contract only after format-version-3 records are mapped against more
than one save fixture:

- game build and save format version;
- locally pseudonymized Realm and character identifiers;
- save timestamp and monotonic state revision;
- stable catalog item IDs with quantities and equipped slots;
- defeated boss or entity IDs and progression flags;
- no raw save bytes, account tokens, Steam IDs, or unfiltered personal fields.

The eventual sync endpoint should be idempotent on Realm identifier plus state
revision, reject older revisions, retain the catalog release used to interpret
the payload, and preserve the last accepted state when a newer payload fails
validation.

## What the existing GameDB project does well

The referenced unofficial database provides a useful market baseline:

- Broad browse coverage for equipment, runes, enchantments, items, recipes,
  areas, bosses, vendors, town projects, and patch changes.
- A build maker with three combat sets, armor, three rings, weapon runes,
  utility runes, compatibility warnings, share links, and browser-local saves.
- Searchable category pages and individual reference pages.
- Honest uncertainty: its build maker says it does not invent damage, armor,
  weight, or attribute values it cannot verify.

The opportunity is not to reproduce those pages. QuestLog can connect the data
to a player's account, builds, characters, realms, friends, activity, and run
history.

## The QuestLog product advantage

### 1. A real build workshop

- Account-synced, editable, forkable, and version-pinned builds.
- Three weapon sets with per-weapon rune layouts and compatibility reasons.
- Exact gear state: rarity, tier, upgrade or Exalted state, facets,
  enchantments, gems or other sockets, and user-entered rolled values.
- Side-by-side comparisons and a clear distinction between verified,
  calculated, community-reported, and user-entered values.
- Build revision history so a 1.0 migration never silently changes an older
  Early Access build.
- Public build discussion, voting, moderation, and creator attribution using
  the community system already implemented for Elden Ring/Reforged.

### 2. Realm-aware progression

- Private realm records with owner, members, difficulty, tier, and game build.
- Shared boss, area, shortcut, vendor, town-project, recipe, and resource
  checklists.
- Party wish lists and shared-stash planning without exposing private inventory.
- Realm activity history: boss victories, town upgrades, major unlocks, and
  member milestones.
- LFG and community events linked to a realm or a planned activity.

### 3. Activity tracking that fits Wicked

Wicked should not inherit Elden Ring's death-counter assumptions. A generic
activity session should support a typed payload:

- Campaign or exploration session.
- Boss attempt session with attempts, deaths, party, duration, and result.
- Crucible run with chambers, Echoes, deaths, completion time, and rewards.
- Horde or other 1.0 endgame run.
- Farming route with target materials and yield.

This keeps shared QuestLog concepts - privacy, duration, collaborators, notes,
visibility, and stream overlays - while allowing Wicked-specific measurements.

### 4. Useful community intelligence

- Build popularity segmented by catalog version, activity, difficulty, and
  party size instead of one lifetime score.
- Rune/weapon pair usage with sample-size and patch labels.
- Boss and Crucible completion distributions without presenting correlation as
  a damage formula.
- Patch impact pages generated from independently verified catalog diffs.

## Versioned data contract

Every imported fact must be attached to a catalog release. Suggested core
tables or equivalent models:

### `sl_game_catalog_versions`

- `id`
- `game_key`
- `channel` (`early_access`, `release`, `founders_test`)
- `game_version`
- `source_revision`
- `source_sha256`
- `captured_at`
- `published_at`
- `is_active`
- `validation_status`

### `sl_catalog_entities`

- `id`
- `catalog_version_id`
- `entity_type`
- `stable_key`
- `name`
- `payload_json`
- `source_kind`
- `source_reference`
- `confidence`

Use a unique key on `(catalog_version_id, entity_type, stable_key)`. Stable keys
must come from our own deterministic normalization or independently obtained
game identifiers, never another website's URLs.

### `sl_catalog_relations`

- `catalog_version_id`
- `source_entity_id`
- `relation_type`
- `target_entity_id`
- `payload_json`

Relations cover rune compatibility, recipe inputs, loot sources, vendor stock,
area containment, boss rewards, upgrade paths, and other many-to-many facts.

### `sl_builds_v2`

- Shared columns: owner, game key, catalog version, name, description,
  visibility, share token, tags, timestamps, and revision number.
- A schema-versioned `payload_json` for game-specific loadouts.
- Indexed summary columns only where cross-build browsing needs them.

This avoids creating `sl_nrftw_builds`, then another table for every future
game. Existing Elden Ring/Reforged tables can remain stable and migrate later.

### Realm and activity records

- `sl_realms`: private realm metadata and catalog version.
- `sl_realm_members`: explicit membership and role.
- `sl_realm_progress`: typed, versioned progression facts.
- `sl_activity_sessions`: generic activity envelope.
- `sl_activity_events`: append-only, typed session events.

Private realm records must default to private and require explicit sharing.

## Data provenance and legal boundary

QuestLog code, database design, calculations, UI, writing, and workflows must be
original. The referenced GameDB site is competitive research, not an ingestion
source.

- Do not copy or scrape its page text, code, images, category descriptions, or
  compiled dataset.
- Do not assume its publicly visible facts are licensed for redistribution; no
  reusable dataset license was identified during this review.
- Obtain facts independently from authorized game files, official patch notes,
  official media, documented community submissions, or manual in-game
  verification.
- Store provenance, capture date, game version, and confidence with each import.
- Keep code licensing separate from data and media rights. A repository license
  cannot grant rights to Moon Studios' trademarks, art, text, or game assets.
- Use the game's name only for identification, include an unofficial-project
  disclaimer, and use official media-kit assets only under their actual terms.
- Treat this section as an engineering policy, not legal advice; review public
  distribution and asset use with qualified counsel before launch.

## Security and privacy gates

- Default realms, party membership, inventories, and activity details private.
- Use stable internal IDs; never expose local save paths, platform account IDs,
  realm secrets, or raw imported save blobs.
- Parse any future save data offline or in an isolated worker with file-size,
  type, recursion, and time limits. Do not deserialize game files in a web
  request.
- Require CSRF for cookie-authenticated writes and a scoped listener key for any
  desktop integration, following the hardened SoulsLike write path.
- Apply ownership checks to every realm, build, checklist, and session mutation.
- Rate-limit share, comment, vote, upload, import, and public-search endpoints.
- Strip private fields before caching or serializing public build/realm views.
- Record catalog import hashes and reject unexpected duplicate stable keys.

## Delivery plan

## Calculation profile policy

- The live planner currently uses `early_access-22928553-v1`, sourced from
  Steam build `22928553`.
- Saved builds retain their catalog release ID and calculation profile. Never
  recalculate an Early Access build with 1.0 rules without an explicit user
  migration.
- The 1.0 data import must create a new calculation profile, rerun the weapon,
  armor, shield, quiver, ring, rune, status, and load fixtures, and show a
  patch-difference review before it becomes the default.
- Early Access formulas remain available for historical builds after 1.0.

### Phase 0  -  now: foundation

1. Introduce a central game registry instead of expanding scattered allowlists.
2. Define the versioned catalog, generic build, realm, and activity contracts.
3. Add a disabled Wicked game profile behind a feature flag.
4. Add fixture-based contract tests with synthetic data only.
5. Document the independent extraction and verification workflow.

### Phase 1  -  pre-1.0: product shell

1. Build a Wicked hub shell with release status and no unverified counts.
2. Build catalog navigation against synthetic fixtures.
3. Build account-synced draft builds with version and schema labels.
4. Build private realm and party-planning prototypes.
5. Prepare import diff reports and validation thresholds.

### Phase 2  -  1.0 launch ingestion

1. Capture the exact public 1.0 build identifier and channel.
2. Run independent extraction and manual verification samples.
3. Diff the 1.0 catalog against the final Early Access fixture.
4. Block publication on duplicate keys, orphan relations, impossible slot
   assignments, missing provenance, or unexplained count drops.
5. Publish reference pages first; enable calculations only after their formulas
   have reproducible tests.

### Phase 3  -  product launch

1. Release the builder and account-synced build library.
2. Release private realms and shared progression.
3. Release boss, Crucible, and horde activity tracking as data becomes stable.
4. Add public build/community features after moderation and privacy review.
5. Generate patch-aware migrations without rewriting historical builds.

## First implementation sprint

The first code sprint should be deliberately small:

1. Add `soulslike_games.py` with immutable game profiles and capability flags.
2. Move `elden_ring` and `err` labels, modes, and build-table mappings into the
   registry without changing behavior.
3. Add a disabled `no_rest_for_the_wicked` profile with no database table and
   only `catalog`, `realm`, and `activity` capabilities declared.
4. Add tests proving unknown/disabled games cannot reach dynamic SQL or public
   routes.
5. Draft the generic catalog migration after the registry change is green.

## Research sources

- Official 1.0 announcement (October 2026, new progression, regions, realms,
  endgame, and cross-platform features):
  https://norestforthewicked.com/news/no-rest-for-the-wicked-1-0-launch-month-revealed
- Official persistent-realm and trading overview:
  https://norestforthewicked.com/news/being-wicked-together
- Official Crucible, Echoes, and Exalted gear overview:
  https://norestforthewicked.com/news/the-crucible
- Competitive baseline reviewed, not approved as a data source:
  https://norestforthewicked.gamedb.wiki/
- Competitive build-maker baseline:
  https://norestforthewicked.gamedb.wiki/wiki/build-maker/
