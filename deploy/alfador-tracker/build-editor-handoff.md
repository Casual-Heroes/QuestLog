# Independent Alfador Tracker: manual build editor extension

Prepared 2026-11-04. OpenAPI version 1.1.0; native protocol remains 1.
Source implementation, operator activation and Desktop/live acceptance are
separate states. This document does not claim production write activation.

## Boundary and compatibility

Client: `alfador-tracker-windows`; audience: `questlog.alfador-tracker.v1`.
Use the existing independent PKCE sign-in, encrypted local credential storage,
refresh/revoke/device management and truthful application version headers.
Never use Core/Corvus credentials, listener keys or browser-cookie fallback.
Never forward Tracker credentials or private payloads to Core/model context.

The original `/manifest/`, build-list and build-detail response shapes remain
unchanged. Existing grants remain read-only, including after policy registration
or refresh. Editor capabilities have a separate additive discovery route.
This extension supports ER (`elden_ring`) and ERR (`err`), not other games.
It neither imports nor modifies local game saves or existing Journey save locks.

## Routes and scopes

All paths below are relative to the fixed trusted QuestLog HTTPS origin.

| Method | Route | Scope |
| --- | --- | --- |
| GET | `/api/v1/alfador-tracker/editor-manifest/` | Public capability discovery |
| GET | `/api/v1/alfador-tracker/me/builds/{build_id}/editor/` | `tracker:builds:read` |
| GET | `/api/v1/alfador-tracker/catalog/` | `tracker:builds:read` |
| PUT | `/api/v1/alfador-tracker/me/builds/{build_id}/save/` | `tracker:builds:write` |

Exact schemas are in `app/alfador_tracker/openapi.json`, also served at
`/api/v1/alfador-tracker/openapi/` after the operator reloads the service.
Private calls require the dedicated bearer plus `X-App-Version` and
`X-QuestLog-Protocol: 1`. Do not attach cookies, Origin or owner overrides.

Build-write requires builds-read in the requested scope set. It must first be
registered by the operator, then requested through a new browser authorization.
The browser displays an additional unchecked write-approval checkbox. Omitting
it grants only the approved reads; check the token response's actual `scope`.
Do not infer write authority from discovery or from an older refresh token.
Writes also require the owner's verified email, matching the site's write rule.

This is manual Desktop editing authority, not the future AI approval contract.
The token authorizes the installation; it does not cryptographically prove a
human pressed Save on every request. Desktop must expose an explicit Save action,
not background sync. AI proposals still need their separate review/permit design.

## Editor and save flow

1. List owned builds using the existing read route. Keep the opaque ID returned
   there; do not use numeric SQL IDs or share tokens as route identities.
2. GET that build's `/editor/`. Retain its exact `revision`, `game`, full `build`
   object, hydration `items`, warnings and `game_data_version`.
3. Populate choices through the game-filtered picker. Use `selection_value`
   verbatim; display names and icons are not authorization identities.
4. On explicit Save, PUT a JSON object with exactly `game`,
   `expected_revision` and the complete edited `build` returned by the editor.
   Partial objects and unknown/server-owned fields are rejected.
5. Replace local editor state/revision with the successful response, which also
   supplies `history_version`. A replay with the old revision returns 409.

Minimal client pseudocode (no credentials or private data in logs):

```python
current = tracker_get(f"/me/builds/{opaque_build_id}/editor/")
edited = edit_in_desktop(current["build"])
saved = tracker_put(f"/me/builds/{opaque_build_id}/save/", json={
    "game": current["game"],
    "expected_revision": current["revision"],
    "build": edited,
})
```

The example helper prefix is `/api/v1/alfador-tracker`. Exact properties differ
between `EditorER` and `EditorERR`; use those OpenAPI schemas, not an invented
cross-game union. Payload includes the site's persisted base attributes/class,
rune level/override, six weapon slots, affinities, skills, upgrades, armor,
talismans, spells, spirit upgrade, Tears and Scadutree level. ERR additionally
includes Enkindlings, main/minor Fortune, Curios and rune inventory.

Visibility is read-only under `read_only.is_public`, not editable `build` data.
The current saved-build tables do not persist a Great Rune selection; the editor
returns `great_rune_not_stored_in_saved_build`, not a guessed field. Unknown
legacy item choices remain explicit unresolved hydration. Malformed stored JSON
returns `legacy_build_requires_review` without silently clearing it. Known legacy
armor/talisman IDs are normalized only through unique current catalog identity.

The revision binds all editable values, visibility, timestamp, exact game,
resource identity and data version. Save locks the owner/game row on MySQL,
checks that revision, validates choices with existing site implementations,
conditionally updates the owner row and records existing build history in the
same transaction. Final credential/policy verification happens before commit.
Denied/expired/revoked authority or validation failures roll back the transaction.

On 409, fetch the current editor and let the player review their pending edits;
never silently overwrite, merge, or retry with a freshly substituted revision.
A lost success response is ambiguous: reload before retrying. The endpoint does
not promise a persisted idempotent replay receipt.

No create, delete, publish/unpublish, share-token, user, collection, Journey or
game-save writes are provided. Updating a build does not implicitly update a
Journey's previously captured build revision or rebind local tracking locks.

## Picker and icons

GET `/catalog/?game=err&category=armor&slot=helm&q=knight&limit=25&offset=0`.
`game` and `category` are required; `q` is bounded to 100 characters, limit 1–50,
offset 0–10000. Follow `next_offset` until null rather than assuming one page is
the complete catalog. Slot filtering supports the four armor slots or six weapon
slots; all weapons may occupy either hand subject to the site's loadout rules.

Categories: weapons, armor, talismans, classes, spells, ashes, spirits, tears,
fortunes, curios, runeforging, affinities, enkindling. ERR-only categories return
empty results for vanilla ER. Data uses the existing QuestLog catalog and save
validators, not a duplicate regulation export or independent AI formulas.

Selector namespaces follow the site's persistence contract: weapon/class IDs are
SQL catalog identities; armor/talismans use current regulation identities; spell
IDs follow the site's ER plus ERR-specific offset convention. These are not
interchangeable. Treat every returned `selection_value` as opaque to the UI.

Each picker record and resolved editor item supplies `icon_url` when verified
staged art is available, otherwise null. Resolve the same-origin relative path
against the trusted QuestLog base URL. Do not construct filesystem paths or fetch
arbitrary remote art. Icons use the existing staged asset service, including its
receipt/hash checks; missing art is not replaced with a fabricated URL. Text
fields are untrusted display text; render with text nodes, not HTML insertion.

## Limits, errors and privacy

Save uses JSON, maximum 65536 bytes; other native request bodies remain 8192.
Queries remain 4096 bytes; responses 512 KiB; minimum polling 30 seconds.
Writes have an additional per-family/owner 20-per-minute budget and also consume
the existing 120/minute and 20/second budgets. Existing IP/DB time and pool bounds
remain unchanged; no background scanner or new worker is introduced.
Responses remain no-store/no-cache, no-referrer, nosniff and Vary Authorization.

400 malformed/unknown/duplicate fields; 401 invalid/revoked/expired credential;
403 unapproved scope/disabled policy/unverified write owner; 404 indistinguishable
foreign/missing build; 409 revision/game/name/legacy-data conflict; 413 size;
415 wrong media type; 422 invalid loadout; 426 app/protocol; 429 rate;
503 bounded service/response/time failure. No SQL parameters, tokens or private
payloads belong in telemetry. Correlate by safe request ID and outcome metadata.

## Operator and acceptance sequence

No new schema migration is required. No credentials are issued by this change.
Do not rerun installation or rotate legacy keys to enable this extension.

1. Review the candidate/tests and check effective proxy/Gunicorn redaction.
2. Operator reloads the existing service through the normal release process.
3. Verify original discovery and new editor discovery while writes remain off.
4. Run `manage_alfador_tracker status` locally. Preserve its complete current
   owner allowlist when configuring; this command replaces, not appends to it.
5. After acceptance gates, use `manage_alfador_tracker configure` with the exact
   existing `--owner-user-id` values, `--enable --confirm-log-redaction` and
   `--allow-build-write`. This only permits future explicit write consent.
6. Sign in again from the new Desktop candidate requesting builds-read + write;
   approve the unchecked write checkbox. Verify the returned scope, owner, client
   and actual app version, then test editor/picker/manual save/conflict/revoke.

Rollback: remove registration with `--deny-build-write` while preserving current
enabled state and owner list; existing read-only families remain usable.
Write-bearing families fail the policy check and require new read-only consent.
Owner device-family revoke and client-wide disable remain available.

Source acceptance covers ER/ERR schemas, complete save/history, unchanged read
clients and listener keys, scope registration/fresh checkbox, cross-owner/wrong
game/missing resource, slot/path/conflict checks, stale editors/replay, revoked
tokens/final-check rollback, JSON/body bounds, literal text and icon validation.
Public production catalog reads were checked without modifying player rows.

Validation receipt (2026-11-04): combined catalog/Corvus/Tracker/QuestLink/desktop
and ER/ERR regression suite: 277 tests passed. Final focused Tracker run after
OpenAPI refinements: 50 tests passed. Diff whitespace and scoped secret guard
checks passed. An existing rate-budget test was made deterministic by fixing its
clock within one rate window; no production rate policy was weakened. The existing
admin-tools template-loader warning remains unrelated. No commit, push, service
reload, write registration or production build mutation was performed.

Real InnoDB write verification completed 2026-11-04 using
`manage_alfador_tracker verify-build-edits`: both ER and ERR produced one HTTP 200
and one HTTP 409 for simultaneous saves, with exactly the original and accepted
history revisions. Revocation after the tentative save but before final
authorization returned HTTP 401 and rolled back both build and history. All
disposable tables were removed. No real user, build, grant or credential row was
modified or emitted. The verifier uses process-local adapters and connection-local
synthetic users, never patches running web workers, and requires CREATE/DROP
privileges only for its uniquely named disposable clones.

Activation preflight found the on-disk QuestLog nginx virtual host inheriting
`access_log /var/log/nginx/access.log;` with no path-only format override in its
includes. Effective `nginx -T` and runtime process arguments could not be fully
verified with the current operator privileges. Do not attest redaction or enable
write registration until the nginx/Gunicorn logging configuration and sentinel
checks are verified. Policy registration remains unchanged; Desktop end-to-end
acceptance is still pending. SQLite tests alone are not proof of MySQL behavior.
Never run destructive race tests on a real player build. Source tests, reload,
scope registration and live acceptance must be reported separately.

Combined logging preparation and operator commands are in
`logging-redaction-operator.md` and `error-log-sanitizer.md`. Error formatting and
the isolated nginx receiver are implemented in source; production installation,
reload, sink coverage and live acceptance remain operator gates. Diagnostic
categories and transactional security audits are preserved, not suppressed.
