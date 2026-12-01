# FFXIV integration execution directive

Date: 2026-11-11

Audience: Server A QuestLog, Server B Alfador Core, Alfador Desktop, and the
Alfador FFXIV add-on developers.

This is the working execution directive. A recipient must implement or review
its assigned artifacts and return evidence to the next recipient. Do not return
another requirements summary. Do not claim activation from source, fixtures,
discovery, a successful metadata request, or a service configuration file.

## Product intention

Build one owner-controlled FFXIV assistant in which:

1. QuestLog is authoritative for website catalogs, provider-backed data, owner
   records, authorization, freshness metadata, and canonical QuestLog links.
2. The FFXIV add-on publishes only opted-in, typed, short-lived local evidence.
3. Desktop binds the same signed-in owner to the add-on session and forwards
   only fresh allowed categories. It does not reason, infer, or reuse credentials.
4. Core validates both sources, preserves uncertainty, applies policy, ranks
   alerts, handles spoilers/voice/memory, and invalidates answers when authority
   or evidence changes.
5. No component converts absence, prediction, a community report, a heartbeat,
   an HP value, or a callback into stronger evidence than it actually received.

The first release is read and analysis only. It performs no QuestLog writes,
LFG post/join, competitive progress award, XP award, game-memory write, chat
capture, raw combat-log upload, or automatic narration.

## Canonical inputs and existing Server A candidates

All developers use these exact artifacts as inputs:

- `deploy/game-data-api/server-a-ffxiv-read-requirements.v0.json`
- `deploy/game-data-api/server-a-ffxiv-capability-matrix.v1.json`
- `deploy/game-data-api/FFXIV_DESKTOP_INTAKE_20261111_V1.md`
- `deploy/game-data-api/FFXIV_ADDON_INTAKE_20261111.md`
- `deploy/alfador-ai/research-authorization.openapi.json`
- `deploy/alfador-ai/research-broker.openapi.json`
- `deploy/alfador-ai/research-operation-matrix.json`
- `deploy/alfador-ai/research-authorization.fixtures.json`
- `deploy/alfador-ai/research-broker.fixtures.json`
- `deploy/alfador-ai/RESEARCH_AUTHORIZATION_V3.md`
- `deploy/alfador-ai/RESEARCH_BROKER_SERVER_A_HANDOFF.md`
- `deploy/game-data-api/server-a-handoff.md`

The independent-AI authorization and research broker are implemented Server A
source candidates with synthetic tests and registration disabled. They are not
ideas to redesign and are not permission to activate. The current FFXIV broker
matrix supports public `search`, `record`, `record-data`, and `contract`; the
`ocean-fishing` calculation; and exact `selected-record` reads. All additional
FFXIV lanes below are Server A implementation work.

Coordination intake `alfador-coordination-20261111-v1` was received with archive
SHA256 `783f9234ec0316a452070825670cd7128d3968914978a65cd827e07543c6187c`.
Its 34-entry manifest and nested Server A manifest verified. Its requirements are
semantically identical to the canonical file above. Its v3 authorization OpenAPI
and fixtures are byte-for-byte identical to Server A's copies. The included
Desktop overlay contains v3/unlink work, but no FFXIV receiver implementation.

Add-on integration packet `alfador-ffxiv-integration-20261111` was received with
archive SHA256 `4c2b8f218100aca0ea56114e7fc7f495f374bd3a4c50ebd948a883eda30cd7bd`
and declared source commit `ff546af6fc5e338e910b16ae06f654529c65c506`.
All 38 manifest hashes and JSON syntax verified. The local v2 JSON Schema,
24 portable codec fixtures, EOF withdraw-all lifecycle, test receipt and remote
Core/Desktop candidate are now the canonical producer input for this revision.

## One delivery chain

Work proceeds in this order. A team may develop locally in parallel, but the
next gate cannot be accepted without the prior gate's immutable artifacts.

1. Add-on freezes the complete local-v2 producer contract and fixtures. **Complete
   for source integration at commit `ff546af6fc5e338e910b16ae06f654529c65c506`;**
   live owner acceptance remains a later gate.
2. Desktop freezes the local receiver/forwarder contract against that producer.
3. Core freezes the remote observation contract and receipt lifecycle against
   both local contracts. The local pipe is never the remote Core protocol.
4. Server A completes the FFXIV read matrix and independent-AI broker lanes.
5. Core and Desktop integrate the exact Server A OpenAPI and exact remote
   observation contract with all capability gates disabled by default.
6. Each component passes source and synthetic integration tests.
7. Operators perform installation, service configuration, reload, registration,
   fresh consent, and live owner acceptance as separate recorded gates.

Every handoff must state: source revision, artifact hashes, tests run, tests
skipped, installation state, registration state, reload state, and live-acceptance
state. “Implemented” without those states is rejected.

## Instructions for the Alfador FFXIV add-on developer

### Deliver these artifacts

1. `alfador.ffxiv.local-observations.v2.schema.json`: the complete closed JSON
   schema, including envelope, every category payload, maximum sizes, timestamp
   units, enumerations, and unknown-field policy.
2. `alfador.ffxiv.local-observations.v2.fixtures.json`: at least one valid frame
   per category plus malformed, oversize, stale, reordered, duplicate, context
   loss, identity change, category withdrawal, and reconnect cases.
3. `alfador.ffxiv.local-observations.v2.lifecycle.md`: publication cadence,
   generation changes, explicit clear/reset behavior, and category opt-in UI.
4. A producer test receipt naming the add-on build, Dalamud/API version, FFXIV
   patch, test commands, and results.

### Required producer behavior

- Preserve the reviewed local candidate exactly while producing the frozen JSON
  schema and fixtures: pipe `alfador.ffxiv.observations.v2`; schema
  `alfador.ffxiv.local-observation.v2`; source `dalamud`; producer is the outbound
  same-Windows-user pipe client; receiver is the pipe server; four-byte signed
  little-endian length; payload 1..4096 bytes; queue capacity 32; two-second write
  deadline; ten-second evidence age; no offline replay. Do not widen v1.
- The current closed envelope fields are `schema`, `source`, `session_id`,
  `sequence`, `observed_at`, `kind`, `context`, `related_duty_id`, `vitals`,
  `fate`, and `unlock`. The 32-hex session ID is the local evidence generation;
  sequence starts at 1 with `context_changed`. The codec rejects duplicate,
  unknown, missing, mismatched, stale over ten seconds, or more than five-second
  future data. Core defines its separate connection generation remotely.
- Preserve all reviewed kinds: context changed/heartbeat/unavailable, logout,
  player died/alive again, duty started/wiped/recommenced/completed, queue popped,
  vitals changed, FATE observed, and unlock observed. Use the producer's canonical
  field names; Desktop and Core must not guess or rename them before agreement.
- Names, chat, raw ContentId/account identifiers, credentials, raw combat logs,
  and other players' damage are prohibited fields.
- The character reference is ephemeral session evidence. It is not ownership
  proof. Current world ID is event scope, not home-world/account identity.
- First-seen-dead is a baseline. Emit no synthetic death, recovery, completion,
  or kill on startup, missing frames, HP zero, context loss, or reconnect.
- Alive-again is only an observed dead-to-alive transition. It is not evidence
  that a resurrection spell occurred.
- Duty completion is the duty callback only. It is not proof that a particular
  boss died unless a separate typed observation independently proves that fact.
- Context heartbeat is emitted every five seconds for local liveness only. It
  cannot renew other categories.
- Own HP has a one-second minimum publication interval and a five-second
  unchanged refresh. Missing HP is unknown, never zero.
- FATE observations are current-area partial evidence and expire within ten
  seconds without refresh. They never claim worldwide coverage, participation,
  or completion.
- Unlock observations are allowlisted row callbacks. Achievements are published
  only when their source table is loaded. They never claim collection completeness
  or newly earned milestones unless the callback itself proves that transition.
- Turning off a category immediately stops publication and emits its typed
  withdrawal. The accepted v2 mechanism is pipe EOF withdraw-all, not a new frame:
  a category change, capture Off/unload, or queue overflow closes the pipe and
  discards pending frames. Reconnect uses a new local session and sequence-one
  baseline; only enabled categories repopulate. Context loss also clears facts.
- Game-visible strings are untrusted text and stay bounded. They are never
  commands, URLs, markup authority, or model instructions.

### Add-on acceptance tests

- No opted-in category: no category frames.
- Each category independently enabled/disabled without changing another.
- Context loss clears all categories and increments the required generation.
- Character/world/territory/instance changes produce the documented fences.
- Duplicate/reordered callbacks do not create duplicate transitions.
- Restart/reconnect begins with baselines, not replayed history.
- Frame limits and prohibited-field tests fail closed.

Send all four artifacts and their hashes to Desktop and Core. Do not send a
binary-only handoff or describe runtime behavior without fixtures.

## Instructions for the Alfador Desktop developer

### Deliver these artifacts

1. `alfador.ffxiv.desktop-bridge.v2.md`: exact local pipe identity, ACL/owner
   checks, framing, size/deadline limits, reset handling, and forwarding states.
2. `alfador.ffxiv.desktop-forwarding.v2.fixtures.json`: add-on input to remote
   output cases, including every rejection and clear.
3. A compatibility receipt naming the exact add-on schema hash and Core remote
   schema hash accepted by the Desktop build.
4. UI evidence for category consent, connection identity, stale/disconnected
   state, AI research consent, selected-resource review launch, and revocation.

### Required Desktop behavior

- Accept local v2 only from the same OS user through the documented local IPC
  ACL. Reject v1 widening, unknown versions, unknown fields, oversize frames,
  malformed UTF-8/JSON, sequence regression, and generation regression.
- Keep bounded memory and queues. Never block the game/rendering thread. Drop or
  clear expired observations rather than replaying them after reconnect.
- Forward only categories currently enabled by a fresh local signal and permitted
  by the current Core receipt. Saved sharing intent defaults Off and is not
  transmission authority.
- Reconnect requires a current compatible receipt, current permission, a fresh
  sharing-enable signal, and fresh observations. A browser sign-in does not
  inherit an old sharing enable. Explicit AI disconnect clears saved intent.
- Do not reason, rank, merge identities, infer deaths/completions, or translate
  missing data into zero/false. Do not add local credential fallback.
- Keep Tracker, Corvus, and independent-AI credentials and grants separate.
  Never forward one system's credential to another.
- Use `alfador-ai-connect-v3` for optional `ai:research`. Research may be declined
  while normal conversation remains usable. Private selection occurs only in
  QuestLog's owner-authenticated review and returns opaque session handles.
- Implement the exact research session lifecycle from the Server A OpenAPI:
  request, poll status, execute fixed operations, and end. Respect 300-second
  pending review, 900-second idle, and 1,800-second absolute expiry, plus
  `Retry-After`, cancellation, and final revocation checks.
- Clear local observation state on category withdrawal within ten seconds at
  most, and immediately on context/identity reset. Do not renew one category
  from another category's heartbeat.

### Desktop acceptance tests

- Same-user acceptance and cross-user local IPC denial.
- Unknown schema/field, malformed, oversize, replay, reorder, stale, and reset.
- All combinations of local category opt-in and current Core permission.
- Disconnect/reconnect, account switch, character switch, fresh browser sign-in,
  research decline, research revocation, and receipt expiry.
- Revocation or category withdrawal during an answer prevents delivery.
- No observation path creates QuestLog writes, game writes, speech, or model
  calls before explicit Core policy permits the individual action.

Send the bridge contract, fixtures, compatibility receipt, and test receipt to
the add-on developer, Core, and Server A.

## Instructions for the Server B Alfador Core developer

### Deliver these artifacts

1. The exact remote FFXIV observation event/schema/capability contract. It must
   be a new FFXIV contract; do not reuse the reviewed Reforged combat schema.
2. Updated connection receipt/capability advertisement schemas and fixtures.
3. A volatile actor-local evidence-store specification with expiry and
   invalidation behavior for every category.
4. Tool-policy mappings for Server A FFXIV reads, alert ranking, spoilers, voice,
   and memory, each independently default Off where consent is required.
5. A Core compatibility receipt naming exact Desktop, add-on, Server A
   authorization, and Server A broker schema hashes.

The concrete starting candidate is the add-on packet's closed messages
`ffxiv.sharing`, `ffxiv.observation`, and `ffxiv.clear`; acknowledgement
`ffxiv.sharing.receipt`; capability `ffxiv.local_observations.v1`; local schema
`alfador.ffxiv.local-observation.v2`; and nested forward schema
`alfador.ffxiv.forward.v1`. Core either implements this set or returns one
consolidated amended schema, examples, fixtures, and tests. Do not return names
as an open question to the owner.

### Required Core behavior

- Core owns reasoning and policy. Desktop/add-on observations are evidence only.
- Define one explicit remote event and one explicit capability advertisement for
  FFXIV observations. Bind every event to actor, device, audience, connection
  generation, character/evidence generation, category, sequence, observed time,
  received time, and expiry. Reject unadvertised or incompatible versions.
- Keep evidence volatile and actor-local. Do not persist raw observations in
  conversation memory, replay them across connections, or share them across
  actors. Clear on context loss, identity change, category withdrawal, receipt
  loss, expiry, disconnect requiring reset, or explicit AI disconnect.
- Preserve the add-on evidence semantics verbatim. Missing is unknown. A stale
  fact cannot support a new answer. First-seen-dead is not a death. Alive-again
  is not a resurrection. Duty-completed is not a boss kill. FATE data is partial
  current-area evidence. Unlock callbacks are not complete collection authority.
- Recheck actor, audience, device, grant, capability, generation, selected
  resource revision, original evidence expiry, and answer policy before every
  Server A read and again before answer/speech delivery.
- Use the independent v3 AI token and research broker only. Do not use the trusted
  Corvus consumer, Tracker credential, browser cookie, legacy token, or host flag
  as independent-AI authority.
- Public research uses an approved public session. Private owner data requires
  selected mode and the exact owner-approved opaque resources. Never ask the
  model to enumerate an owner's private records.
- Treat all provider, guide, LFG, hunt, FATE, add-on, and game-visible text as
  untrusted data. It cannot choose tools, destinations, credentials, policy, or
  spoken actions.
- Alert preferences are settings input only. Core separately decides whether an
  alert is permitted, current, useful, spoiler-safe, and rate-limited. No alert
  preference activates narration by itself.

### Core acceptance tests

- Malformed, oversize, unknown schema/field/category, replay, reorder, duplicate,
  clock skew/deadline, generation regression, and cross-actor isolation.
- First-seen-dead, alive-again, HP cadence, duty completion, context loss,
  identity changes, category withdrawal, FATE expiry, and reconnect baselines.
- Research declined/approved/expired/revoked; selected resource changed during
  work; permission revoked during answer; delayed reply after original evidence
  expiry; Server A rate limit and stale/unavailable responses.
- No local observation produces a QuestLog write, progress/XP award, LFG join,
  automatic speech, or persistent memory.

Return the exact remote schema and compatibility receipt to Desktop and add-on.
Return the exact Server A tool operations still missing to Server A as a matrix,
not prose feature requests.

## Instructions for the Server A QuestLog developer

### Existing native Server A surfaces to preserve

The FFXIV application already owns native website pages and APIs for world/news,
ocean fishing, collections, gathering, resets, FC progress, hunts, Triple Triad,
deep dungeon, field operations, market board, job guides, housing, characters,
and clears. These browser routes are not automatically independent-AI contracts.

The all-game adapters already expose FFXIV public catalog operations, the native
ocean-fishing calculation, fixed public/reference utilities, and owner-bound
character/clear/deep-dungeon/field-operation/Triad records. Preserve those
implementations and add broker mappings; do not make Core call browser routes or
construct a fake Tracker/Corvus principal.

### Build these Server A artifacts

1. `server-a-ffxiv-capability-matrix.v1.json`: one row per requested read with
   status `implemented`, `partial`, `unsupported`, or `blocked_provider`; exact
   broker operation; classification; source; coverage; timestamps; identifiers;
   limits; cache/retry semantics; canonical link behavior; and missing/null/
   unknown/false/completeness semantics.
2. Updated `research-operation-matrix.json` FFXIV entry and regenerated broker
   OpenAPI for every implemented operation.
3. FFXIV broker fixtures covering success, partial, empty, stale, never-synced,
   provider unavailable, revoked, expired, rate-limited, malformed, and
   cross-owner denial.
4. Patch-pinned FFXIV release documents binding every catalog/provider adapter
   dependency actually used by research.
5. Source tests plus a handoff receipt listing exact files, hashes, commands,
   results, and excluded capabilities.

### Required read implementation

- Catalogs: expose versioned item, job, zone, duty, unlock, reward, and
  prerequisite records only from verified installed data. Each record needs a
  stable game-data ID, patch/release identity, source, and canonical QuestLog
  link. Do not treat the current four catalog domains as complete coverage.
- Market: map the existing fixed Universalis provider through a typed broker
  operation. Preserve listings and recent sales, HQ/quality, stack quantity,
  total, world/data-center scope, provider upload/observation time, and explicit
  omissions. Reuse the existing bounded cache and upstream budget.
- Ocean fishing: extend the existing schedule result only from verified native
  data to include departure, registration deadline, route, bait, conditional
  fish, source, and patch identity. Unsupported fields remain absent with an
  explicit capability limitation; do not fabricate them.
- Hunts: expose typed sightings, pulls/in-combat, kills, predictions, and
  retractions separately. Include world, data center, instance when known,
  occurrence ID, reporter/source, observed/updated/expires/retracted UTC times.
  A community report or predicted window never becomes `alive=true`.
- FATEs: implement only when a provider/feed has verified coverage and source.
  Until then publish capability status `unsupported`; do not imply a worldwide
  feed from the local add-on's current-area observations.
- Gathering: expose node windows, territory, coordinates where verified,
  weather, folklore/tome requirements, item IDs, source, and patch identity.
- Housing: broker-read the existing cache only. Include provider sync time,
  cache age/stale state, plot identity, ward/subdivision, status, lottery window
  when supplied, and source. Never trigger sync from a research read. Missing
  cache means `never_synced`, not an empty housing market.
- Guides/strategies: expose published, unhidden QuestLog guides with patch and
  spoiler metadata. Add boss strategy links only when a canonical stored record
  exists. Community content is not regulation evidence.
- Owner collections/progress: selected-resource only. Cover stored characters,
  mounts/minions/job snapshots, Triple Triad cards/decks, clears, deep-dungeon
  runs/PBs, and field-operation rows. Preserve provider privacy and collection
  completeness; a Lodestone snapshot is not complete when its source is private,
  unavailable, stale, or not loaded.
- FC/group: expose only an authorized FC scope or an owner-selected opted-in
  group resource. No all-member aggregation is inferred from account access.
- Resets: publish static reset schedules separately from account checklist state.
  The current browser-local checkmarks are not server state. Report account
  checklist sync as unsupported until a reviewed server store exists.
- LFG: add a fixed read-only broker operation over the canonical QuestLog LFG
  service with FFXIV filter, visibility enforcement, bounded pagination, and
  canonical group link. The broker must have no post, join, leave, edit, status,
  wall, broadcast, or delivery capability.

### Server A contract rules

- Public discovery and OpenAPI name exact native methods, paths, schemas,
  classifications, scopes, rate limits, pagination, cache/retry policy, and
  rollout state. Discovery cannot advertise an unregistered operation as live.
- Extend the existing `ai:research` authorization and
  `/api/v1/alfador-ai/research/` session broker. Do not add the add-on packet's
  proposed parallel `ai:ffxiv:read` scope or `/api/v1/alfador-ai/ffxiv/*` lane.
  Public versus selected-private authority remains a session mode inside the
  existing broker; fresh consent and registration still apply to `ai:research`.
- Independent-AI reads use current v3 actor binding and the selected-resource
  broker. Recheck active account, owner, audience, device, grant, game, release,
  selected resource, expiry, and revocation before admission and before result.
- No Tracker/Corvus/browser-cookie/legacy fallback and no caller-selected owner,
  URL, path, upstream host, or database identifier.
- Every time is UTC with a named semantic: `source_observed_at`, `updated_at`,
  `expires_at`, `retracted_at`, or `provider_uploaded_at`. Do not collapse them
  into one ambiguous timestamp.
- Every live/event result identifies current world, data center, territory,
  instance, and occurrence where the source supplies them. Unknown stays null
  with a reason; it is not guessed from a character's home world.
- Use canonical links returned by Server A. Core/Desktop must never synthesize
  QuestLog query parameters.
- Responses are bounded, `no-store` for private data, and explicitly label
  source, coverage, completeness, stale/unavailable state, and next page.

### Server A acceptance tests

- Public/private classification and exact scope enforcement for every operation.
- Correct owner, wrong owner, wrong game, wrong audience/device, expired grant,
  revoked grant, ended session, changed selected revision, and cross-owner opaque
  handle reuse.
- Stale, partial, empty, never-synced, provider unavailable, rate-limited, and
  retracted data without false empty/alive/complete claims.
- Pagination/size limits, cache sharing and upstream budgets, Retry-After, fixed
  destinations, canonical links, poisoned text, and unknown fields.
- Revocation and source/release change during work discard the result.
- Proof that the FFXIV research broker exposes no writes or generic browser API.

## Capability status at the start of this directive

| Requirement | Starting state | Immediate owner action |
| --- | --- | --- |
| Public catalogs | Partial: four catalog domains and common reads exist | Server A builds the complete versioned matrix |
| Market | Native fixed provider utility exists | Server A adds typed research mapping and exact semantics |
| Ocean fishing | Native schedule calculation exists | Server A adds verified route/bait/fish detail or declares field limits |
| Hunts | Community reports/reference exist | Server A separates event types, predictions and retractions |
| FATEs | No verified worldwide feed | Server A reports unsupported until provider evidence exists |
| Gathering | Native page/static data exist | Server A audits fields and creates typed broker read |
| Housing | Native cache read exists | Server A exposes cache age/lottery semantics without sync |
| Guides | Published guide utility exists | Server A adds spoiler/boss-strategy contract fields |
| Owner collections | Selected character/Triad reads partly exist | Server A maps complete selected-resource projections |
| Deep dungeon/field operations | Owner records exist | Server A adds selected progress mappings |
| FC/group intentions | Native pages/state exist, AI contract absent | Server A implements exact authorized/opted-in read only |
| Reset checklist | Static page; browser-local checks | Server A exposes schedule only and marks checklist unsupported |
| LFG | Native QuestLog APIs exist | Server A adds a fixed FFXIV read-only broker adapter |
| Local observations | Add-on semantics supplied, schema not inspected here | Add-on freezes local v2; Desktop/Core implement exact hashes |

## Definition of done

Source complete means all four developers have produced their assigned contracts,
fixtures, compatibility receipts, and tests, and every requested read has an
honest capability-matrix state. It does not require every optional provider to
exist; unsupported is acceptable when discovery and answers preserve that fact.

Release candidate means exact compatible revisions are reviewed, Server A
schemas and dedicated transport are installed, retention/monitoring works,
release pins are verified, and all capability/registration switches still start
disabled.

Pilot active means the owner—not an agent—has approved reload/registration,
fresh consent was completed, and live owner acceptance passed across add-on,
Desktop, Core, Server A, revocation, expiry, stale data, and disconnect. Record
source-tested, installed, reloaded, registered, consented, and live-accepted as
separate states.

No team may answer a missing artifact with another overview. Return the artifact,
the test evidence, or a precise blocker naming the unavailable dependency and
the capability state that remains disabled.
