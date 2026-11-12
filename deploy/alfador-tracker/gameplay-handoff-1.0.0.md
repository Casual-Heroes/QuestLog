# Server A: independent Tracker gameplay 1.0.0

## Actual state — 2026-11-08

Source implemented; additive MySQL schema installed **disabled**, following a
verified private full backup. Existing account enablement, owner allowlist,
grants, legacy keys, player Journeys and builds are unchanged.

Real InnoDB fixture tests passed: one start/one revision conflict; repeated
death delivery produces one death/history row and the same receipt; final
authorization failure rolls back; revoked grants fail; competing approved
recoveries produce one transfer/one conflict, disarm and preserve exact locks.
Fixtures use a synthetic negative owner and isolated parent tables, not players.

**Not live yet:** gameplay scope registration, stream service/routing, recovery
and Desktop gameplay integration. Real event-to-Desktop latency is unmeasured.
Source tests are not production acceptance. Discovery must gate each feature.

## Discovery and authority

- `GET /api/v1/alfador-tracker/gameplay/manifest/`
- `GET /api/v1/alfador-tracker/gameplay/openapi/`

Additive contract alongside independent OpenAPI 1.3.0. Same independent client,
audience, PKCE, native Bearer, truthful `X-App-Version` and protocol 1. No Core,
listener credential, cookie or owner override. Old grants are never elevated.

| Scope | Separate unchecked consent |
|---|---|
| tracker:journeys:read | Owned state/items/update reads |
| tracker:timing | Start/resume/pause/disarm and game-running heartbeat |
| tracker:deaths | Online deduplicated death observations |
| tracker:progress | Encounter focus and supported boss clear/reversal |
| tracker:collections | Existing Journey collect/uncollect ownership rows |
| tracker:recover | Request recovery; separate browser transfer approval still required |

Timing requires Journey read; event scopes additionally require timing. End
requires the existing Journey lifecycle scope. Enrollment/read grants no
gameplay authority. Only actual granted scopes authorize operations.

Existing enrollment belongs to its original grant. A fresh gameplay sign-in
needs explicit recovery of that link; do not silently transfer by names or
delete/recreate old links. Verified legacy migration is still unsupported.

## Gameplay workflow and exact requests

1. Fresh explicit scope consent; verify/recover exact existing enrollment.
2. GET `gameplay/journeys/{journey_id}/state/`.
3. POST `.../control/`: exact game/release/binding_id/binding_revision,
   expected_revision from state, action start/resume/pause/disarm/end, UUID
   Idempotency-Key. Read/status calls never activate a Journey.
4. POST `.../heartbeat/` every two seconds: exact binding context, returned
   epoch, strictly increasing sequence, boolean game_running. No client clock.
5. POST `.../events/`: same context plus expected_revision and 1–50 events,
   maximum 16,384 bytes, separate UUID idempotency key. Invalid batch rolls back.

Every event has UUID event_id, kind and observed_at. Additional exact fields:

| kind | Fields |
|---|---|
| death | boss_key, nullable; must equal current focus |
| encounter | exact boss_key, nullable to clear |
| boss | exact boss_key, defeated boolean |
| collection | opaque item_id from this Journey, collected boolean |

Only ER/ERR supported releases. Competitive/hardcore Journeys fail eligibility.
No absolute counter import/reset, deletes, score/XP/rank change, arbitrary new
collection row, game-save write or automatic offline replay. Ownership never
means equipped/planned gear. Missing is unknown, not false. Native boss reversal
preserves history/replays native Fury; legacy clears/external Fury require
review instead of guessing. Totals never fabricate death events.

Online observations: at most 30 seconds old/five seconds future; one death per
batch, eight-second server death cooldown. Control 20/min, heartbeat 40/min,
event batches 20/min; shared native limits remain. Lost response: GET
`.../operations/{UUID}/`, no blind retry/merge or replacement event UUID.
Exact receipt replay is bounded to 24 hours and current authority.

## Server timing, updates and recovery

Actual-play clocks integrate only while running AND game-running. Six-second
heartbeat lease; stop at expiry. Explicit resume after 300 seconds starts a new
sitting/life; shorter pauses preserve it. Paused/disarmed never auto-resumes.
Run duration means lifetime actual play. Rates use their own session/Journey
played time, available after the first positive second, null at zero/unknown.

GET `gameplay/stream/{journey_id}/` is a dedicated async native SSE service,
not a long request on the website's synchronous Gunicorn workers. Header-based
fetch stream only; no query tokens/cookies. snapshot/resync/revision/tick frames
replace authoritative state. Last-Event-ID is a revision hint, not event replay.
`changes` contains only the latest batch; historical reads use existing status
pages. Use timer_command, not state=running alone. On expiry/revoke/disconnect,
mark stale, stop presenting old clocks as live, serialize refresh and resnapshot
with bounded reconnect. Do not silently retry pending writes.

Provider interval 0.5 seconds after completion; tick target one second is not a
measured SLA. One coalesced pending frame, 128KiB/frame, 32 total/two per owner,
four provider calls, 0.4s provider deadline, 3s slow-writer timeout. These are
safety ceilings, not proven concurrent-user capacity. Overload fails closed.
Stream reads capped 300/min/grant; sampled audits omit private frame contents.

Over 1,000 collection rows require revision-bound pages, max 50; restart on 409.
Never turn missing pages into uncollected items. Caps: 20,000 collections,
1,000 boss/death-summary groups, 100,000 native events per binding. Ledger has
no automatic pruning; capacity/retention changes require separate review.

Legacy controls return 409 while native tracking is running/paused; disarm
before switching. Both serialize on the owned parent. Legacy and independent
status reads use native lease/clocks while armed.

Recovery routes are under manifest.recovery, exact schemas in gameplay OpenAPI.
Requires fresh recovery+Journey-read consent, exact save/slot/character/lock
commitments, owner browser sign-in, CSRF and explicit separate checkbox.
Pending five minutes, approval five minutes, absolute ten minutes. One-use
permit only to originating authenticated grant. Transfer updates grant/revision,
preserves original identity/history, accrues valid old lease, disarms/resets
epochs. Old-device writes recheck binding after acquiring the parent lock.
Recovery never starts tracking or proves historical legacy migration.

## Operator activation — no token issuance

Schema already installed disabled. Root installation, with backup/config checks
and **no automatic reload**, is one command:

```bash
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/install_tracker_gameplay_stream.py --install
```

On success the owner runs its printed daemon-reload, sidecar enable/start,
QuestLog restart and nginx reload commands. Then run the existing root logging
verifier; include new stream-prefix query/referrer/sanitized-error sentinels.
Check manifest/OpenAPI HTTP 200 while disabled before registration.

```bash
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/verify_tracker_logging.py --verify-active
chwebsiteprj/bin/python manage.py manage_tracker_gameplay verify-mysql
chwebsiteprj/bin/python manage.py manage_tracker_gameplay allow --confirm-log-redaction
```

The management command requires current-candidate InnoDB evidence, preserves
the existing account enabled state/owner allowlist and does not elevate grants.
For controlled owner-only transport testing, operator can separately run
`manage_tracker_gameplay enable-stream --confirm-live-transport-verification`.
Do not mistake this manual flag for measured acceptance: validate authenticated
delivery/revocation/reconnect, real gameplay ingestion-to-Desktop display and
independently advancing clocks before calling it release-ready.

Kill switches: `manage_tracker_gameplay disable-stream` and `... deny`. Deny
blocks updates/writes and removes new scope registration. It does not silently
transfer armed timing to legacy, delete history or alter player locks. Review
and disarm stranded sessions deliberately before changing tracking authority.
