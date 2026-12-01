# Server A: reconnect and continue tracking, one grant

Date: 2026-11-10. Source implementation tested; owner reload/live acceptance pending.

## Correction

The read-plus-recovery-only flow is still supported for recovery without gameplay.
It is **not** the continuation path for a full Tracker. Normal sign-in continues
to strip recovery from mixed requests. Do not change that behavior or add a
second ordinary sign-in after a transfer.

The new explicit contextual path requests recovery and desired tracking scopes
in the **same** new PKCE authorization. Browser choices approve only requested
permissions. Exact Journey recovery transfers the link to that same grant;
tracking remains disarmed. Resume uses that grant, without another login.

## Exact discovery and authorization

Public discovery after reload:

`GET /api/v1/alfador-tracker/gameplay/recovery-authorization-manifest/`

Schema: `questlog.tracker-recovery-authorization-manifest.v1`, contract 1.0.0.
The enrollment OpenAPI advertises its URL under
`x-recovery-authorization-discovery` and includes the exact response schema.
The existing authorization endpoint is unchanged:

`GET /alfador-tracker/authorize/`

Additional optional initial **query** parameter:

`authorization_purpose=recover_tracking`

Default is `connect`. Only request `recover_tracking` when the owner explicitly
starts reconnection. Existing PKCE S256/state, exact callback, registered client,
truthful version/protocol and grant-exchange behavior remain unchanged.

Required requested scopes for this purpose:

- `tracker:journeys:read`
- `tracker:recover`
- `tracker:timing`

Also request the tracking capabilities actually desired: `tracker:deaths`,
`tracker:progress`, `tracker:collections`; their timing/read dependencies remain.
Basic profile/build reads and optional existing build editing/End-Reopen may be
requested if Desktop needs them, with their usual separate choices/dependencies.
Do **not** request `tracker:enroll:write` in this flow: recovering an existing
link is not creating a new character link. No new scope/client/audience.

The purpose is authenticated-encrypted in the existing authorization record,
bound to its request ID, client, scope digest and OAuth state hash. Consent
POST cannot supply or replace it. Changing the scope field, copying a different
request's envelope or adding a hidden purpose does not elevate the request.
Pending pre-upgrade requests retain normal `connect` behavior. Callback state
is the original OAuth state, never this internal envelope.

## Browser choices and partial consent

Consent stays `tracker-connect-v3`. This special screen reads **Reconnect and
continue tracking**, with contextual reconnection and Journey tracking choices.
Both are initially unchecked; build editing and management remain optional.
Native Desktop must not submit or synthesize browser consent fields.

If Journey tracking/timing is not approved, **no recovery permission is granted
for this purpose**. If reconnection is not approved, no recovery permission is
granted. Remaining permitted reads/selected features may still be granted; do
not begin a transfer unless the actual exchanged token scope includes at least
Journey read, recovery and timing. Missing optional death/progress/collection
permissions mean those features remain unavailable, not implicitly approved.

Neither old grants nor a recovery-only grant receive an automatic upgrade.
Only a newly requested, human-approved authorization can issue this combined
grant. Do not silently reuse an unrelated older gameplay credential.

## Desktop sequence

1. Owner explicitly starts reconnection. Start the contextual external-browser
   authorization above, generating fresh PKCE/state through the existing flow.
2. Exchange the one-use code once; reconcile lost/failed responses according to
   the existing contract. Check **actual granted scopes**, not requested scopes.
3. Using this new grant, read the existing recovery-info route and verify the
   exact local save/character/slot/lock commitments. Keep all local save guards.
4. Begin recovery through the existing recovery route. Owner separately reviews
   and approves the exact Journey in the browser.
5. Consume that exact one-use approval using the same new originating grant.
   The existing receipt is unchanged: `state=disarmed`, `tracking_activated=false`,
   preserved locks. No new enrollment or historical migration claim.
6. With the **same access/refresh grant**, GET the current gameplay state and
   retain its binding revision and progress revision.
7. Explicitly POST gameplay control `action=resume`, with exact returned context
   and a new UUID idempotency key. Do not auto-start merely because recovery
   completed. The timer remains held until valid liveness.
8. Heartbeat using the new epoch/sequence; send only separately authorized
   gameplay events and subscribe using existing streaming discovery.

Do not initiate another sign-in between steps 5 and 7. Expiry renews the same
grant via its existing refresh flow; it does not transfer enrollment again.
On denial/revocation, owner or binding change, unknown release, stale revision
or lost receipt, retain local state and follow exact error/reconciliation rules.
No blind retries, automatic migration, save writes or credential fallback.

## Tests and operational state

New synthetic integration exercises the real authorization browser view, PKCE
exchange, exact recovery review/consume, explicit resume, heartbeat and death
event on one grant, with no additional grant issuance. Tests cover partial
consent, ordinary mixed sign-in, invalid purposes/dependencies, forbidden new
enrollment, copied context, POST tampering, one-use code replay and legacy state.
Existing owner/device/revocation/replay/concurrency suites remain in force.

The flow test exposed an integer/boolean mismatch in optimistic revision hashes.
`is_paused` is now canonicalized so a heartbeat receipt works directly on the
next event without a spurious 409. This requires the API and stream workers to
load the same new code.

No DB migration, token issuance, permission registration/elevation, nginx change
or Server B change is needed. No capabilities were disabled by this patch.
The owner loads source changes with:

```bash
sudo systemctl restart casualheroes questlog-tracker-stream.service
```

Then verify discovery/OpenAPI 200 and enabled readiness, and test the new flow
from Desktop. Real account/save and game-event-to-Desktop acceptance remain
separate from synthetic tests. AI authorization/observation sharing is unchanged.
