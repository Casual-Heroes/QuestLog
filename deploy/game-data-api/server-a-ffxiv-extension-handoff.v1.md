# Server A FFXIV read extension receipt

> Historical pre-integration extension review. Shared broker wiring, current
> tests, installed schema and disabled pins are now covered by
> `deploy/alfador-ai/SERVER_A_EXECUTION_PACKET.md` and its final packet receipts.
> The original phase-specific status below is not a current deployment receipt.

2026-11-11. Source-tested extension, not a deployed broker contract.
Base HEAD: `bcdd8acbcc723a188d88c5c5c24ba1cbf24e5e46`; dirty concurrent
worktree. HEAD alone does not identify the candidate. See dependency fingerprints
in `server-a-ffxiv-source-evidence.v1.json`. Rehash after shared-owner integration.

## Exact artifacts owned by this task

- `app/alfador_ai/ffxiv_research.py`
- `app/alfador_ai/test_ffxiv_research.py`
- `deploy/game-data-api/server-a-ffxiv-capability-matrix.v1.json`
- `deploy/game-data-api/server-a-ffxiv-research-arguments.v1.json`
- `deploy/game-data-api/server-a-ffxiv-research-fixtures.v1.json`
- `deploy/game-data-api/server-a-ffxiv-source-evidence.v1.json`
- `deploy/game-data-api/server-a-ffxiv-extension-handoff.v1.md`
- `deploy/game-data-api/server-a-ffxiv-extension-artifacts.v1.json` (hash receipt;
  excludes its own recursive hash)

The matrix already contained a coordination inventory. It is preserved: read
`extension_evidence.reads` for the current 13-row implementation/limitation matrix.
The original `capabilities` entries describe the starting inventory, not new
runtime advertisement. No shared broker, adapter, protocol, view, utility,
authorization schema, or operation matrix was edited by this task.

## Callable integration hooks

`app.alfador_ai.ffxiv_research.execute(db, owner, row, operation, arguments)`
is for the existing broker's already-admitted, metered, killable worker only.
It is NOT an authentication entrypoint. `owner` must be broker-derived, never
model supplied. It checks active game/owner/session mode, idle/absolute expiry,
account access and release both before and after native work. The selected lane
delegates exact handles and revision checks to the existing `selected-record`
adapter twice. It does not enumerate an owner or perform provider synchronization.

`argument_schemas()` returns exact closed argument schemas. The checked-in
`server-a-ffxiv-research-arguments.v1.json` contains the equivalent closed
`{operation, arguments}` variants; tests assert parity. It is a fragment, NOT
a replacement for the authorization/session/call-key transport envelope.

`validate_arguments(operation, arguments)` rejects unknown ops/fields and
non-native integer types. `read_public(db, operation, arguments, now=None)`
is an internal public-source helper, not a route or private access boundary.

| Exact operation | Allowed arguments (required marked *) |
| --- | --- |
| `ffxiv-market` | `world*`: registered world/DC string <=100; `item_id*`: int 1..10000000 |
| `ffxiv-housing` | `world_id*`: int 1..1000000; `limit`: 1..25 default25; `offset`: 0..1000000 default0 |
| `ffxiv-hunts` | `world`: registered world string <=100; `page`: 1..40000 default1 |
| `ffxiv-guides` | `job`: native available job key <=100; `page`: 1..40000 default1 |
| `ffxiv-gathering` | `limit`: 1..25 default25; `offset`: 0..1000000 default0 |
| `ffxiv-ocean-fishing` | `count`: 1..20 default8 |
| `ffxiv-resets` | empty object only |
| `ffxiv-lfg` | `limit`: 1..25 default25; `cursor`: native keyset tuple encoding, string <=100 |
| `ffxiv-selected-record` | `handle*`: exact selected opaque 43-character handle; `field`: <=191; `limit`: 1..25 default25; `offset`: 0..1000000 default0 |

No FATE, FC aggregate, checklist-state, URL-fetch, sync, save, join, post, leave,
edit, wall, broadcast, delivery, XP, or housing-write operation exists.

## Integration changes reserved to the shared-code owner

1. Add the exact names to broker `OPERATIONS`; classify only
   `ffxiv-selected-record` as selected/private. Do not rely on tuple-index
   classification when appending public names. Add FFXIV-only adapter matrix and
   worker dispatch to this hook. Preserve current public/selected admission.
2. Merge the closed variants into `research_broker_wire`/OpenAPI and regenerate
   the shared operation matrix and OpenAPI. Existing transport stays
   `POST /api/v1/alfador-ai/research/execute/`, independent v3 + dedicated mTLS,
   `ai:conversation ai:research`. No new browser or generic utility endpoint.
3. Preserve current broker concurrency, 20-second work, 50-call/session,
   512KiB result/8MiB session, 900s idle/1800s absolute and 300s pending gates.
   Reauthorize actor/device/audience/grant/current policy/revocation and all
   selected resource revisions before admission AND before result delivery.
   The hook cannot verify credentials from a row. Cancellation/expiry/revocation
   during work must discard output, including cached results and retries.
4. Enforce the existing provider-facing admission policy for market requests:
   native Corvus HTTP utility routes use `12/m` per credential, separate from
   the shared cache. Direct utility calls do NOT inherit that decorator. Supply
   a reviewed independent-AI equivalent (do not forge a Corvus principal), and
   retain `Retry-After` for busy/rate errors. This is an explicit enablement gate,
   not a claim that the extension already inherits the HTTP route's limiter.
5. Refresh actual dependency hashes after concurrent changes. Verify installed
   FFXIV patch/release provenance and provision approved registry pins only after
   review. The evidence JSON is intentionally NOT an approved release document.
   Native row patch/author labels must not be promoted to current patch proof.
6. Keep registration/discovery disabled until source integration, authorization
   tests, release checks and separate operator/live-owner gates pass. No new op
   in this task is advertised by current broker discovery.

## Provider/cache and uncertainty contract

Market reuses `game_utilities._ffxiv('market-prices', ...)` with EXACT string
params `world`, `item_id`, hence the same native SHA256 cache key as other
consumers: `game-utility:` + hash of operation + sorted JSON params. Native
freshness <60s, retention3600s, cache.add lock20s. Lock contention returns stale
prior data or `utility_busy`429; failed fetch returns stale prior data or
`upstream_unavailable`503. No parallel provider requester/cache was added.
Native `_fetch`: fixed Universalis host, redirects off, timeout(2,5), 2MiB body,
8s streamed deadline. Requested listings20/history10, no exhaustive-market claim.
Provider upload milliseconds, local fetch seconds, listing review seconds and
sale observation seconds are distinct. HQ=false remains false; missing total
remains null; player/retainer identities are excluded. Native error codes/status
propagate to the existing broker; this module does not manufacture HTTP headers.

Housing reads only `web_ffxiv_housing_cache` through the supplied DB session.
No Paissa request, browser handler, cache warm, sync, or write. Missing row is
`never_synced` with results=null, not an empty market. Local `cached_at` becomes
`cache_synced_at`, NOT provider sync time; provider_sync_at remains null. Age
>3600s or missing/future cache time is stale. Native cache shaping already
defaulted some status/count fields; raw missingness cannot be reconstructed.
Plots preserve ward/plot one-based identities, lottery phase/deadline and
provider first-seen separately from observation/update. Subdivision is unknown.

Hunts preserve sight/pull/kill reports separately. Storage overwrites the latest
mark/world row and clear deletes it; report IDs are NOT occurrence IDs. No
prediction/retraction/history/instance/expiry/alive authority is fabricated.
`reported_at` is report update time, not verified event observation time.

Guides reuse published/unhidden + active-author native filtering and canonical
stored-slug links. Spoilers stay unknown and boss-strategy relations null.
Gathering reads installed fixed-path JSON, source SHA256 and native IDs/row patch
labels, ET hours/minutes, coordinates, folklore flags and unresolved zone labels;
it supplies no invented item/territory/tome IDs or weather. Ocean uses the native
schedule engine, exposes only departure/registration-open/route, and withholds
unverified bait/fish and registration deadline claims. Reset schedules are
reference-only; browser checkmarks are unsupported server state.

LFG uses canonical `list_groups(actor=None, game='Final Fantasy XIV',
community_id=None, mine=False, limit<=25, before=...)`. Native public-status and
network-discovery filters are retained; private/community-only/member/voice data
is not projected. Canonical group links use the stored public slug. Game aliases
are not guessed. No serializer that could widen projection or write function
is called. Pagination cursors are not resource authority.

All new public lane instants are UTC RFC3339 with named semantics, not a generic
observation timestamp. Legacy selected-record values/field paging remain intact;
their original stored Unix-second fields are NOT guessed/renamed. Private
responses are no-store, single exact selected rows/snapshots, completeness
unknown even if source arrays happen to be empty. Canonical private links are
tool-page links, explicitly not private-record deep links. Provider/community
text is untrusted data, never command/URL/policy authority.

## Tests and gates

16 tests passed using the command in `test_ffxiv_research.py`'s module docstring
(include `DEBUG=True` to permit transient test-only audit salt). Tests use
SQLite in memory, isolated LocMemCache and mocks, block production DB session
helpers and socket connects, and never call cache.clear() or provider network.
They cover schema/fixture parity; malformed/unknown/boolean inputs; shared cache
reuse/stale fallback/429/503; housing stale/empty/never-synced; typed hunts;
guide visibility; installed gathering; native ocean; actual native LFG filtering
and cursors; size limits; expiry/owner/mode/release/account/selected-revision
rechecks. The adapter account-recheck mock is NOT a live grant-revocation test.

Not run here: full shared broker/v3 transport suite, InnoDB concurrency,
real provider fetch/coverage verification, verified patch pin acceptance,
cross-device/audience/grant integration, live revoke-during-work, or owner pilot.
These remain shared-owner/operator gates, not test passes inferred from fixtures.

State for THIS task: source-tested yes; shared broker integrated no; DB install
no; service/listener install no; reload no; registration no; fresh consent no;
live acceptance no; commit/push no. Concurrent main-run operations are separate
and not represented as actions performed by this extension task.
