# Independent Tracker status reads — Server A

Date: 2026-11-08. Implemented and tested in source; **not a live activation receipt**.
This additive contract does not replace or relabel independent OpenAPI 1.3.0.
Use the separate status OpenAPI 1.1.0 (OpenAPI specification format 3.1.0).

## Discovery and exact routes

- `GET /api/v1/alfador-tracker/status-manifest/` — public capability discovery.
- `GET /api/v1/alfador-tracker/status-openapi/` — exact status response schemas.
- `GET /api/v1/alfador-tracker/me/journeys/{journey_id}/status/` — authoritative summary.
- `GET /api/v1/alfador-tracker/me/journeys/{journey_id}/status/deaths/`
- `GET /api/v1/alfador-tracker/me/journeys/{journey_id}/status/bosses/`
- `GET /api/v1/alfador-tracker/me/journeys/{journey_id}/status/collections/`

Private reads require the independent device's actual granted
`tracker:journeys:read` scope, the registered client/audience and truthful
`X-App-Version` plus `X-QuestLog-Protocol: 1`. No scope registration changes
were made. Existing grant authentication, owner pilot, revocation, rate limits
and final pre-response authorization checks remain enforced. No Core,
listener-token, cookie or owner-override fallback. Never send an API token to
the public discovery endpoints unnecessarily.

## Server A owns clocks and rates

`session_deaths_per_hour` uses `session_deaths / session_sec * 3600`.
`run_deaths_per_hour` uses `total_deaths / lifetime_playtime_sec * 3600`.
Each is rounded to one decimal and available after any positive actual played
time. Zero/unknown clock or unknown count returns null; zero deaths with a
positive clock returns 0. **There is no 600-second gate.** Desktop must display
these returned values, not calculate substitute rates.

`run_duration_sec` is an explicit alias for actual lifetime played time, not
wall-clock time since Journey creation. `session_sec` is the current sitting.
`streak_sec` is the current life. Paused/ended timers hold. Connected listener
play adds only the short heartbeat delta; manual sessions add their active
interval. Listener connection freshness is 10 seconds; sitting reconnect grace
is 300 seconds. After grace, the effective sitting deaths reset to zero without
writing a reset on GET. Manual timestamps, sitting/life epochs and pause times
are returned. Null epochs remain unknown. Future/bad liveness is not running.
Each summary rebases the displayed clock; local animation may interpolate only
while `timer_command=run`, without becoming a new timing authority.

## Overall Deaths / Boss (status contract 1.1.0)

`overall_deaths_per_boss` = `total_deaths / defeated_bosses`, rounded using
Python `round(value, 1)` (nearest tenth, ties to even under Python floating-point
semantics). Numerator includes imported/manual/corrected aggregate deaths, even
when retained events are incomplete. Zero deaths and a positive denominator
returns 0. A zero/unknown denominator or unknown numerator returns null.

`defeated_bosses` counts unique exact stored encounter keys currently defeated,
excluding superseded legacy encounters using the site's existing registry rule.
Duplicate identical clears count once; contradictory duplicate clear states or
a defeated row without an encounter identity make this denominator unknown.
An explicit false `is_defeated` overrides an older defeat timestamp, matching
the site's current-state rule. Reversal immediately changes the denominator.

The existing `deaths_per_boss` map remains unchanged: it counts retained death
events by encounter key. The new scalar is NOT an alias for website legacy
`true_death_rate`, which uses boss-attributed deaths, not all deaths. Neither
legacy behavior nor the Desktop's other metrics is silently redefined.
The status manifest publishes the scalar's basis and contract version.

## Snapshot and page reconciliation

Summary contains game/release, opaque Journey identity, linked build identity
where already mapped, and a `progress_revision` fingerprint of the selected
persisted state, retained child rows, linked build and release. No resource
mapping is created by the status projection. If a linked build has not been
mapped its public identity is null, not an internal ID or capability token.

Each read uses a separate repeatable-read transaction on MySQL with no row
locks or gameplay writes. Request first pages with
`expected_revision=<summary.progress_revision>`. Follow signed section-specific
`next_cursor` values and retain the same expected revision. Cursors expire
after 300 seconds and are bound to owner, Journey, section and revision.
Any 409 `snapshot_changed`: discard the assembled pages and restart at summary.
Do not combine these pages with older `/bosses/` responses lacking this revision.
Elapsed observation time may advance while persisted revision stays unchanged;
summary supplies clock authority and each page has its own `observed_at`.

Pages default to 25, maximum 50; terminal cursor is null. `complete` means the
end of retained rows was reached, **not** complete lifetime historical evidence.
Missing collection rows are unknown, never false. There is no retained removal
tombstone contract. Refresh the whole revision-bound set to notice removals;
do not interpret absence as uncollected. Collection/inventory and planned build
selections are never equipped-state evidence.

## Evidence boundaries

- Stable death/item row identities are non-capability owner/Journey-bound IDs.
- Boss keys are retained encounter keys, never guessed from duplicate names.
- Historical death life duration is supplied where recorded. Historical counter
  snapshots are not stored: `recorded_counters=null`; imported/corrected aggregate
  totals do not create fake death events.
- `boss_deaths_total` follows legacy attributed-event counting;
  `non_boss_deaths_total` is the aggregate remainder (including unattributed or
  imported history), not proof that every remainder death occurred outside a boss.
  `death_breakdown_valid=false` flags counters smaller than retained boss history.
- Fury percentage/Hollow streak come from persisted server state. There is no
  client-side time decay; kill/undo/correction actions can change the state.
  No stored Fury epoch is available: `epoch=null`.
- Collection `canonical_id` is null when the game catalog cannot resolve it.
  `collected` is nullable. Provenance is literal saved collection method, not
  an instruction. Linked-build revision is current projection context, not a
  historical proof of when the collection entry was created.

No database migrations, device scope registrations, gameplay writes, sync or
binding migration are included. Standard security audit/rate metadata is still
written by the existing endpoint boundary. Private responses remain no-store.

## Bounds and rollout

Existing native reads allow 120 reads/minute per owner/grant, 20/second burst,
with endpoint response size/deadline guards. Poll no faster than 30 seconds.
This implementation fingerprints at most 20,000 retained rows **per section**;
larger Journeys fail explicitly with 503 `snapshot_capacity_exceeded`, never a
silently truncated complete response. MySQL isolation/concurrency and large-run
latency must be verified before calling the production deployment accepted.

The accompanying receipt records source tests only. No production restart,
activation, private account read, credential issuance or permission change was
performed to build this packet. Desktop may implement against the exact schemas
and synthetic fixtures now, but must leave live enablement gated on discovery
and an owner-authorized production acceptance test after the operator reload.

## Calculation API is a separate capability

The source already includes `/api/v1/alfador-tracker/game-data-manifest/`, its
`openapi_url`, per-game manifest and calculation-contract routes. Calculation
requests require explicitly granted `tracker:data:calculate`; catalog reads
require `tracker:data:read`. Neither is implied by journey-read permission.
This status packet does not claim those calculation routes are live or that
the eight public math fixtures have passed Desktop calculator parity.
