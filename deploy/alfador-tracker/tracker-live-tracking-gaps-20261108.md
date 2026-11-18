# Server A — live tracking capability evidence and remaining gaps

Date: 2026-11-08. This reports implemented boundaries; it does not activate sync.

## Public live recheck

Credential-free HTTPS requests made during this task returned:

| Capability | HTTP | Actual evidence |
| --- | --- | --- |
| `/api/v1/alfador-tracker/status-manifest/` | 200 | enabled; journey-read registered; writes=false; polling minimum 30 seconds; rate eligibility one played second |
| `/api/v1/alfador-tracker/binding-manifest/` | 404 | No implemented independent binding discovery |
| `/api/v1/alfador-tracker/journey-manifest/` | 200 | enabled; lifecycle registered; actions end/reopen only; create_delete_progress_or_binding_writes=false |

The new overall Deaths/Boss scalar is source-tested in status OpenAPI 1.1.0.
The rechecked live status descriptor does NOT yet advertise 1.1.0 or the scalar.
No service reload/restart was performed here. Existing authenticated Desktop/UI
acceptance is reported by the Desktop handoff; Server A did not independently
read a player's private Journey or run a production telemetry write this turn.

## Implemented contract versus missing end-to-end authority

| Requested operation | Independent Server A state | Supported workflow now |
| --- | --- | --- |
| Status, timings, rates, Fury, retained death and collection reads | Implemented/live discovery; owner-bound journey-read scope | Use the status contract and revision-bound pages |
| Manual Journey End/Reopen | Implemented/live discovery; separate actual lifecycle consent | User explicitly ends/reopens an owned eligible Journey through the published lifecycle contract; reopening does not activate tracking |
| Exact device/save/slot/character binding | Not implemented | Continue local-only tracking; selecting/reading a Journey is not binding proof |
| Verified legacy save-binding migration | Not implemented; missing approved verifiable historical evidence | Preserve existing local locks. No name matching, digest relabeling, automatic relinking or credential fallback |
| Independent start/resume/pause/disarm | Not implemented | Remain local-only for these operations; no undocumented alternate API |
| Liveness/game-running input | Not implemented for this client | Read server state, but do not claim this device supplies it |
| Death/respawn sync and durable event deduplication | Not implemented | Keep observations local; do not upload under journey-read |
| Encounter focus, defeat/reversal sync | Not implemented | Read existing site progress; independent telemetry does not change it |
| Collection deltas/provenance writes | Not implemented | Keep local observations local; read ownership as true/false/unknown, never as equipped gear |
| Binding/sync operation receipts, offline queue reconciliation | Proposed only | Do not enable telemetry writes or promise exactly-once delivery |

Manual website actions remain available under the user's normal browser login,
but website cookies must never be reused as a native sync credential. Local-only
tracking and authorized independent browsing can coexist without establishing a
new binding. There is no independent sync replacement endpoint available today.

## Why these are not an activation switch

Source routes and allowed scopes contain no binding/death/progress/collection
mutation implementation. The separate expansion design is explicitly
`0.2.0-proposed`, not a deployed contract. Its current design tests require future
operations to remain unimplemented and proposed scopes unregistered.

The preserved evidence review found no server-held save/slot/character proof in
the reviewed Journey/resource/device-grant fields. A self-consistent locally
generated lock claim is not proof of historical association. Initial enrollment
and recovery/migration need an explicit reviewed workflow and durable evidence.

The proposed combined scopes also exceed the current 160-character scope bound;
that storage/protocol change requires deliberate implementation and testing,
not implicit registration. Sync additionally needs durable binding identity,
progress revisions, idempotent event receipts, consent/revocation checks at
commit, rate/batch limits and atomicity/concurrency acceptance. None can be
substituted by the read-only status fingerprint.

## Acceptance evidence shipped in this packet

- Exact new status OpenAPI and JSON Schemas; synthetic responses only.
- Disposable authentication, lifecycle, status and proposed-boundary tests.
- Overall scalar vectors: zero denominator, unknown numerator, zero deaths,
  rounding, duplicate/ambiguous clear identities, reversal and imported totals.
- Ownership isolation, no legacy credential fallback, read-only projection,
  revision-bound pages and revoke-during-read response suppression.

There are no implemented binding/sync acceptance vectors to return. Publishing
proposed fixtures as live would misrepresent the remaining work. This packet
does not claim MySQL concurrent sync, lost-response replay, offline telemetry or
owner production write acceptance. The next implementation is the reviewed
binding/enrollment boundary, followed by sitting/liveness and event sync; those
remain a separate release from this status-read addition.
