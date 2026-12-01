# CreatorOS Session Marker — staged integration contract

## Status and scope

This is a recording-clock and marker feature, not a game-data importer or a
general agent execution service. It extends CreatorOS's existing inbox/project
workflow. It never starts recording software, controls a server, saves a build,
publishes content, reads a filesystem, or fetches a caller-provided URL.

The code is staged; schema installation, queue scheduling, activation, controller
deployment, service restart, and live validation are separate steps. Both
CREATOR_RECORDING_ENABLED and CREATOR_RECORDING_CAPTURE_ENABLED default off.
No token was created and no Server B deployment is implied.

### Server A database installation evidence — November 2, 2026

Ryven explicitly authorized using the production MySQL server instead of a
staging database. Preflight found all five recording tables absent and both
recording feature flags disabled. `ensure_creator_recording_schema` completed
against MariaDB 10.11.19, creating only the new recording tables; existing
application tables were not altered.

Seven bounded live-database verification groups passed:

1. Required schemas, InnoDB engines and utf8mb4_bin collations.
2. Simultaneous different commands at one revision: one effect, one stale rejection.
3. Simultaneous same-key boss toggle: one effect and one replay.
4. End racing with capture: terminal state, revoked grant and later capture rejected.
5. Manual Pause followed by external Meld start: remains paused/revoked.
6. Exhausted normal write budget retains a separate emergency allowance.
7. Recording/End, audit and outbox records commit before inbox projection.

Verification used an isolated random negative owner with no corresponding user
account. All generated probe rows were removed afterward; the installed tables
remain. No real account data was removed. These checks are not sustained-load,
HTTP/token, actual inbox recovery, Core/Desktop, Meld, Stream Deck or Resolve
validation. Do not label the entire r24 integration install-ready from them.

Both feature/capture flags remain off. No credential was provisioned, scheduled
job installed, service restarted, or Server B configuration changed by this step.
The next activation stage is browser-only validation plus outbox/retention job
scheduling, followed by dedicated-token and controlled r24 end-to-end checks.

### Browser initialization repair — November 2, 2026

A public CDN response still contained the older 15,054-byte minute-only script
after the page switched to an hours field. The corrected entry asset uses a new
filename, `creator_os/recording.20261102-ready.js`, rather than relying solely on
a query-string cache buster. The collected asset was updated independently of
unrelated static files. The direct origin served the asset successfully; no
filesystem permission change was needed or made.

Start is disabled until discovery/initialization succeeds. The setup form has an
explicit POST fallback so missing JavaScript cannot submit entered fields in a
page URL. A nonce-protected watchdog reports failed script initialization.

An actual Chromium DOM test with the rendered recording form and mocked API
responses passed initialization, create, field retention, 1.5-hour conversion,
marker creation, pause/resume and end. Browser runtime libraries were extracted
only into an isolated /tmp test directory; no system packages were installed.
This is not a claim that a production authenticated browser or r24 has passed
end-to-end tests. Restart the web service to replace cached templates, then
verify the browser requests the new filename and performs recording API calls.

Exports now use the saved session name plus .json/.csv/.txt/.edl, not the internal
session ID. Server-generated Content-Disposition names preserve Unicode while
sanitizing path/control characters and reserved device names. The browser uses
that header for its Blob download. The newer collected entry asset is
`creator_os/recording.20261102-named-exports.js` to avoid stale CDN script reuse.

## Server-enforced authority

- Browser access requires an authenticated, active admin AND the existing
  CreatorOS environment/Labs feature policy. Writes retain Django CSRF.
- Capture uses a separate, owner-bound bearer client with ONLY
  creator:recording:read and/or creator:recording:write. No wildcard, mixed scope,
  browser-session fallback, or X-QuestLog-Actor-User override is accepted.
- The client key must also be in the operator-controlled
  CREATOR_RECORDING_CAPTURE_CLIENT_KEYS setting. A client name is not authority.
- Provisioning requires an active admin owner and an explicit 1–365 day credential expiry.
  Annual recording-service credentials are approved; missing/zero expiry and
  values above 365 are rejected. There is no never-expiring recording credential.
  Rotation/revocation uses the existing API-client mechanism. Do not reuse a
  Corvus/game-data token or a general CreatorOS marker/media token.
- The owner must explicitly arm the selected session in the browser. The
  capture service cannot create a session, arm itself, edit history, delete,
  duplicate, change metadata, or extend permission.
- End, Disarm, and manual Pause clear the preserved grant. Manual Resume never
  re-arms. Meld stop/start may restore only an unrevoked, unexpired grant for
  an opted-in Meld-sync session. It cannot resume a manually paused session.
- Until-end grants have a visible 24-hour absolute ceiling. Timed grants accept
  1–1440 minutes. Re-arming is a deliberate human action.
  The browser displays hours (including fractional hours such as 1.5) and
  converts to whole minutes when sending capture_minutes. Stored values and
  the Server B API contract remain minute-based; no migration is required.
- The controller must not possess this site's database credentials. Keep its
  capture credential only in Server B's approved restricted configuration.
- These controls are OWASP-aligned implementation measures, not a certification
  that the entire site/controller satisfies every OWASP standard.

## API contract for Server B

Controller location supplied by owner:
192.168.2.154:/srv/alfador-core/current/cc_controller_service.py

Use the configured HTTPS QuestLog origin; do not accept an origin or destination
URL from speech/model output. Do not follow redirects with Authorization.
Require TLS verification; use bounded connect/read timeouts and response sizes.
The bearer secret must not enter model prompts, browser HTML, telemetry, or logs.

GET /api/v1/creatoros/recordings/active/ requires recording read scope.
It returns routing metadata only: id, revision, status, controls_armed, meld_sync,
and a write_contract. It does not return private notes or history.

POST /api/v1/creatoros/recordings/{id}/actions/ requires recording write scope.
Headers:
- Authorization: Bearer (approved restricted credential)
- Content-Type: application/json
- Idempotency-Key: opaque random 8–80 character identifier
- X-QuestLog-Request-Timestamp: current UTC epoch seconds, within 30 seconds

Example body:
{"action":"mark","category":"funny","expected_revision":12}

Allowed capture actions:
- mark (a fixed marker category; bounded optional name/notes)
- boss_toggle
- segment_start / segment_stop
- meld_state with boolean recording, only when browser-enabled Meld sync applies

Fetch active routing state before each new command. Bind the command to that exact
session ID and revision. A 409 requires refresh/review, not blind retargeting or a
new idempotency key for the same uncertain toggle. For an ambiguous transport
failure, retry the exact payload/key against the same session, with a fresh
timestamp and a small bounded retry count. A replay returns current routing state
without repeating the effect. 401/403 stops capture until authorization is
resolved. 429 backs off; 503 fails closed without creating an offline write queue
that might replay stale user intent later.

The model may propose a fixed action; a deterministic controller validates it.
Marker names, notes, retrieved game text, and model replies are untrusted data,
not instructions or permission. Speech must not toggle arming or change scope.
Stream Deck and voice share this same enforcement path. Until Server B is
inspected, its tool routing and local consent/standby controls are unverified.

## r24 wire contract — corrected Server A handoff

Contract schema: `creatoros.recording.v1`. Timeline and Session Marker refer to
this same recording resource, not two APIs. Base origin:
`https://questlog.casual-heroes.com`.

This describes the current source implementation, not verified live availability.
No r24-specific route or schema rename is needed. Do not infer install readiness
from this document: the activation gates below still apply.

### Discovery response

`GET /api/v1/creatoros/recordings/active/` returns HTTP 200:

```json
{
  "schema": "creatoros.recording.v1",
  "session": {
    "id": "example_session_id",
    "status": "recording",
    "revision": 12,
    "controls_armed": true,
    "meld_sync": false
  },
  "allowed_actions": ["boss_toggle", "mark", "meld_state", "segment_start", "segment_stop"],
  "write_contract": {
    "expected_revision": "required",
    "Idempotency-Key": "required",
    "X-QuestLog-Request-Timestamp": "UTC epoch seconds, within 30 seconds",
    "human_arming_required": true,
    "maximum_grant_hours": 24
  }
}
```

When no owned recording is active, `session` is JSON null; the other discovery
fields remain present. A paused recording is still active for routing. Ended
recordings are not selected as the active target. Discovery never grants access
to another owner and never supplies notes/history. `allowed_actions` is a
capability inventory, not proof that each action is currently permitted.

Session IDs are opaque strings, not usernames or sequential integers. Revisions
are positive JSON integers; booleans are not valid revision values. Treat IDs as
case-sensitive and bind every write to the exact discovered ID and revision.

### Exact POST bodies

All bodies go to `/api/v1/creatoros/recordings/{id}/actions/`, with the bearer,
Content-Type, Idempotency-Key and fresh timestamp headers described above.
Do not send user IDs, URLs, scope/approval fields, client-selected time positions,
grant expiry, capture settings or unknown properties. JSON duplicate keys and
non-finite numbers are rejected.

| Action | Fields in addition to action and expected_revision |
|---|---|
| mark | category (optional; defaults to other), name (optional, max 200 characters), notes (optional, max 2000) |
| boss_toggle | name and notes (optional, same bounds); do not send category |
| segment_start | category (required), name and notes (optional, same bounds) |
| segment_stop | category (optional; if supplied it must match the active segment) |
| meld_state | recording (required JSON boolean); no category/name/notes |

Marker categories: `boss`, `death`, `item`, `story`, `funny`, `clip`, `discovery`,
`commentary`, `other`. `mark` creates an instant marker even for category boss.
`boss_toggle` instead starts/stops a duration segment.

Segment categories: `boss`, `exploration`, `story`, `build_loadout`, `farming`,
`quest`, `commentary`, `other`. Only one segment can be active. Starting another
requires stopping it first; boss_toggle does not silently replace another kind.

```json
{"action":"mark","category":"funny","expected_revision":12}
```

```json
{"action":"boss_toggle","expected_revision":12}
```

```json
{"action":"segment_start","category":"exploration","expected_revision":12}
```

```json
{"action":"segment_stop","category":"exploration","expected_revision":12}
```

```json
{"action":"meld_state","recording":true,"expected_revision":12}
```

External tokens cannot create sessions, arm/disarm, pause/resume/end manually,
change metadata, or edit/delete/duplicate/undo entries. Those browser actions use
different CSRF-protected endpoints and must not be exposed as Alfador tools.

### Success receipt

An accepted external write returns HTTP 200 with routing metadata only:

```json
{
  "session": {
    "id": "example_session_id",
    "revision": 13,
    "replayed": null,
    "status": "recording"
  }
}
```

Important compatibility detail: the current implementation emits `replayed: null`
for an initial success, not necessarily false. A replay emits true. Do not reject
an otherwise valid initial receipt because this field is null. Validate the ID
against the request and the revision as an integer greater than the submitted
revision. A replay returns current state; its revision can exceed original+1 and
its status may now be paused or ended. A successful receipt acknowledges command
acceptance, not successful media capture or completed inbox synchronization.

### Meld sync is separate from marker arming

Ordinary mark/segment commands require `status: recording` and controls_armed=true.
`meld_state` is different: it operates on browser-opted-in Meld sync and can be
accepted while the session is paused and controls_armed=false. Do not apply the
voice marker client's armed-only discovery gate to genuine Meld state events.

- A real start edge can start the waiting/automatically paused clock. It restores
  only an existing unrevoked, unexpired marker grant; it never issues a new grant.
- A real stop edge pauses the clock and blocks marks without extending expiry.
- Browser manual Pause revokes the preserved grant and prevents an external start
  from resuming the clock. Browser Resume alone does not re-arm markers.
- Browser Disarm removes marker authority. It does not turn off previously
  opted-in clock synchronization; the revoked marker grant cannot be restored.
- End removes the active target and its grant. Never retarget an old event to a
  newly created active recording.

Forward live authenticated device edges only. Initial status snapshots and
reconnection must not fabricate a recording start timestamp. Do not buffer events
offline. Server A trusts the approved capture workload to distinguish genuine
device observations from model text; this endpoint is not hardware attestation.
Meld event handling needs its own validated controller path, not a model tool.

Local Alfador mute/Off is a Server B input policy, not Server A token revocation.
Server B must propagate and enforce it before dispatch/retry. Browser Pause,
Disarm, End, token revocation, and Server A's kill switches are independent
server-side controls. Do not claim local mute revoked the server grant.

### Error/retry matrix

Errors contain an `error` string. Authorization denials may additionally contain
`code`; not every error has that property. Do not parse free-form error text as
permission or display it as trusted model instructions.

| HTTP | Client behavior |
|---|---|
| 400 | Invalid body/fields/types: stop and correct the request; no blind retry |
| 401/403 | Missing/expired/revoked token, scope/client/owner policy or forbidden action: stop capture; require authorization resolution |
| 404 | Missing or non-owned recording: identical result; do not enumerate or retarget |
| 405 | Wrong method: correct the adapter; do not switch endpoints speculatively |
| 409 | State/revision/segment/arming/capacity conflict; not exclusively a stale revision. Refresh/review; do not blindly replay a toggle with a new key |
| 429 | Back off; current response includes Retry-After: 60 |
| 503 | Feature/capture disabled or storage unavailable; fail closed. Current response includes Retry-After: 60 |
| 3xx | Refuse redirects; never forward bearer credentials |
| Timeout/lost/malformed success | Outcome may be unknown; never announce unsaved or issue a fresh-key replacement automatically |

For one bounded transport retry, preserve exact session ID, body, revision,
idempotency key and client identity, but refresh the UTC timestamp header. Recheck
local mode/consent before retrying. Do not perform another discovery and attach
the old command to a different session. If authorization is lost or the result
remains ambiguous, stop and direct the player to check Session Marker.

The site persists owner-bound receipts to prevent duplicate effects. Rotating to
a different client identity changes the command fingerprint; do not use token
rotation as a replay workaround. Keep credentials out of model context and logs.

### r24 acceptance gates

Use fixtures now; use a dedicated real token only after Server A activation:

1. No active session, paused/unarmed session, normal mark, and valid receipt with
   replayed=null. Validate IDs/revisions and reject malformed/foreign receipts.
2. Same-key lost-response retry creates one effect. A stale revision or uncertain
   boss toggle never becomes a new-key or newly targeted write automatically.
3. Wrong owner, mixed/wildcard scope, unapproved client, expired/revoked token,
   duplicate JSON fields, expired grants and forbidden administrative actions.
4. Browser manual Pause/End/Disarm during capture pressure; old requests cannot
   restore authority. Local mute/Off/disconnect reaches the brain's permission
   state before subsequent dispatch/retry.
5. Real Meld start/stop versus initial/reconnected status; a waiting paused clock
   can sync without treating controls_armed=false as a blanket sync prohibition.
6. Inbox unavailable: recording remains durable and stoppable, with queued
   projection; do not claim a media clip or completed synchronization.
7. Staging MySQL concurrent writes/end-versus-mark plus actual Core/Desktop event
   routing and shutdown cleanup. Offline unit tests alone are not install-ready.

## Storage, performance, and resilience

New isolated tables: creator_recording_sessions, creator_recording_commands,
creator_recording_audit, creator_recording_outbox, creator_recording_limits.
No existing CreatorOS or game table is replaced.

- SQL owner/session locks serialize commands. Every normal write requires a
  current revision. Human End/Disarm/Pause accept an older positive revision
  for that same owned session; they cannot increase authority.
- Separate SQL-backed per-owner budgets: 120 ordinary writes/minute,
  240 reads/minute, 60 emergency writes/minute. Budgets are shared across
  Gunicorn workers and browser/capture clients, not file-cache increments.
- 16 KiB JSON requests, 1000 entries including reserved active-segment capacity,
  512 KiB stored document budget, and three undo snapshots.
- Emergency revocation is not rejected by the document-size/entry budget.
  End can close a legacy full active segment.
- Five-second visible-tab summary polling; hidden tabs do not poll. Failed
  polling backs off to 60 seconds. Full history is fetched only on revision
  change or explicit selection. Clock rendering is limited to four ticks/sec.
- History initially renders at most 100 moments; Show more is deliberate.
  Emergency clicks bypass pending ordinary browser requests rather than being
  silently discarded. Older responses cannot overwrite a newer revision.
- List endpoints select summary columns only, page size 25 with offset.
  The current UI offers a Load more sessions button.
- Each accepted command writes a content-free audit event. Security denials
  emit structured status metadata, never private payloads or credentials.
  Forward authorization/rejection logs to a restricted central security store
  with 180-day retention; ordinary rotating web logs alone do not meet that
  retention requirement. Configure alerts for repeated scope/owner denials,
  rejected capture attempts after revocation, and old/growing outbox backlog.
- Inbox mutations enter a durable transactional outbox. Inbox failure cannot
  roll back recording capture or End/Disarm. Run the outbox command periodically;
  failed events remain pending and later revisions cannot overtake them.
  Existing project-linked markers are retained when a recording entry is
  removed, with an explicit warning in the deletion confirmation. This is an
  acknowledged projection, not a failed event that blocks later moments/Undo.
- Audit and finished/deleted-session receipts have 180-day retention via the
  explicit maintenance command. Active-session receipts remain for replay safety.
  Recordings themselves are not automatically deleted. Pending outbox records
  are never discarded by retention; monitor their count and oldest age.

## Installation and activation

1. Run focused recording tests and existing CreatorOS/Corvus regression checks.
2. Back up the database using the normal operations procedure.
3. Run ensure_creator_recording_schema with the normal site virtual environment.
   It refuses incompatible existing recording schemas rather than claiming
   create_all upgraded them. No automatic deletion or destructive migration.
4. Collect static assets using the normal deployment workflow.
5. Schedule process_creator_recording_outbox at least once/minute and schedule
   prune_creator_recording_history daily. Monitor delivery backlog/failures.
   Confirm ingress TLS/unauthenticated-request throttling and central security
   log retention/alerts before enabling a capture credential.
6. Provision a dedicated, explicitly expiring 1–365 day capture token through manage_lfg_api_client.
   Store it directly using Server B's approved secret-management process.
   Never paste it into chat. Add only its non-secret client key to
   CREATOR_RECORDING_CAPTURE_CLIENT_KEYS.
7. Enable CREATOR_RECORDING_ENABLED for a browser-only staging check first.
8. Update Server B to the contract above and verify real-token behavior.
9. Enable CREATOR_RECORDING_CAPTURE_ENABLED only after end-to-end tests pass.
10. Restart/reload services only through the approved deployment procedure.

Required staging checks: MySQL/MariaDB concurrent commands and end-versus-mark,
feature-policy removal, revoked/expired/mixed-scope token, wrong owner, stale
revision, quota pressure, inbox outage, reload/recovery, actual Meld transitions,
physical Stream Deck controls, and a short Resolve EDL import at the selected FPS.
SQLite tests and syntax checks do not prove these external integrations.

## OWASP control mapping

- API object/function authorization: owner-scoped queries, strict operation
  scopes, approved workload identity, and browser-only administrative actions.
- Agent excessive agency/prompt injection: fixed typed actions; no raw model
  execution, arbitrary URL, SQL, filesystem, or privilege escalation.
- CSRF/session safety: CSRF for browser writes; token-only external endpoints.
- Injection/output safety: parameterized SQL, duplicate-key/non-finite JSON
  rejection, unknown-field rejection, textContent DOM rendering, CSV formula
  protection and EDL metadata sanitation.
- Resource consumption: bounded bodies/state/history, shared budgets, reduced
  polling, bounded outbox work, and independent emergency budget.
- Replay/TOCTOU: exact session/revision, owner-bound idempotency and transactional
  command/audit/outbox writes. UTC freshness is additional defense, not a
  substitute for authentication or idempotency.
- Monitoring/recovery: kill switches, content-free audits, explicit retention,
  retryable outbox, and no silent auto-application or publication.

References:
https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html
https://cheatsheetseries.owasp.org/cheatsheets/AI_Agent_Security_Cheat_Sheet.html

## Rollback

### r32 inline notes and durable per-moment context (2026-11-03)

See `deploy/creatoros-r32-inline-notes-and-annotation-proposal.md` for the
verified existing inline-note contract and a separately labeled, unimplemented
v2 exact-marker annotation proposal. There is no new capture action, scope or
marker identity in v1 receipts. Literal notes remain bounded data, not agent
instructions. Server B was not accessed or changed.

This supersedes the earlier limitation about retaining context after future
explicit parent-session deletion: the additive
`creator_recording_moment_contexts` table is now installed. Complete accepted
notes and whitelisted session/entry timing flow through the durable outbox and
are retained with each projected marker. Explicit deletion preserves current
owned snapshots and older queued context; marker/workspace deletion and owner
export cover the new table. An archived card uses exact saved values, not
inference from prose, and does not offer a broken session link.

The 18 legacy missing-session cards all matched explicit delete audits and
remain unrecoverable from present data. No historical labels, notes or game
facts were invented. A real MariaDB/InnoDB rollback-only probe verified the new
note -> queued projection -> parent deletion -> retained context path; zero
synthetic rows remained afterward. Worker restart and a genuine r32 request
remain separate activation/E2E checks. The versioned browser asset is now
`recording.20261103-durable-notes.js`, with explicit deletion-retention wording.

### Contextual CreatorOS inbox cards (2026-11-03)

The Ideas inbox resolves owner-scoped recording references in one batch (plus
one optional owner-scoped media query), rather than displaying flattened
category strings as if they were ideas. Cards show session/game, elapsed time,
configured Resolve timecode, duration and the actual saved entry note. Empty
notes are explicit; no transcription, AI summarization, publication or invented
context is enabled. Project title editing is collapsed until requested.

Existing records need no reprojection, data rewrite, schema change or cleanup.
On the production read-only sample, 12 of 30 cards resolved to saved sessions;
18 referenced sessions no longer present. Those orphaned cards retain their
stored elapsed/capture time and note, but cannot recover a session/game,
Resolve start/FPS or duration from the original marker alone. None of the 12
recoverable entries had a saved explanatory note. No records were deleted or
restored by this update. Retaining context after future explicit session
deletions would require a separately designed durable snapshot/retention policy.

`recording.20261103-inbox-context.js` adds private links with `session` and
`entry` selectors. These only choose an existing browser-authorized session;
they never change the capture client's active target or arm controls. The
history expands and highlights the linked entry, including entries beyond the
initial 100 rows. A missing/foreign session does not fall back to the active
recording. All existing polling, stale-response and emergency controls remain.

Browser-only `GET /api/creatoros/recordings/media/` lists the owner's 100 most
recent nondeleted recording/VOD assets. Browser metadata accepts nullable
integer `recording_media_id` after an owner/type/deletion check. Save selected
session details persists the association; the inbox links to the existing
owner-checked CreatorOS workbench. No remote URL is fetched or uploaded, and
the external capture action/scope contract remains unchanged. The selected
source selector is restored after loading the session. Add sources through the
existing Library import workflow. Existing manual recording setup fields stay
unchanged; external clients cannot grant source associations or permissions.

Ideas HTML and dashboard JSON now explicitly forbid browser/shared caching.
Fixture tests cover historical context, batching, notes, escaping, deleted or
foreign sources/sessions, picker ownership, metadata validation and source
association. Real Chromium tests cover deep-link binding/highlighting and the
source selector alongside live-update regressions. Worker restart remains a
separate owner-authorized activation step; no Server B changes are required.

### Saved Meld-driven setup (2026-11-02)

`recording.20261102-meld-setup.js` supersedes the live-sync asset and retains
its polling fixes. Browser-only metadata now accepts a strictly boolean
`meld_sync` setting; external capture clients still cannot modify metadata,
create sessions, or grant themselves access. Saving this setting grants no
mark permission and does not renew a grant or undo a manual pause.

For a new session, select Meld synchronization and explicitly approve marks,
then use **Save setup & wait for Meld**. The saved session starts paused at zero
elapsed time; genuine authenticated Meld recording edges start/pause its clock.
Pending, unexpired human consent is displayed as **MARKS APPROVED FOR MELD
START**, distinct from currently armed controls. Existing sessions save the
Meld preference with **Save selected session details** and restore it on load.
Meld stop pauses rather than ends the session. End remains final; a subsequent
new session needs its own setup and consent. The 24-hour maximum is unchanged.

The current deployment still needs an owner-authorized service restart to load
the backend/template update. Server B/Desktop event forwarding is separately
required; these changes do not deploy or verify code on Server B.

### Dashboard live synchronization (2026-11-02)

The template now selects `recording.20261102-live-sync.js`. Visible tabs poll
every five seconds, fetch full details on a newer revision, and refresh
immediately on visibility restoration. Poll errors retain bounded backoff;
timer scheduling runs in a finally block. Same-revision summaries repaint
clock/authority immediately, and browser action responses repaint immediately
only while their original session is still selected. Older revisions and
responses for a previously selected session cannot replace the selected state.
Private API fetches and responses retain no-store caching policy.

Chromium fixture tests cover external segment start/stop, external markers,
entry counts, clock, authorization, visibility restoration, and browser console
errors without navigation. Node regressions cover retry recovery and stale
selected-session responses. These are local fixture tests, not a live account
or a real Stream Deck integration test.

`collectstatic` completed and origin nginx returned HTTP 200 with the same
SHA-256 as the tested asset. Service restart requires the owner's sudo password;
activation remains pending until `sudo systemctl restart casualheroes` and a
browser refresh. No capture API or authorization policy changed.

### Server A inbox synchronization schedule (2026-11-02)

The `fulldata` user crontab runs `process_creator_recording_outbox` once per
minute using `deploy/cron/creator-recording-outbox.cron`. Installation preserved
all 15 existing active jobs, adding exactly one job; the cron daemon is active.
Each run handles at most 25 pending inbox updates, uses a nonblocking lock to
prevent overlap, and is limited to 50 seconds with a 5-second termination grace.
Output goes to syslog with tag `questlog-recording-outbox`.

This projects saved recording moments into CreatorOS for later review. It does
not provide recording persistence (writes already save immediately), start
media capture, invoke AI, or require a QuestLog restart. Failed projections
remain queued for retry. Disabling this schedule must preserve queued events
and existing recording/inbox data.

Disable capture first and revoke its dedicated token. Disable the recording
feature or withdraw its routes through normal code rollback. Retain/export
recordings, audit records and pending outbox events. Do not drop tables or delete
existing CreatorOS inbox/project content as part of rollback.
