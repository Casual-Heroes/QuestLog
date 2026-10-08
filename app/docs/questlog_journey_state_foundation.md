# QuestLog generic Journey-state foundation

Status: approved for additive implementation on 2026-10-02.

Parent control:
`app/docs/questlog_redesign_audit_and_change_control.md`.

## 1. Identity and existing dependencies

The first adapter binds generic player-authored Journey state to an existing
Soulslike Journey in `sl_collection_sessions` using its `session_token`.
`sl_collection_sessions`, `sl_run_play_sessions`, boss/death records, saved
builds, overlays, and Desktop Tracker contracts remain authoritative and are
not migrated or replaced.

Initial surfaces:

- `/soulslike/runs/<token>/` reads Journey state after its existing
  owner/public authorization decision.
- `/api/soulslike/session/<token>/journey-state/` lets only the signed-in owner
  update Journey state.
- `ensure_journey_state_schema` installs the additive table before deployment.

## 2. Current behavior and problem

QuestLog records objective evidence including sessions, deaths, bosses,
playtime, builds, and generated comparisons. It does not store the player's
current goal, intended next action, or private cross-session note. Landing and
Continue experiences therefore cannot truthfully show the complete context
needed to resume a game after time away.

## 3. Target behavior

The generic state record stores:

- source type and source identifier;
- owner and normalized game key;
- current goal;
- next action;
- private notes;
- independent opt-in public sharing for current goal and next action;
- created and updated timestamps.

An adapter verifies that the source exists and belongs to the caller before a
write. Public readers receive only explicitly shared goal/action fields and
only after the source page has independently established public visibility.
Private notes are owner-only and can never be marked public.

The first interface appears on Soulslike Journey detail. Creating generic
manual Journeys and adapting Remnant II, FFXIV, Enshrouded, or future desktop
trackers are later phases.

## 4. Acceptance and security cases

- Existing Journey detail pages continue to work when no state row exists.
- Only the authenticated source owner can create or update state.
- Guest, non-owner, and public-token-only writes fail.
- Cookie-authenticated writes retain Django CSRF enforcement.
- Inputs are plain text, trimmed, sanitized, and bounded: 300 characters for
  goal/action and 4,000 characters for private notes.
- Unknown fields do not alter stored state.
- Public viewers receive shared goal/action only when the underlying Journey
  is already public; they never receive notes.
- Clearing a field stores `NULL` and does not leave stale public text.
- Deleting the source Journey deletes its player-authored state, including
  private notes, while preserving the existing tracker tombstone contract.
- Database statements remain parameterized.
- Schema absence fails safely for writes and degrades to empty state for reads.
- No game files, game-derived data, assets, dependencies, or tracker protocol
  changes are introduced.

## 5. Change surface

Expected files:

- a new Journey-state schema/service module;
- a new additive schema management command;
- the Soulslike view, URL configuration, and Journey detail template;
- focused service, authorization, CSRF, rendering, and route tests;
- this phase record and the parent control document.

Overlapping unrelated working-tree changes are preserved. No repository
cleanup, commit, push, source-record migration, or bulk backfill is part of
this phase.

## 6. Validation and rollback

Required validation:

- focused Journey-state tests;
- affected Soulslike Journey-detail and write-security tests;
- route resolution and template rendering checks;
- `python manage.py check`;
- schema install idempotency where a MySQL test connection is available;
- `git diff --check`;
- review of the exact scoped diff.

Rollback removes the Journey-state interface and endpoint first. The additive
table may remain dormant without changing tracker behavior. Dropping it is a
separate destructive operation and is not performed automatically.

## 7. Implementation and validation evidence

Implemented additively on 2026-10-02:

- `web_journey_states` with a case-sensitive, unique source binding;
- owner-verified Soulslike adapter using the source table's canonical token;
- current goal, next action, private notes, and independent public switches;
- owner editor and privacy-filtered public rendering on Journey detail;
- authenticated, CSRF-protected, rate-limited update endpoint;
- safe empty-state behavior when no state row exists;
- explicit 503 behavior when a write cannot reach the additive schema;
- no backfill and no fabricated rows.

Validation results:

- 82 focused Journey, landing, onboarding, write-security, route, desktop, and
  play-session tests passed in the final combined focused run;
- `python manage.py check` completed with no errors and the pre-existing
  `admin_tools.W001` warning;
- Python compilation completed for the new and affected Python modules;
- `git diff --check` completed without errors;
- the schema command succeeded twice against the configured MySQL database,
  proving idempotency;
- the installed table's columns, lengths, nullability, and binary source
  collations were verified through `information_schema`;
- the installed table contained zero rows after setup;
- the owner-approved public Journey rendered locally over HTTPS with status
  200 and did not expose an owner editor or private state.

Manual owner editing and desktop/mobile visual review remain release checks.
The broader redesign and repository reconciliation are not complete.

The broader `django test app` gate discovered 1,265 tests. After correcting the
capability registry's CSP integration, the final broad run had six failures;
none exercise Journey state or the capability registry:

- CSP direct-style writes in Stream Arena templates/build artifacts;
- em dashes in other pre-existing templates;
- an ERR Black Cradle test expecting regulation `2.3.5.2` while the active
  implementation returns `2.3.5.3`;
- the Stream Arena scene bridge not using the responsive full-page shell;
- an older builder intelligence copy assertion;
- an existing `font-family: Inter` brand-identity violation.

These are recorded as separate regression/security/design work and were not
silently mixed into this phase. Because the broad gate is not green and manual
visual checks remain, this phase is not labeled release-complete.

## 8. Build-to-Journey cardinality correction

Decision recorded on 2026-10-03:

- one saved build can belong to only one non-deleted Journey;
- a loaded, owned build resolves and displays its connected Journey directly;
- a builder offers only active, compatible Journeys that are still waiting
  for a build;
- a completed Journey retains its build relationship as part of its history;
- a new playthrough or NG+ requires a distinct Journey and a distinct saved
  build;
- linking continues to require matching ownership, game, and game mode, and
  does not change either record's privacy;
- existing duplicate relationships are logged for investigation rather than
  being destructively merged or reassigned.

The application serializes the owner's compatible Journey rows while linking
and rejects a build already connected elsewhere. A database uniqueness
constraint may be added only after a production duplicate audit and an
explicit migration plan, because the current shared Journey table stores build
identifiers from multiple game-specific tables.
