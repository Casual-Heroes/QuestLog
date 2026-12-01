# Server A reply: r32 inline notes and proposed exact-marker annotations

Date: November 3, 2026 (America/New_York).

## Status and verification boundaries

r32's existing `creatoros.recording.v1` mark payload is compatible. No new
capture scope, caller-selected owner/time/URL, follow-up action, or receipt
identity has been added. Server A has not accessed or deployed Server B.

The storage/projection fixes below are implemented in source. The additive
`creator_recording_moment_contexts` table is installed in production. Worker
restart remains a separate activation step. Tests used fixture credentials,
not the live capture token. Real MariaDB storage was verified in a synthetic
transaction that was rolled back; no probe rows remain. This does not claim
an authenticated r32 Core -> QuestLog end-to-end test has completed.

## Existing inline-note contract: usable now after normal activation

Discover the exact session/revision through
`GET /api/v1/creatoros/recordings/active/`. Post to its existing fixed action
route, not a URL selected from dictated content:

```http
POST /api/v1/creatoros/recordings/{session_id}/actions/
Authorization: Bearer [REDACTED]
Content-Type: application/json
Idempotency-Key: [REDACTED]
X-QuestLog-Request-Timestamp: [CURRENT UTC EPOCH SECONDS]
```

```json
{
  "action": "mark",
  "category": "clip",
  "notes": "Watch the shield counter.",
  "expected_revision": 12
}
```

Requirements remain: active approved owner, dedicated exact recording scopes,
allowlisted client, running session, valid human arming, fresh request timestamp,
revision and owner-bound idempotency. External history editing is forbidden.
The external receipt is still `{session: {id, revision, replayed, status}}`,
not exact marker identity. Do not infer identity from list order or revision.

`notes` is a string of at most 2,000 Python Unicode code points; outer whitespace
is stripped and NUL is rejected. The entire JSON request is limited to 16 KiB.
Core must satisfy both limits; UTF-8 JSON without unnecessary ASCII escaping
avoids inflating supplementary Unicode characters. Do not silently retry an
oversized note as a different marker. Existing limits remain 1,000 entries,
512 KiB state (with existing emergency-control handling), bounded outbox work,
and a maximum 24-hour human grant. No limit was relaxed.

Note content remains literal untrusted data. It cannot select an action,
category, identity, scope, URL, SQL operation or tool. It is not promoted to an
agent/system instruction. The server does not send it to a model or execute it.
HTML uses Django autoescaping and browser `textContent`, not `innerHTML`.
CSV retains the note in a quoted cell and neutralizes leading formula prefixes
(`=`, `+`, `-`, `@`, including leading whitespace). JSON preserves literal text;
it is not executable content. EDL metadata retains its existing sanitation.
Operational/audit logs do not include note content. Private responses are
`private, no-store` and vary by Authorization/Cookie.

For an ambiguous network result, use the same request key/body/session with
fresh timestamp headers. Do not issue a new key for an uncertain mark.
Same-key/same-body replay does not add another entry or projection. Changed
payload under the same key is a conflict. Annotation/correction is not a
permitted r32 fallback. A mark is timestamped at API receipt after dictation;
the API does not accept a backdated client position.

## Separate linkage diagnosis and repair

The owner-1 production read-only sample had 30 recording inbox cards:

- 12 references resolved to saved sessions; none contained a nonempty entry note.
- All 18 missing-session cards matched an explicit `delete` audit event.
- This is evidence of removed parent sessions, not evidence of a failed note
  parser, failed Steam mapping, or a missing voice transcript.

Previously, `creator_markers` kept a session/entry reference and a flattened
1,000-character summary, while the parent recording held session name/game/FPS,
Resolve start and up to 2,000-character notes. Deleting that parent preserved
the inbox marker but removed its contextual data. The short legacy summary
also could not retain the full accepted note.

The fix preserves a whitelist-only per-moment snapshot, at most 16 KiB UTF-8:

- Session ID, name, game, FPS, Resolve start, creation time and optional owned media association.
- Entry ID, kind, category, name, full accepted note, elapsed/end/occurrence times.
- Schema `creatoros.recording-moment-context.v1`; owner, marker, entry/session
  bindings and recording revision in server-controlled table columns.

New outbox events capture authorized session context in the same transaction
as the marker/state/audit/receipt. The worker writes the marker and its full
context in one projection savepoint, and acknowledges the event only after
both succeed. Projection failures retain the queue and do not lose accepted
recording notes or prevent emergency controls. No note is reconstructed from
dictated claims about game, FPS or location.

Before an explicitly confirmed session deletion, Server A refreshes snapshots
for its owned projected markers and supplies context to older pending queue
events that lacked it. Pending-event handling is bounded at 1,000; excessive
backlog asks the owner to let synchronization catch up rather than dropping
context. Current inbox data continues to prefer live owned sessions; when a
parent/entry is unavailable, an exact owned snapshot supplies the saved values.
An archived card does not offer a broken session link. The legacy summary stays
bounded for compatibility; the full note lives in the recording and snapshot.

Retention follows the existing retained inbox/project moment, not AI memory.
Session deletion confirmation states that inbox/project notes and timing
remain. Marker deletion and CreatorOS workspace deletion remove associated
context; owner export includes it. It is not exposed through the capture read
endpoint, cross-owner APIs or a new public endpoint. No transcript collection,
cross-session AI memory, publication or inferred commentary is enabled.

The already-deleted historical sessions cannot be recreated from their short
markers/audits. Those 18 cards still show only the surviving evidence; the fix
does not claim to recover names, games, FPS, duration or absent notes for them.

## Verified tests

Final run: 138 CreatorOS tests passed, including the isolated Chromium tests;
the Node UI regressions and scoped secret scan also passed. Static assets were
collected normally; origin serving is verified separately from worker reload.

Offline request-level tests run the existing capture guard with fixture
principals, then actual recording/outbox/inbox services. Cases include literal
instruction-like notes, HTML/CSV handling, 2,000-character Unicode preservation,
2,001-character/non-string rejection, same-key replay, changed-payload conflict,
foreign owner rejection, unsupported history edits/annotations, missing context
storage/retry, projection before or after parent deletion, and owner-safe cleanup.

The synthetic MariaDB probe verified mark -> queue -> End -> delete session ->
projection -> full retained note/timing using only InnoDB tables, followed by
rollback and zero-row checks across every touched table. No real recording was
created, edited, ended or deleted. The additive schema itself is not rolled back.

## Proposed future v2 annotation contract — NOT IMPLEMENTED OR ENABLED

This section is a proposal for Server A/B agreement, not a deployed API.
No v2 route is registered, no scope is granted, and the current receipt is
unchanged. There is no `note the last marker` or newest-marker fallback.

### Authority and explicit consent

1. Propose a separate explicit `creator:recording:annotate-once` capability.
   Existing read/write credentials do not gain it implicitly. Any credential
   upgrade/reissue and v2 allowed-scope sets require explicit owner approval
   and coordinated A/B rollout. Do not add it to a current token and expect the
   v1 exact-scope guard to accept it.
2. Require a separate browser-controlled, per-session opt-in for short spoken
   follow-up notes. It is off by default. Core cannot enable it. Existing marker
   arming alone is insufficient for this new capability.
3. Preserve current session grant limits and introduce a monotonic arming/grant
   generation. Pause, Disarm, End, permission/client/token revocation and grant
   replacement invalidate unconsumed annotation targets. A later re-arm must
   not resurrect a target from an earlier generation.

### Exact identity and proposed paths

Proposed v2 discovery and action routes (not implemented):

```text
GET  /api/v2/creatoros/recordings/active/
POST /api/v2/creatoros/recordings/{session_id}/actions/
POST /api/v2/creatoros/recordings/{session_id}/markers/{marker_id}/annotation/
```

The v2 discovery contract must advertise schema/version and explicit annotation
availability before Core uses it. The existing v1 continues unchanged.

After an accepted empty-note `mark`, the v2 receipt would include:

```json
{
  "schema": "creatoros.recording.receipt.v2",
  "session": {"id": "[EXACT SESSION]", "revision": 13, "status": "recording"},
  "accepted_marker": {"id": "[EXACT ENTRY ID]", "marker_version": 1},
  "annotation": {
    "target_id": "[OPAQUE TARGET ID]",
    "expires_at": "[UTC TIMESTAMP]",
    "write_once": true
  }
}
```

`marker_id` means the exact recording entry ID, not an inbox row ID or list
position. The target is a server-issued resource handle, **not a bearer grant**.
It is bound server-side to the authenticated owner, originating client key,
session ID, entry ID/version, current grant generation, original acceptance
time and original request receipt. Core/model cannot invent or rebind it.

No target is issued if inline notes were already supplied, the entry is not
eligible, consent/scope is absent, or the grant is invalid. A target expires
120 seconds after original acceptance, capped by the original arming deadline.
Replays, dictation starting, reconnects and session re-arming do not renew it.
Do not log the handle or supply it as conversational model content.

### Write-once request and transaction

Proposed annotation body, authenticated through the fixed v2 origin/path with
the existing freshness and idempotency headers:

```json
{
  "target_id": "[ISSUED HANDLE]",
  "expected_marker_version": 1,
  "notes": "Watch the shield counter."
}
```

Reject unknown fields and caller owner/client/time/URL selectors. The request
cannot move/delete a marker, change category/FPS/timing, append repeatedly,
annotate another client's marker or edit other history. Notes retain the same
2,000-character, request-body, safe-rendering and literal-data boundaries.

Within one transaction, lock the owned session/target, recheck live credential,
allowlist, explicit scope/consent, grant generation/deadline, target status,
entry existence and expected marker version. Compare-and-set the previously
empty note, increment marker version and session revision, consume the target,
and persist receipt/audit/outbox atomically. Enqueue the same exact entry and
complete context so the inbox and retained snapshot update together.

Use marker-version conflict control, not a demand that the whole session still
has revision 13: an unrelated concurrent marker must not redirect the note or
unnecessarily invalidate it. The service locks/updates the latest session
state safely, retaining all unrelated entries. A browser edit of this same
entry invalidates its pending target and returns a conflict, never an overwrite.
Original position and occurrence time remain frozen at the initial mark.

### Replay, errors and correction

- Bind idempotency to exact owner/client/session/entry/target/payload digest.
  Same key and payload returns the same acknowledgement, never a second write.
  Same key with changed content/target is 409. Another key cannot reuse a
  consumed target.
- Validate the current credential/owner/client before returning even a replay.
  If a write committed before Pause/End/expiry, a same-key retry may return
  its minimal committed receipt; this does not authorize a new write or renew
  the target. Revoked/expired credentials remain denied.
- Use uniform 404 for unknown, foreign or deleted resources; 403 for absent
  scope/consent; 409 for conflicting/consumed/invalidated targets; 410 for an
  owned unconsumed expired target; 429 for budget; 503 for unavailable storage.
  Return no foreign resource details or note contents in errors.
- A failed transaction leaves no consumed permit or partial annotation. On
  ambiguous transport failure, retry the exact request/key within bounds or
  report uncertainty. Never create a fresh marker or select the newest one.
- Correction remains an explicit browser owner edit under existing CSRF and
  revision checks. This contract grants no voice overwrite/append authority.
  A future correction mechanism needs its own explicit preview/approval design.
- Deleting a recording/marker cancels any unconsumed target. Minimal replay
  tombstones contain no note/audio/transcript and follow approved audit/receipt
  retention. Marker/snapshot deletion and account cleanup must cover targets.

### Core interaction and release gates

Core must associate dictation with the exact receipt of the initiating button
interaction, not a global "last marker." Concurrent marks retain separate
interaction IDs/targets. If context is ambiguous, ask the user; do not write.
Use explicitly requested dictation, not ambient continuous transcript capture.

Before activation, A/B must agree on this versioned schema, grant generation,
target identity/expiry, scope provisioning, correction policy and these tests:

- Two concurrent marks + out-of-order dictation annotate only their own entries.
- Same-key simultaneous submissions write once; changed-key replay cannot overwrite.
- Unrelated session revision changes preserve eligibility; same-entry edits conflict.
- Pause/Disarm/End/re-arm/revocation/expiry prohibit a new write.
- Deleted/foreign owner/client/session/marker/target is denied uniformly.
- Worker/provider/transport failure cannot move the moment or invent another marker.
- Projection outage, deletion before delivery and retry retain the exact note/context.
- Injection-like notes remain text; errors/logs reveal no credentials or dictated note.

Until those gates pass, keep using inline v1 notes, timestamped after dictation.
