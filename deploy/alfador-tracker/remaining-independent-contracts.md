# Independent Tracker expansion — Server A design contract

Date: 2026-11-04. Candidate **0.2.0-proposed** after Desktop binding evidence.
Status: **proposed, not implemented or enabled**.

Machine contract: `contracts/remaining-independent-tracker.openapi.json`.
Synthetic fixtures: `contracts/remaining-independent-tracker-fixtures.json`.
This is not a replacement for deployed discovery or OpenAPI. Every operation in
that file is a future operation, even where its URL shares a path with a live GET.
Desktop may build fixtures/interfaces against it, but must not enable writes
until Server A publishes implemented capabilities and verified acceptance.

The current source OpenAPI is **1.3.0**, not 1.2.0: 1.3 adds explicit missing
Curio repair, but does not supply the expansion requested here. Runtime activation
of each existing extension must still be checked independently.

### Existing runtime activation receipt (not expansion activation)

Origin HTTPS checks on2026-11-04 used the real hostname/certificate through
local nginx, without credentials:

- `/api/v1/alfador-tracker/openapi/`: HTTP200, version1.3.0, repair path published.
- `/api/v1/alfador-tracker/repair-manifest/`: HTTP200, correct repair schema,
  `enabled=true`, `write_scope_registered=true`, `automatic_changes=false`.
- Proposed `/api/v1/alfador-tracker/binding-manifest/` and `/catalog-release/`:
  HTTP404, as expected for unimplemented capabilities.

Authoritative existing contract remains `app/alfador_tracker/openapi.json`;
the separate Curio integration handoff is `legacy-build-repair-handoff.md`.
These origin discovery receipts are not an authenticated private build Save,
public-edge acceptance, new migration proof or Desktop end-to-end test. No
player save/permission was changed and no service reload was performed.

## Shared boundary

- ER/ERR only initially: `elden_ring` and `err`, isolated catalogs/calculators.
  Other Desktop game profiles do not automatically acquire these capabilities.
- Same independent client `alfador-tracker-windows`, audience
  `questlog.alfador-tracker.v1`, PKCE S256, exact registered callback, truthful app
  version and protocol negotiation. No legacy, QuestLink or Core credential
  substitution. No AI authority is added.
- Owner is derived only from the valid device grant. Every resource/mapping,
  referenced build/revision/item/boss and binding is reauthorized, including after
  alias resolution. Missing and foreign identities return the same 404.
- All new permissions require separate registration and fresh explicit browser
  consent. Existing read-only, build-edit and End/Reopen grants are not elevated.
  Owner-only pilot, verified email for writes, account health, revocation,
  expiration, rate limits, final-before-commit authorization and rollback apply.
- Native requests use Bearer, `X-App-Version`, `X-QuestLog-Protocol: 1`, no cookies,
  Origin, actor/owner override, arbitrary URL, filesystem path or credential field.
- Every mutation requires a UUID `Idempotency-Key`, except consuming a single-use
  browser-approved binding permit also binds that same key. Reusing a key with
  another payload returns 409. A replay must be reauthorized before any receipt
  is returned; revoked/disabled authorization cannot replay a prior success.
- Changes, revision increments, deduplication receipts, history and audit are
  atomic. Lost responses cause reconciliation, not blind retry or overwrite.
  Recheck current state, scopes, game, binding, release and account before commit.
- Private JSON is `no-store`, no-referrer/nosniff, Vary Authorization. Asset
  downloads are separately credential-free and integrity checked.
- Input limits: 64 KiB for build create/restore, 16 KiB for sync batches, 8 KiB
  for other writes, query 4 KiB, response 512 KiB. Lists default25/max50. Batch
  mutations max100. Existing 20 writes/minute per grant plus account/IP/burst
  limits apply initially; low-frequency sync batches replace per-frame traffic.
- Desktop sync is opt-in and independent of AI. No background scanning, polling
  game memory or local save mutation is authorized by these HTTP permissions.
- Audit retention180 days. Store 24-hour bounded idempotent response receipts,
  plus minimal used-key/digest tombstones for at least180 days; expired known
  keys require reconciliation. Offline queues must not auto-submit after24h.

### Ambiguous writes and reconciliation

Persist the exact outbound UTF-8 JSON body bytes, target path, method and UUID
operation key in encrypted local storage before sending. The request digest is
SHA256 over these bytes, with no trailing newline:

```text
ASCII("questlog.operation.v1\n") || ASCII(UPPERCASE_METHOD) || ASCII("\n")
|| ASCII(FIXED_PATH_WITHOUT_QUERY) || ASCII("\n") || EXACT_UTF8_REQUEST_BODY
```

Do not reserialize Unicode/whitespace/key order and assume the digest is unchanged;
do not include Authorization headers. The server computes/stores the same digest.
Read `GET /api/v1/alfador-tracker/me/operations/by-key/{operation_key}/` with
`X-Operation-Digest` and a currently authorized independent credential. The server
must still require the original operation's permissions and exact resource
ownership, not a new blanket operation-read permission. Foreign and unknown
keys are indistinguishable. A mismatched digest on a known owned key returns409.

This read never runs an operation or returns a raw approval permit. Its states:

| State | Meaning | Desktop action |
| --- | --- | --- |
| `committed` | Durable receipt confirms commit | Read canonical resource/sync state |
| `rejected` | Durable terminal rejection confirms no mutation | Review the error and current state |
| `in_progress` | Transaction outcome not terminal | Wait and recheck with bounded backoff |
| `committed_receipt_expired` | Used-key tombstone confirms commit; full receipt expired | Read canonical state; never resend |
| `rejected_receipt_expired` | Tombstone confirms terminal rejection | Manual review; never auto-resend |
| `unknown` | No authorized retained evidence of an outcome | Manual reconciliation, not assumed failure |

Every response has `safe_to_retry: false`. Unknown/expired state is not permission
to mint a fresh operation key or resend an uncertain mutation. If a user later
initiates a genuinely new action, it needs a fresh state/revision and explicit
intent. Event-ID dedupe remains independent of operation receipt expiry.

### Release pinning

`GET /api/v1/alfador-tracker/catalog-release/?game=...` will supply a public
`ReleaseIdentity`: canonical game, game version, catalog SHA256, regulation SHA256
and adapter version. Clients send that full identity unchanged on catalog-
dependent create, sync, correction, delete and restore requests. Sync state,
collection reads, previews and mutation receipts return the same pin.

The server compares every field against the selected approved release at read,
preview and commit; a changed pin rejects409 `release_changed` before mutations.
It must not silently upgrade, accept a client-proposed hash as authority, or
reuse results under a different release. Preview permits bind the pin and exact
displayed diff. Ordinary lifecycle hashes are not release/progress revisions.
This is a future contract rule, not a claim about current runtime adapters.

## Scope matrix (proposed; none registered by this document)

| Permission | Exact additional authority | Requires |
| --- | --- | --- |
| `tracker:journeys:create` | Create a new, empty owned ER/ERR Journey | journeys read; builds read if linking a build |
| `tracker:journeys:progress` | Explicit boss-progress deltas | journeys read + active authorized binding |
| `tracker:journeys:deaths` | Append distinct death events, never set totals/reset | journeys read + active authorized binding |
| `tracker:journeys:deaths:correct` | Separately preview/approve an initial or corrected death total | journeys read + active authorized binding |
| `tracker:journeys:collections` | Explicit collect/uncollect deltas | journeys read + active authorized binding |
| `tracker:bindings:read` | Read own non-capability save-binding state | journeys read |
| `tracker:bindings:write` | Request/consume owner-approved initial or migration proof | bindings read + journeys read |
| `tracker:builds:create` | Create private owned build, not publish or link to a save | builds read |
| `tracker:builds:delete` | Preview and confirm safe build deletion | builds read |
| `tracker:builds:history` | Read owned retained immutable history | builds read |
| `tracker:builds:restore` | Preview/restore a retained revision as a new current revision | builds history + existing builds write |
| `tracker:overlays:read` | Read sanitized owned encounter-theme configuration | journeys read |

Permission dependencies are enforced in registration, consent and runtime, not
only listed in documentation. Separate unchecked consent groups cover sync,
binding changes, build creation, deletion, historical access/restoration and theme
reads. A request containing all permissions must not imply blanket approval.

## A. Journey creation

`POST /api/v1/alfador-tracker/me/journeys/`

Input: game, human name, optional owned same-game independent build ID and
reviewed NG cycle. No owner, token, local path, private capability, initial
death count, boss history or arbitrary item state is accepted. The adapter
validates the actual supported cycle bounds against QuestLog's current game
implementation; wire bounds are not a claim about game mechanics.

Result: HTTP201 `MutationResult` contains the opaque Journey identity, canonical
game, revision, release pin and operation receipt—not a progress snapshot.
Desktop must follow with `GET .../journeys/{resource_id}/sync-state/` after the
201 or reconciled commit, before binding/sync. Creation initializes progress
server-side, but clients must not invent zero-valued fields missing from a reply.
The synthetic fixtures illustrate this exact response/follow-up sequence.
New-Journey creation is not permission to rebind an existing save or
reuse old local locks. Desktop explicitly picks/creates its Journey and then
uses the independently approved initial-binding flow. No automatic name match.

## B. Progress/death/collection synchronization

Read authoritative sync state from `GET .../journeys/{id}/sync-state/` using the
existing journeys-read scope. It includes a dedicated persistent progress
revision and binding identity/revision. Do not reuse the lifecycle hash or a
heartbeat-derived summary digest as a sync revision.

Mutation paths: `POST .../{id}/progress/`, `POST .../{id}/deaths/`, and
`POST .../{id}/collections/`. Exact bodies are in the OpenAPI artifact.

- Bind every batch to the exact owned Journey, game, active binding identity and
  binding revision, and expected progress revision. No active proof →409.
- Validate every boss/collection identity against the same game/release's
  canonical catalog. Expose read-only `collection-catalog` and `collections`
  pages; existing boss reads supply boss identities. Never accept arbitrary IDs.
- Boss mutations are explicit defeated/not-defeated deltas. Collections are
  explicit collected/not-collected deltas, not replace-all saves. Duplicate item
  IDs within a batch and unknown/foreign IDs reject the entire batch.
- Death events have distinct UUIDs, bounded observation times and optional
  canonical encounter IDs. Server increments totals once per accepted event;
  no client-selected total, XP, score, lifetime playtime or level is accepted.
- Importing an already-played local Journey must not fabricate thousands of
  historical death events. Use the separately consented manual correction flow:
  `POST .../{id}/deaths/correction-preview/`, then a separate human-confirmed
  `POST .../{id}/deaths/correction/`. Bind expected progress/binding revisions,
  proposed total, game, reason and preview permit. Record an immutable counter
  adjustment with before/after values, not fake event timestamps; retain the old
  event history. This grants no XP, ranking or competitive-score adjustment.
  Ordinary automated event sync cannot use this correction permission implicitly.
- Event identities are additionally unique per owner/binding/Journey so a
  different request key cannot duplicate a queued event. Stale batches return
  409 with a safe reconciliation signal, never an automatic merge.
- Client observations are **client-reported**, not proof of genuine gameplay or
  an anti-cheat attestation. Public/competitive scoring must not be upgraded by
  merely submitting these events. Keep existing hardcore restrictions.
- Completed/deleted Journeys and paused/disarmed bindings reject mutation. End
  and Reopen retain their own existing scope; reopening does not silently re-arm
  sync. Desktop must deliberately resume its approved binding workflow.
- Offline queues persist locally encrypted. After sign-in renewal, refresh both
  revisions and require conflict review; never replay with legacy credentials.

## C. Verified legacy binding migration — intentionally blocked pending proof

Desktop supplied descriptions of two distinct local algorithms. The preserved
Python Tracker uses host-dependent Path semantics and a colon-joined UTF-8 SHA256
truncated to16 hex characters. Current Alfador resolves paths with Node host
semantics and hashes a JSON tuple to64 hex. Neither includes an owner domain,
server challenge or salt. The local32-hex character ID is random, not proof.
No padding, rehashing, owner-view-handle substitution, name matching or changing
the algorithm's label can turn these into historical ownership evidence.

Server A inspected the relevant sources and **column names only** for the
47-column Journey table, five-column independent resource mapping table and
12-column device grant table. None has a save/slot/character/binding evidence
column. This scoped check establishes no independently stored matching evidence;
it is not an exhaustive search of private blobs or an assertion about every
unrelated database. No player record, path, save content or legacy key was read.

Both `accepted_lock_algorithms` and `accepted_legacy_algorithms` remain empty;
`initial_binding_enabled` and `legacy_migration_enabled` are fixed false in this
candidate. Local algorithm descriptions were supplied, but the referenced source
files, extraction script and emitted vectors were not attached here and were
not executed. Synthetic local vectors would establish local behavior only,
not the missing server verifiability.

### Candidate future lock commitment bytes — not a registered proof

The reserved new label `questlog.local-lock-claim.v1` is an enrollment **claim**,
not an accepted migration algorithm. Its canonical record is the ASCII compact
JSON array below, with exactly this order, no spaces/BOM/trailing newline,
unescaped ASCII field values, lowercase hexadecimal fields, and an unsigned
base10 integer slot (never a boolean, float or quoted number):

```text
["questlog.local-lock-claim.v1",owner_subject_id,independent_journey_id,
 wire_game,"windows",local_game_id,"alfador.save-identity.windows.v1",
 existing_64_hex_local_save_identity,random_32_hex_local_character_id,zero_based_slot]
```

Line breaks above are explanatory only; the actual bytes have none.
`existing_local_lock_digest = SHA256(canonical_array_bytes)` in lowercase hex.
`BindingConsume.local_lock_digest` must equal that same digest, not a save-content
hash, padded16-hex identity, hash of a display name or a different JSON object.
Wire `err` pairs only with local `elden_ring_reforged`; `elden_ring` pairs only
with local `elden_ring`. The subject and Journey must match authenticated
server-owned identities; client fields never select a different actor.

The64-hex local save identity is carried unchanged, not recomputed on Linux.
Neither a filesystem path nor mutable populated-slot bytes is uploaded. The
`local_character_id` field is explicitly32-hex random identity, not a supposed
64-hex character hash. `alfador.save-identity.windows.v1` is a proposed descriptive
label for the reported local algorithm, not a claim that Desktop registers it.

This new domain separation can describe a future owner-authorized enrollment,
but self-consistency and owner approval still do **not** prove a historical
save/Journey association or an active character. A later reviewed enrollment or
human recovery workflow and server-held evidence are required before enabling
either initial binding or migration. This candidate must continue to reject all
binding algorithm registrations/requests; a matching fixture is not activation.

Proposed sequence:

1. Desktop reads the server-owned binding manifest and its own binding state.
2. It submits an initial-binding or legacy-migration request using only approved
   commitments: algorithm/version, old owner-scoped identity digest, new Journey
   ID, and exact local lock digest. No legacy capability/key/save file/path.
3. Server derives owner from the new grant, locks the exact owned Journey and
   verifies the registered algorithm against its own legacy identity. Different
   game, ambiguous match, deleted Journey, unknown algorithm or changed binding
   rejects the request. A hash submitted by Desktop alone is not proof.
4. An authenticated browser page displays the exact proposed source/target and
   requires owner confirmation with CSRF. It cannot approve an unverified proof.
5. Only the originating device grant may consume the resulting single-use,
   five-minute permit, bound to owner/client/Journey/both identity commitments,
   binding revision and idempotency key. Revoke/expiry/change cancels it.
   Authenticated request-status polling returns `approval_permit` only to that
   originating grant while approved and unconsumed; it is null for other grants
   and other states. The stored approval expiry must not extend on polling.
6. Server returns a non-capability `binding_id` and mapping receipt. Desktop
   atomically appends the verified new identity while retaining the old locks
   and original local data. No automatic unlink/delete/rebinding by names.

An approved initial binding to a genuinely unbound Journey is a distinct request
kind, not a way around legacy-lock verification. The server cannot attest to the
contents of a Windows save or prove that the client retained local files; those
checks require Desktop's implementation and acceptance tests. If the old digest
cannot be server-verified, a separately agreed human migration workflow is
required; this contract does not silently substitute one.

Remaining design decision: agree a future enrollment/evidence source or a
separately approved human recovery workflow. More unowned local hashes alone
cannot solve this. Preserve the old locks and original files atomically; reject
conflicting/multiple matches. Never request live legacy tokens, paths or saves.

## D. Build create, history, restore, delete

Create uses the existing strict `EditorER`/`EditorERR` payload schemas and game
validators. It is private by default and rejects server-owned visibility/share
fields. It returns the canonical new opaque ID and current editor revision.

History GETs must be genuinely read-only. Existing website history reads can
prune history or synthesize a Current entry; the new read adapter must not call
that mutating route. Return opaque revision IDs, reason, timestamp, current/
retained state and safe display summaries; never expose share/listener tokens.
Historical legacy shapes get a typed `requires_review` status, not guessed data.

Restore is Preview then separate human Save: bind current build revision, exact
retained historical revision digest, release and approved diff. Validate the
historical loadout against current game rules, preserve visibility/save/Journey
bindings, and create a **new** current revision. No destructive history rewind,
silent repair, broad revision deletion or blind retry. Deleted/pruned/foreign
history cannot be restored; old unsupported selections require review.

Delete is Preview then separate human confirmation with its own scope. **Do not
reuse the legacy hard-delete handler**: it can remove history/comments/votes and
end linked active Journeys. Proposed independent deletion is a tombstone that
preserves pinned evidence, history, votes/comments and every Journey/save lock.
Block while an active Journey uses the build. Preview reports dependent Journey
counts and the exact revision, and Save rechecks them atomically. Completed
Journey evidence remains readable from its pinned snapshot; restoration of a
deleted build is not implied by history-restore permission. Tombstones require
an additive schema and clear public-page handling before activation.

## E. Overlay-theme reads

Read `GET .../journeys/{id}/overlay-theme/` with the new overlay read scope.
Use QuestLog's existing encounter theme/config and semantic conventions, but
return the opaque Journey ID instead of its legacy capability token. No overlay
key, browser source URL, arbitrary stylesheet/script URL or owner override.

Assets must be same-origin relative allowlisted static paths, bounded bytes,
declared CSS media type and SHA256, fetched without cookies/Authorization and
without redirects. No remote `@import`, external `url()` or executable content.
Digest integrity is not content safety. Parse the selected CSS into tokens/AST
using a reviewed parser and a narrow approved subset; reject every `url()`
(including data/local forms), imports, resource-loading rules, executable/
browser-specific bindings, unknown unsafe constructs and their escaped forms.
Do not use substring checks or a forbidden-character regex as the validator.
JSON `css_variables` colors are structured sRGB `{space,red,green,blue,alpha}`
objects with bounded integer channels and finite alpha, not arbitrary strings.
`--ql-scale` is a bounded number. Desktop converts those typed values to CSS
locally; `url(...)`, `var(...)`, expressions and raw CSS are not accepted values.
The actual stylesheet parser and malicious escaped-token fixtures remain an
implementation gate; no parser has been installed or live CSS changed here.
Private configuration remains no-store; verified immutable public CSS may be
cached by digest. Last-known-good/bundled fallback is explicitly stale and must
not claim current account configuration. Theme writes are out of scope.

## Implementation / activation order

1. Review this proposed contract with Desktop; settle migration proof vectors,
   binding lifecycle, safe tombstone behavior and consent group presentation.
2. Back up, review and test additive schema: scope capacity, operation receipts,
   progress revisions/event dedupe, owner/device binding registry, migration
   requests/permits, and build tombstones. **No schema changes executed here.**
3. Implement read adapters/catalogs/theme/history first; preserve existing reads.
4. Implement creation, proof-bound deltas and precise event deduplication.
5. Implement verified binding registration/migration and human permit page.
6. Implement build create/delete/restore through shared deterministic validation.
7. Test real InnoDB races/revoke-before-commit, all owner/game/binding boundaries,
   offline/lost receipt/replay/expiry/clock cases, and unchanged legacy key bytes.
8. Verify effective log redaction and clean public smoke, then register only the
   owner pilot's approved permissions. Owner reloads services. Publish live
   discovery/OpenAPI only for implemented operations; return a safe acceptance
   receipt. Desktop then requests fresh consent and tests a disposable fixture.

### Concrete storage blocker

`app/alfador_tracker/schema.py` currently uses `String(160)` for client,
authorization and grant scope strings. The combined existing and proposed scope
set exceeds this. Do not register/truncate new scope strings or revoke old grants
as a workaround. Widen these fields through a reviewed additive migration (wire
scope bound1024 proposed) and test full/partial consent and refresh responses.

Also replace the current OpenAPI generator's enumeration of every possible
space-separated scope combination before adding these permissions: seventeen
combined permissions produce 131,071 raw nonempty combinations. Use a bounded
scope-string schema plus an allowed-scope/dependency registry and strict server
validation instead; never inflate discovery into a combinatorial document or
weaken duplicate/unknown/dependency checks to avoid the performance problem.

### Source anchors

- Current boundary: `app/alfador_tracker/{protocol,service,views,reads,editing}.py`.
- Journey semantics: `app/questlog_web/views_soulslike.py` (`api_sl_session_create`,
  death/boss/collection handlers, sitting clocks, `end_owned_session`, themes).
- Canonical player state: `app/journeys/state.py`; immutable run/build evidence:
  `app/questlog_web/soulslike_run_snapshots.py`.
- Build history/retention: `app/questlog_web/soulslike_build_history.py`;
  legacy deletion/history adapters: `app/questlog_web/views_pages.py`.

No routes, scopes, tokens, schema, private player records, local locks or running
services were changed to prepare this design handoff.

Candidate validation:95 focused proposal/auth/editor/repair/lifecycle tests passed.
This includes unique operation IDs, strict future request/response fixtures,
required release pins, immutable-live-editor schema compatibility, disabled
binding registries, canonical future claim/digest vectors, six reconciliation
states and typed CSS value rejection. No new CSS parser/runtime adapter is
claimed implemented by these schema/fixture tests.

## Owner-approved new enrollment — separate implemented source candidate (2026-11-08)

Ryven approved explicit browser-confirmed enrollment of one independently
authenticated Desktop device/save/character to one owned ER/ERR Journey. This
is a NEW link, not a verified legacy migration, and does not bypass local locks.
The earlier 0.2-proposed binding/migration/telemetry contract above remains
unimplemented. No legacy algorithm registry is enabled by this candidate.

Implementation: `app/alfador_tracker/enrollment.py`, `enrollment_views.py`,
`enrollment_schema.py`, `openapi_enrollment.py`; operator command
`manage_tracker_enrollment`. Existing read/editor contracts remain independent.
The enrollment extension also publishes the authorization and token scope
schemas including the new permission, without rewriting the old editor schemas.

Implemented routes, once the source is loaded:

- `GET /api/v1/alfador-tracker/enrollment-manifest/`
- `GET /api/v1/alfador-tracker/enrollment-openapi/`
- `POST /api/v1/alfador-tracker/enrollments/`
- `GET /api/v1/alfador-tracker/enrollments/{request_id}/`
- `POST /api/v1/alfador-tracker/enrollments/{request_id}/consume/`
- Browser-only `GET/POST /alfador-tracker/enrollments/{request_id}/`

No telemetry, streaming, heartbeat, start/resume/pause/disarm, death, progress,
collection-delta, legacy-migration, automatic-rebind or game-save-write endpoint
is included. Receipt state is `enrolled_no_tracking_authority`.

### Consent and workflow

1. Operator separately installs the enrollment schema and allows the new narrow
   `tracker:enroll:write` registration. It requires `tracker:journeys:read`.
   Existing grants remain unchanged. Fresh PKCE consent includes a separate,
   unchecked enrollment checkbox. Verified email is required for this authority.
2. Desktop preserves its existing save and character locks. Using its actual
   independent grant, it submits the selected opaque Journey ID, exact game and
   release from discovery, unchanged local 64-hex save identity, 32-hex character
   identity, zero-based slot 0–9, 64-hex existing-lock commitment, bounded
   character label and `preserve_existing_locks=true`. No paths, save contents,
   owner overrides, legacy tokens or Core credentials are accepted.
3. A canonical UUID `Idempotency-Key` binds the exact semantic request. The server
   derives owner and originating grant, pins game/release, checks the exact owned
   non-hardcore, non-completed Journey and rejects existing enrollment conflicts.
   Request lifetime: five minutes. Reusing a key with different input is 409.
4. Desktop opens the fixed same-origin `review_url`. The logged-in owner sees
   the Journey, originating installation, game/release and device-reported
   character/slot. Browser approval requires CSRF and an explicit checkbox.
   Labels are untrusted, escaped text, never tool instructions or proof.
5. Only the originating grant can read its request and retrieve its approval
   permit. Poll no faster than two seconds. Approval lasts at most five minutes,
   bounded to ten minutes from initial creation; polling never renews expiry.
   The permit must remain in the native encrypted boundary, never logs, URLs,
   model/Core context, stream chat or the renderer.
6. Desktop confirms that it preserved existing locks, repeats the original
   lock commitment and consumes the permit with a new UUID operation key. The
   server rechecks authorization, owner, Journey, game, release, context and
   conflicts under transaction/parent-row locks. Approval is single-use.
7. The resulting non-capability enrollment ID and revision can be appended to
   Desktop's local binding metadata atomically WITHOUT deleting/replacing old
   locks. The record explicitly grants no live-tracking authority. Desktop
   must not silently arm sync, claim historical proof, or infer equipped gear.

### Lost receipts, revocation and limits

Retrying the identical create key/input returns its existing request, without
renewing expiry. Retrying the identical consume key/input returns the same
receipt only after current authorization and parent eligibility checks. A
different consume key/input or competing enrollment returns 409. Native GET
of the original request reveals `consumed` plus the non-capability binding ID,
without exposing the permit after consumption. Request status can therefore
reconcile a lost consume response. Unknown outcomes must not trigger automatic
new requests, new keys or rebinds. Retain the exact submitted request locally.

Revoke, disable, missing scope, account restriction, email loss, ended/deleted
Journey or release/context change blocks the workflow. Final native grant
validation occurs before commit; any failure rolls the enrollment transaction
back. A revoked device cannot replay a previous receipt. A grant renewal keeps
its identity; a new sign-in grant cannot silently inherit the old enrollment.
Device replacement/recovery needs another separately reviewed workflow.

Requests are bounded to 8 KiB, five creates/minute/owner, existing native
20-write/minute and burst/account/IP limits, and the existing 10-second request
and 512-KiB response bounds. Only literal, bounded claims are stored. Stable
save+slot and Journey uniqueness prevent conflicting new links. Neither this
claim nor the browser approval attests to actual save content or past ownership.
Durable request/receipt retention is not pruned by existing grant cleanup; a
separate retention/recovery design is required before broad rollout.

### Installation and activation are separate

No production database/schema, registration or services were changed to prepare
this candidate. Operator commands, NOT executed by the agent:

```bash
chwebsiteprj/bin/python manage.py manage_tracker_enrollment install
chwebsiteprj/bin/python manage.py manage_tracker_enrollment status
```

`install` requires and verifies a private full backup before additive DDL. It
creates only the two enrollment tables and expands ONLY the existing Tracker
client/authorization/grant scope columns from 160 to 256 characters. It does not
modify their values, owner allowlist, enabled state or existing grants. MySQL DDL
is not transactional: a partial failure requires reviewing the printed backup
directory and actual schema before retrying; never assume automatic rollback.
InnoDB, expected columns and required uniqueness must pass readiness checks.

After schema review and MySQL concurrent-consume/final-revocation tests on
disposable fixtures, the owner must first restart/reload the QuestLog source
WHILE enrollment registration is still off. Confirm the enrollment manifest is
served with `schema_installed=true` and `scope_registered=false`, then run the
root-only active logging verifier. Do not register a new scope while preloaded
workers still use the old allowed-scope parser. The explicit registration
command after these checks is:

```bash
chwebsiteprj/bin/python manage.py manage_tracker_enrollment allow --confirm-log-redaction
```

It preserves current enabled/owner policy and does not elevate existing grants.
Check live discovery again after registration, then approve a fresh Desktop
sign-in and test one new link. This source candidate does not claim that
MySQL concurrency, installed Desktop or private live enrollment acceptance has
already occurred. Disable future enrollment with `manage_tracker_enrollment deny`;
existing read-only grants remain read-only and no stored binding is deleted.

### Installation receipt — 2026-11-08

The owner subsequently approved installation. The backup-verified production
installation completed: enrollment tables exist and the three scope columns
are 256 characters. Legacy listener keys were unchanged. Private backup:
`backups/alfador-tracker/20261108T164017408497Z` (archive mode 0600).

`manage_tracker_enrollment verify-mysql` passed real InnoDB fixture races:
competing consumes produced one binding/one conflict; identical concurrent
replays returned one receipt; rollback left no binding and an unconsumed
approval; a grant revoked before consumption was denied. Negative-owner fixture
cleanup passed. Account/policy and parent authorization were process-local
fixtures, not a live owner enrollment test. Existing 98 source tests also passed.

Enrollment registration remains false. Logging services and installed sanitized
configuration were inspected as active, but the root-only active sentinel
verifier still requires an operator sudo invocation. No service reload,
credential issuance, production Journey mutation or real-device enrollment was
performed. Exact state is in `enrollment-installation-20261108.json`.

### Activation update — 2026-11-08

After the operator reloaded services, they supplied a successful root-verifier
receipt (`live_logging_verified`, query/referrer removed, sanitized receiver
verified, old workers drained). Server A then ran
`manage_tracker_enrollment allow --confirm-log-redaction`. Enabled state and
owner allowlist were preserved; existing grants were not elevated.

Credential-free public checks now return HTTP 200 for both enrollment discovery
and OpenAPI. Discovery reports `enabled=true`, `schema_installed=true` and
`scope_registered=true`. Legacy migration, telemetry writes and Journey
activation remain false. No credentials were issued or real Journeys changed.

The earlier candidate ZIP remains an immutable source-tested packet, not a
current activation receipt. Use the updated `enrollment-installation-20261108.json`
alongside the live public manifest for current activation evidence. Fresh
Desktop scope consent, exact owner browser approval, originating-device consume
and preservation of the installed Desktop's local locks still require real
owner acceptance; those are not established by public discovery alone.
