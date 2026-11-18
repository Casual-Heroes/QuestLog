# FFXIV Journeys — Server A implementation candidate 01

Date: 2026-11-13. Recipients: Desktop, FFXIV add-on, Core, Server A.
This starts the approved Journey builder work; it does not activate FFXIV research.

## Product and authority

One persistent Journey per confirmed character, combining live session/current
duty, personal deaths, duty callbacks, and 1–3 selected long-term achievements.
Import the complete available in-game watchlist; three is the display selection
limit, not an import cap. Empty initial selection/deselecting all is supported.
Changing jobs never resets goals. Removing a goal here never changes the game.

The game is the origin of native facts. The add-on reports those facts read-only.
QuestLog is the durable record, authorization, revision, timing and history
authority. Desktop transports/displays approved observations. Core advises and
handles banter under its separate AI connection. Client-reported evidence is
not independent save/character attestation and never earns XP/rank/competition credit.

No automatic Lodestone/account/name matching. The new character commitment is
an opaque Desktop-held lock, not a raw ContentID, account ID, save path or password.
The exact character is reviewed in the owner's browser. That review creates or
reconnects only this FFXIV Journey, paused. Existing ER/ERR locks are untouched.

## Implemented in this source candidate

- Eight additive InnoDB tables, explicit disabled installation, no legacy ALTER.
- Separate per-owner pilot policy; current Tracker grant/account/client/audience/
  expiry/revocation/scopes checked, plus exact browser-approved character link.
- Browser Journey list/detail, context-sensitive duty summary, selected goal
  cards, full paginated picker and Unlink Tracker. No raw IDs as player labels.
- Native candidate URLconf, exact ingress OpenAPI and positive/negative tests.
- Start/resume/pause/end_session, source-generation fences and ten-second source
  lease. End session does not end/delete the long-term Journey.
- Server clocks: independently advancing read projections inside a valid source
  lease; stop at lease expiry. Heartbeats do not invent playtime through gaps.
  GET never writes, activates, extends a lease or refreshes upstream state.
- Death/alive/death deduplication; first-seen-dead baseline adds zero deaths.
  Duty wipes and completions remain their own callbacks, not boss/achievement proof.
- CAS revisions, durable operation IDs, one accepted result per mutation,
  read-only lost-response reconciliation, retained accepted-command evidence.
- Whole-list watchlist snapshots: <=64 rows/chunk, exact chunk/row totals,
  atomic complete-snapshot promotion, paginated reads with revision fencing.
  Partial/unavailable data never clears the last complete list. Complete empty
  is distinct from unavailable. No total row-count cap is imposed by Alfador.
- 0–3 explicitly selected cards; fourth rejected rather than silently replacing.
  Removed watch entries retain selected cards and historical values, labeled
  needs-attention. Unknown counts/rewards/names stay null; no false zero.
- Session deltas compare native current/target counters against the first complete
  snapshot of the session. Incomparable or missing baselines stay unknown.
- Shared label table for release/source-pinned achievement names and rewards.
  No real achievement catalog is imported by this candidate.

## Exact source and runtime states

Source: questlog_ffxiv_journeys/ and scripts/security/install_ffxiv_journeys.py.
URLconf: questlog_ffxiv_journeys.urls. It is deliberately NOT mounted in the live
root URLconf yet. Existing FFXIV routes and ER/ERR research pins are unchanged.
No production tables, policies, grants, credentials or services were changed.
The database installer is supplied, not run. No commit/push is included.

Source/synthetic tests and disposable real InnoDB results are in TEST-RECEIPT.json.
They are not add-on/Windows/runtime/browser-account acceptance or API activation.

## Remaining implementation, named owners

### FFXIV add-on owner — implement the missing watchlist producer

Read public OpenAPI SnapshotRequest and fixture files as the Server A ingress
target, NOT as permission to change the existing local-observation.v2 envelope.
Publish a separately versioned local producer schema/fixtures, or a reviewed
additive transport, for complete/partial/unavailable/empty watchlist snapshots.
No consumer may guess a new local wire shape or widen v2 automatically.

Deliver: exact native API/read method, add-on/game/source version, character and
generation binding, original observation time, loaded/unavailable semantics,
snapshot identity/completeness, bounded multipart rows, selected current/target
progress and completion nullability, source deadlines and EOF withdrawal.
Keep frames within the existing reviewed 4 KB bound or explicitly review a new
transport. Server A accepts <=64 rows per chunk, not a minimum chunk size.
Do not truncate the game's list to a frame or the three displayed cards.
Progress is a native counter, not an inferred increment from job/duty/death.

Also provide a separately versioned public Achievement name/reward/target metadata
export, with sheet/release identity and SHA256. Do not include private character
state in that catalog. The candidate label table remains empty until a reviewed
importer validates it. Do not ask users to read row IDs as achievement names.

Do not scan all private achievements as a watchlist substitute, drive the game
UI, issue game commands, capture chat/raw logs or change native tracking flags.
Preserve death/alive and existing duty streams; preserve the current Core banter path.

### Desktop owner — implement the independent Tracker adapter and builder

Use the same signed-in independent Tracker identity, never the AI/Core/Corvus
credential. Required existing scopes are in OpenAPI, with per-event death/progress
requirements. A grant with reads only cannot enroll or ingest. No scope is
silently added; use ordinary explicit Tracker consent if needed.

1. Generate/store a per-character opaque lock in the encrypted local profile;
   publish the exact commitment/lifecycle algorithm for review. Never use display
   name as identity, never transmit raw ContentID or relink existing ER locks.
2. POST links/ with the chosen display name, character label, commitment and null
   journey_id for creation. Open only the returned fixed same-origin review URL.
   Poll this grant's link ID. Browser approval returns the exact Journey ID, paused.
3. For explicit reconnect after unlink, send the exact retained Journey ID and
   original commitment. Changed-character replacement is NOT ordinary reconnect.
   Do not auto-rebind on sign-in, name match or a desktop selection change.
4. Start/resume with a new 32-hex generation; context is first sequence, then
   strictly increasing sequences and fresh events. Never reuse a retired source
   generation. Map the existing producer to the documented ingress with explicit
   compatibility tests, not inferred life/wipe/completion logic.
5. Preserve the real source age. Ingress observed_at is integer UTC seconds on
   the Server A time basis, <=server now and younger than ten seconds. Use an
   agreed authenticated clock/monotonic mapping; do not replace an old source
   timestamp with request receipt time. Return clock-safe mapping fixtures.
6. Persist exact mutation bodies/operation IDs for ambiguous receipts. Retry the
   identical operation only within its evidence lifetime. Otherwise GET the
   operation receipt. Never mint a new UUID to blindly replay old deaths.
7. Import complete watchlist using begin/chunk/commit. Keep heartbeats flowing
   while importing; snapshots never renew a source lease. Respect size/rates and
   bounded queues. Staging expires after five minutes. For larger imports,
   negotiate/chunk against those time bounds rather than silently truncating.
8. Full picker is searchable/scrollable across pages; show 1–3 explicit cards.
   Carry expected_revision on later pages to avoid mixed snapshots. Fourth card
   requires removal/replacement choice, never automatic eviction.
9. Render server-authoritative clocks against server_now and lease_until; stop at
   source/authorization expiry, show stale/unknown and rebaseline on reconnect.
   Poll no faster than two seconds and honor Retry-After; no SSE is claimed here.
10. Separate Tracker category permission from AI observation sharing. Tracking
    can work without AI; Tracker permission never enables AI forwarding. The
    existing opted-in death-banter stream continues independently without duplication.

Return source tests/fixtures and an installed compatibility receipt naming the
exact Server A OpenAPI hash, add-on schema hash, independent scopes, clock mapping,
full-list/card behavior, reconnect/isolation and no game writes. Do not activate
against an unmounted endpoint or substitute legacy keys on 404/403.

### Core owner — preserve r71; no private goal access by default

Review this packet directly. Keep r71 names/reconnect/public research unchanged.
Do not ingest Tracker tokens or use Tracker persistence as an AI observation
fallback. Advising on private Journey/goals still needs the independent AI's
exact-resource approval and a reviewed read broker adapter, neither granted by
this candidate. Do not enable FFXIV website research from this packet.

### Server A — next integration milestone

Review matched producer/Desktop receipts; finish validated name/reward import,
source/version receipts, browser live synchronization and remaining catalog-backed
jobs/collection/mentor rules. Mentor is a prerequisite checklist, not a guessed
percentage. Pull/best-HP/phase progress needs corresponding real source evidence.
Current duty completion is NOT a specific boss clear or a tank-achievement increment.

Before activation, mount the candidate URLconf under the existing root, name all
new routes, update the additive route contract, test real browser/CSRF/account
behavior and native transport/log redaction, and publish an exact compatibility
receipt. Retest native pins if ANY pinned source changes. Do not bless new
calculator/data versions or change old grants to get a check to pass.

## Operator setup — only after matched candidate review

Do not run this just to make a proposed producer capability look live. When the
source candidate is reviewed and approved, this exact command makes a consistent
private database backup and installs only the eight new tables, policy disabled:

```bash
cd /srv/ch-webserver
sudo /usr/bin/python3 -I scripts/security/install_ffxiv_journeys.py \
  --install-schema --owner-user-id 1
```

It refuses an existing mismatched schema/owner policy; never ALTERs legacy rows,
registers scopes, issues credentials, enables policies, or restarts services.
The source-only URLconf can be reviewed/tested with ROOT_URLCONF override. Do not
invent an enable command: final native transport/producer/Desktop compatibility
and owner-pilot activation are the next reviewed Server A deployment milestone.

Rollback before activation: do not mount new routes. If tables were staged, leave
them disabled and retained; do not drop data or restore a full production backup
over newer unrelated records. After a future mounted pilot, disable only its
policy and unmount its additive routes through the operator release process;
retain Journey/link/operation/watchlist history. No broad resets or key rotation.

## Delivery and next recipient

This packet is published in Server A /home/fulldata/ServerHandoffs/outbox and
delivered directly to Server B /home/ryven/ServerHandoffs/inbox. Windows receives
it through the existing shared exchange under G:\OneDrive\MeldTools\ServerHandoffs.
Desktop and add-on owners should now implement/return the exact missing source
contracts above. Do not ask Ryven to relay the packet between developers.
