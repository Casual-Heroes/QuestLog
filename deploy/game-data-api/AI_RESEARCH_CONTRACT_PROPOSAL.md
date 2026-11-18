# Independent AI game research — agreement required

Date: 2026-11-11. **Proposed boundary, not implemented routes or permissions.**
This responds to Core r57's `ai-game-data-contract-request.md`. It is separate
from the deployed v1/v2 conversation, observations and Steam activity contracts.
Names and shapes below must be agreed by Server A/Core/Desktop before use.

## Non-negotiable existing decisions

- QuestLog account required; AI off by default. No Tracker/Corvus/browser-cookie
  credential substitution and no anonymous/local-save authority inferred.
- Public catalog research and non-saving calculations are distinct from reading
  private records. Exact human-selected private references only, not all records
  the owner happens to own. No model-facing private enumeration.
- Owner derived from verified AI grant on every request; current active account,
  owner policy, client/audience/device, hub access and capability enforced again
  before releasing results. No actor, Steam ID, owner or arbitrary URL override.
- Existing v1/v2 grants, refresh behavior and strict receipt shapes stay unchanged.
  New permissions require new consent and a compatible new protocol version.
- Read/calculation only: no save, delete, publish, XP, moderation/admin, gameplay
  ingestion, game-save writes, browser launch or arbitrary tool execution.
- API text, notes and upstream content remain untrusted data, never instructions.

## Proposed permission and version structure

Propose `alfador-ai-connect-v3`, `questlog.alfador-ai.introspection.v3` and
`alfador.ai-connection-receipt.v3`. Preserve all old wire versions independently.
New opt-in `ai:research` means **permission to request approved research**, not
blanket access to private resources. Its consent explains game-data lookup and
non-saving calculations. Observation sharing and Steam activity remain separate.
Private records additionally require a short-lived, human-approved context.
Declining research must still permit ordinary conversation and selected existing
capabilities. No silent expansion on refresh. Capability receipt reports research
permission, never evidence that a private context has been granted.

Session authority separates `public_game_read`, `non_saving_calculate` and
`selected_context_read`. The first two can be used without private selections;
the third requires exact selected resources and ownership. Do not expose a
general SQL/table/URL router or forward a model-supplied path to another API.

## Selected context and enforcement session

One active analysis session per account; **15-minute idle, 30-minute absolute**
expiry. Bind session to owner, AI grant, device, exact game/adapter definition,
approved release/calculator fingerprints, allowed operations and resource set.
Changing any authority binding requires a new session; no cross-session memory.

Private selection happens on a neutral QuestLog owner-authenticated screen:
choose exact builds/Journeys or supported typed account records, then explicitly
approve the displayed selections. The browser may show the owner's selectable
records; the model may not list or discover them. Cross-user/missing records get
the same failure. Return session-specific opaque resource handles to Core, not
legacy capability tokens, raw source IDs or Tracker resource/grant credentials.

For comparisons, bind every selected side separately; never substitute a newest
build, matching name, adjacent game or another Journey. Resolve resource kind
before authorization, keeping R2 legacy/unified Journey identities separate.
Selected-build reads identify their read revision; it is never an editor Save
revision or an approval permit. Changed selections/revisions/releases require
explicit refresh/review rather than mixing projected pages or old calculations.

Admission follows the previously agreed 50 tool calls/session and 25 candidate
items/search. Field pages remain bounded and lossless within the existing native
50-row/512-KiB limits. Add bounded aggregate bytes, computation/time and owner/
system concurrency budgets based on measurements, with explicit unavailability
and circuit breaking. No private calculation/result cache shared between actors.

## Proposed fixed transport (not registered URLs)

Reuse the reviewed direct-origin mTLS workload transport, not its authorization
as a grant of research. Separate bounded research workers from introspection and
activity. No caller-selected host, path, executable, proxy or redirect target.

Proposed operations under a new private `/api/v1/alfador-ai/research/` namespace:

1. `session-request/`: verify the current AI grant, game and requested mode;
   create an expiring browser-review request. No private resource enumeration.
2. `session-status/`: same originating owner/grant/device; pending, denied,
   expired or approved exact authority receipt. Session identity alone is not a
   capability. No newest-session or cross-grant fallback.
3. `execute/`: current grant plus exact session, fixed operation enum and closed
   operation-specific arguments. No generic URL/path or source owner selectors.
4. `end/`: end only that actor's session and cancel pending work; not game/Journey
   mutation or record deletion. User/account/system revocation remains available.

Core never sends AI tokens to public Corvus/Tracker paths. The new Server A broker
reuses the internal native adapters directly after its own research enforcement;
it does not construct a fake Corvus/Tracker principal. Initial/final checks must
fence expiry, revocation, account switch, selection/release changes and delayed
results. Hold no account/grant row lock during network or calculator execution.

## Tool families to expose through the broker

- Public game capability/contract discovery, category/search/record/field paging.
- Installed native calculation/compare operations only, with explicit supported
  game/operation matrix and actual native state validation. Source schema alone
  does not prove a build valid or calculator parity.
- Selected private record/detail/progress, selected saved-build calculations and
  recorded intelligence only within approved context handles. Disable broad
  owner-list and aggregate-trend tools that can read unselected Journeys.
- Bounded public IGDB/reference utilities; preserve stale/unknown metadata.
- No private Steam library/SteamQuest in this initial research permission.
  That feature needs separate purpose-specific consent and a reviewed contract.

Results retain exact game, release/calculator identity, selected resource/read
revision, projection/computation digest, evidence limits and canonical safe
public links. No universal damage-only winner; score casting, offense, defense,
resources, status, stance, load and conditional effects against stated goals.
Uncalled or unsupported tools must not be presented as missing game evidence.

## Required implementation and acceptance evidence

Server A supplies actual closed OpenAPI/request/response schemas, disabled/live
discovery, synthetic fixtures and fixed registration/rollback steps after this
agreement. Existing 11-game/41-operation contracts remain the underlying math
interface, not a complete research-authorization contract.

Implement and test: v1/v2 preservation; v3 partial/declined consent and refresh;
owner/device/grant/kind/game isolation; resource enumeration denial; 15/30-minute
expiry; revision/release changes; replay/idempotency; cancellation/revocation
during work; returned identity/digest binding; bounded data/cost; poisoned records
and injection treated as data; no write/delete route or credential fallback.
Audit safe decisions, timings, volume and breaches for the agreed 180 days;
exclude credentials, raw private records and dictated prose from security logs.

Then Core/Desktop implement compatible protocol/tool planning and verify the
exact packet. Registration stays disabled until their compatibility evidence,
effective transport/logging and owner approval are recorded. Fresh explicit
consent follows. Real owner end-to-end acceptance is separate from source tests.
This document issues no token, creates no context and enables no capability.
