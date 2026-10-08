# QuestLog unified guest and member Journey entry

Status: approved unified Journey-entry implementation phase, 2026-10-02.

Parent control:
`app/docs/questlog_redesign_audit_and_change_control.md`.

## 1. Identity and current-state audit

- Public entry points: the supported-game card links rendered by
  `partials/guest_home.html` from `landing_context.py`, plus the existing
  supported builders.
- Existing Journey list: `/soulslike/runs/`, implemented by `sl_runs` in
  `views_soulslike.py` and rendered by `sl_runs.html`.
- Existing server create API: `/api/soulslike/session/create/`.
- Existing storage: authenticated Soulslike Journeys use
  `sl_collection_sessions` and related objective/tracker records.
- Existing guest precedent: builders use the versioned and bounded
  `device_build_vault.js` local-storage vault. Guest builds do not write to the
  application database and cannot publish or perform social actions.
- Current defect: promoted `Start a Journey` actions carry
  `requires_account`, so guest clicks are rewritten to registration. The
  Journey list and create API are also login-required. A guest can plan a
  build but cannot create the corresponding private Journey draft.

## 2. Target behavior

The page purpose for a guest is: create and return to a private Journey on this
browser without making an account.

The guest flow is:

1. Select `Start a Journey` for a supported game.
2. Open `/soulslike/runs/?game=<allowlisted-key>` without a login redirect.
3. Enter a Journey name and, optionally, Current Objective and Up Next.
4. Optionally connect an existing device-local build for the same game.
5. Save the Journey privately in a versioned, bounded local-storage vault.
6. Return later on the same browser to edit its plan or status.

The same product rule applies after authentication: a Journey may be created
without a build, and a compatible owned build may be connected later. A build
can still start a Journey as a convenience, but it is never a prerequisite.

The page title and primary action are always `Start a Journey`. Account state
is supporting context, not the product headline. Journey-capable game hubs use
the same `/soulslike/runs/?game=<allowlisted-key>` entry point for guests and
members rather than maintaining competing creation flows.

## 3. Storage and privacy contract

- Storage key: `questlog.device-journey-vault.v1`.
- Record schema: `questlog.device-journey.v1`.
- Records are private and local to the browser origin and profile.
- At most 20 records are retained per supported game.
- Each serialized record is bounded to 128 KiB.
- Imported backup files are bounded to 5 MiB and accept only the exact export
  schema and allowlisted game keys.
- Names and objective text are length-bounded. Objective types and statuses
  are allowlisted.
- A build reference may contain only the ID, game key, and display name of a
  same-game record already present in the private build vault.
- Local Journey content is rendered with `textContent`, never injected as
  HTML.
- Clearing browser data, private browsing, storage eviction, switching origin,
  browser, profile, or device can remove or hide drafts. The interface must say
  this plainly and provide download/restore controls.
- No guest Journey content is sent to QuestLog, analytics, search, community
  discovery, or a third party.

## 4. Access and security cases

- Guest GET of `/soulslike/runs/` renders the local Journey workspace.
- Authenticated GET renders the database-backed Journey list and a direct,
  build-optional Journey creation form for the selected allowlisted game.
- Guest creation remains device-local and performs no anonymous server write.
- Signed-in unverified accounts may create at most one private server-backed
  Journey. The server ignores any request to publish it. Verification remains
  required for public sharing and other social actions.
- Verified members may create private or public Journeys. Server create and
  mutation APIs retain login, CSRF, ownership enforcement, bounded input, and
  rate limiting.
- A build ID is optional. If supplied, it must resolve to an owned compatible
  build. Connecting a build later uses the same ownership and game-compatibility
  checks; Journey identity is not replaced by the build name.
- Device-local creation does not provide anonymous publishing, sharing,
  overlays, posts, comments, messages, follows, LFG creation, rewards, or
  economy actions.
- Query-string game selection is normalized through an allowlist and cannot
  select an arbitrary schema, adapter, table, or redirect.
- Invalid, oversized, cross-game, malformed, or over-limit imported records
  are ignored rather than interpreted.
- No automatic upload or merge occurs after login in this phase. A future
  account import requires its own owner/verification/idempotency audit.

## 5. Acceptance criteria

- Every landing `Start a Journey` link opens the guest Journey workspace for
  the intended game without visiting registration.
- Every promoted `Plan a Build` link continues to open its public builder.
- Guest builders expose both their established device-save behavior and a
  direct Start Journey action for the matching game; they do not substitute a
  login CTA for either private action.
- A guest can create, reload, edit, pause/complete, delete, download, and
  restore a private Journey draft.
- Device-local builds are offered only for the matching game and are attached
  by reference without changing or publishing either record.
- The UI distinguishes `Private on this device` from a QuestLog account
  Journey and explains the loss/backup boundary.
- Signed-in users can start a Journey without first creating a build and can
  connect an owned same-game build later.
- Every Journey-capable game hub links to this same creation route for both
  guests and members.
- Focused tests, the broader QuestLog regression suite, JavaScript syntax,
  Django system check, and `git diff --check` pass before completion is claimed.
- Desktop, mobile, keyboard, guest, and authenticated manual review remain
  release gates.

## 6. Change surface and rollback

The change surface includes the device Journey vault, guest and member Journey
templates, the authenticated create API, an owner-only build-link API, the
Journey Planner, Journey-capable hub actions, tests, URLs, and documentation.
Existing tracker records and builder save formats are not replaced.

Rollback removes the member create/build-link additions and guest template/vault
include, then restores the prior hub actions. It does not alter or delete
authenticated Journeys, builds, tracker data, objectives, or local build
records. The separate Journey local-storage key may remain inert so rollback
does not erase a guest's drafts.

## 7. Validation evidence and open release gates

Validation completed on 2026-10-02:

- `node --check app/questlog_web/static/questlog_web/device_journey_vault.js`
  passed.
- Python compilation passed for the changed Python and test modules.
- The focused guest Journey/builder suite passed 76 tests.
- The final guest/authenticated cross-feature regression gate passed 174
  tests, including onboarding, navigation, Journey state, build publishing,
  contextual activity, all affected builders, write security, and Journey
  sections.
- `python manage.py check` passed with the pre-existing
  `admin_tools.W001` warning only.
- `git diff --check` passed.

Unified member-entry validation completed on 2026-10-02:

- Python compilation passed for the changed view, URL, and focused test
  modules.
- Django loaded all 11 affected templates without a template-syntax error.
- The broader guest/member Journey, onboarding, navigation, objective,
  builder, Remnant II, Crimson Desert, community-state, and write-security
  regression gate passed 181 tests.
- `python manage.py check` passed with the pre-existing
  `admin_tools.W001` warning only.
- `git diff --check` passed.

The phase is implementation-validated but not release-complete. This
environment has no configured local browser executable, and the production
service requires administrator authentication to reload. Desktop/mobile,
keyboard, browser persistence, backup/restore, authenticated-return, static
collection, production reload, and live post-deployment verification remain
mandatory manual gates. No migration, commit, push, deletion, or anonymous
server write was performed.

## 8. Member builder round trip correction (2026-10-03)

The approved member flow is explicitly bidirectional:

1. A member may create a Journey with no build.
2. That active, unlinked Journey appears only in the matching game's builder.
3. A `journey=<token>` builder URL preselects the owned Journey; an arbitrary,
   non-owned, archived, completed, or cross-game token is not selected.
4. Saving the build connects it through the existing owner-only Journey build
   endpoint. Build and Journey visibility remain independent.
5. The Journey Planner continues to list compatible owned builds. When none
   exist, its build-planner action carries the Journey token so the saved build
   can return through the same connection path.

This is an adaptation of the existing builder save APIs and
`api_sl_journey_link_build`; it does not create another relationship table or
another Journey system. Attachment requires CSRF, authentication, ownership of
both records, the allowlisted game adapter, and explicit replacement
confirmation where a Journey already has a different build.

The authenticated Journey list currently fails when its Crimson Desert idle-
build query compares `cd_builds.name` and `sl_collection_sessions.build_name`
under different MySQL collations. The correction applies an explicit collation
only to that compatibility comparison. It does not mutate either table or
silently alter database defaults.

Validation completed for this correction on 2026-10-03:

- The focused Journey/linkage suite passed 52 tests.
- The cross-builder, Journey, navigation, onboarding, and write-security gate
  passed 192 tests with the application's configured cache access.
- Seven affected templates loaded successfully; Python compilation,
  JavaScript syntax checks, `manage.py check`, and `git diff --check` passed.
- `manage.py check` retained only the pre-existing `admin_tools.W001` warning.
- A read-only live-schema authenticated Crimson Desert Journey render returned
  HTTP 200 and the server-side selector query completed for all six
  Journey-capable game scopes.
- The updated NRFTW static source was installed into `staticfiles` and verified
  byte-for-byte; its URL cache version was advanced.

The production worker reload remains blocked: `systemctl reload casualheroes`
requires interactive administrator authentication unavailable to this
session. Therefore live post-reload owner/browser verification is still open,
and this correction must not be described as release-complete.

## 9. Builder and Journey selector completion (2026-10-03)

Owner browser review showed that the previously validated round trip was not
fully discoverable or complete:

- the authenticated Start a Journey form did not render its compatible build
  selector, even though the create API already accepted an optional build ID;
- builder selectors omitted active Journeys that already had a build, which
  made replacement and continued build iteration unavailable from the builder;
- Mortal Shell II used its server-rendered save path and had no explicit way to
  authorize replacing an existing Journey build connection;
- Journey creation replaced the player-entered Journey name with the selected
  build name for several game adapters.

The corrected shared behavior is:

1. Choosing a game on My Journeys immediately lists only owned builds from the
   matching game and mode.
2. No build remains the default and a Journey can still be created independently.
3. The server resolves and validates the submitted build ID through the existing
   per-game adapter before creating the Journey.
4. Every supported builder lists all active same-game Journeys, including those
   with an existing build.
5. Choosing a Journey that already has a build reveals an explicit replacement
   control. No replacement is inferred from selecting or saving alone.
6. The player-entered Journey name remains its identity when an existing build
   is selected.

This correction adds no table, migration, anonymous server write, automatic
publication, or cross-game relationship. The existing owner-only link endpoint
and builder save paths remain authoritative.

Validation completed for this correction on 2026-10-03:

- the focused Journey and linkage suite passed 49 tests;
- the cross-builder, Journey, navigation, onboarding, and write-security gate
  passed 187 tests;
- rendered My Journeys and shared builder-connection scripts passed
  `node --check`;
- Python compilation, Django system checks, and `git diff --check` passed;
- the only Django system-check result remained the pre-existing
  `admin_tools.W001` warning;
- read-only configured-database checks successfully resolved all six game build
  adapters and every active Journey selector scope.

The production worker still requires an authorized restart before owner browser
verification. No build, Journey, visibility setting, or relationship record was
changed during validation.
