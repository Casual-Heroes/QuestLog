# QuestLog game-agent enforcement design

Status: working design, not approved for production activation.

Alfador service supplement (2026-11-05):
[Step 1 permission and message contract](alfador_service_step1.md). This defines
the agreed service/owner separation and no-deletion rule; it does not activate
the service or replace existing client authentication.

Created: October 22, 2026. Updated: October 23, 2026.

Companion contracts:

- `app/docs/game_agent_access_matrix.md`
- `app/docs/game_agent_session_contract.txt`
- `app/docs/game_agent_security_contract.txt`

Owner direction: build a reusable enforcement layer first, then place separate
game agents inside it. The first planned agents cover Elden Ring, Elden Ring
Reforged, Mortal Shell II, No Rest for the Wicked, Remnant II, and Dragon's
Dogma 2. Additional games require a separate data-readiness decision.

## Relationship to the Warden control plane

This design extends the accepted
`app/docs/warden_agent_control_plane_decision.txt`. It does not create a second
agent platform.

The existing Warden foundation remains authoritative for:

- immutable agent manifests and definition digests;
- deny-by-default tools, connectors, scopes, and network access;
- authenticated, bounded, human-requested invocations;
- context boundaries and isolation partitions;
- approved game-data snapshots and exact game namespaces;
- encrypted job payloads and stateless workers;
- proposals, human approval, single-use permits, and deterministic execution;
- append-oriented audit evidence, quarantine, and emergency stop.

Game-agent work supplies per-game identities, adapters, resource resolvers,
calculators, proposal schemas, and player-facing workflows to that control
plane.

## Phase 1 decision

Phase 1 is the enforcement layer and its independently testable contracts. It
is not a prompt, chatbot, desktop detector, or production agent activation.

The platform must remain secure when a model is absent, incorrect, hostile, or
compromised. A prompt is never an authorization boundary.

## Accepted design decisions

The owner has accepted these design directions for Phase 1:

- AI assistance is off by default and requires an explicit player action to
  enable or invoke.
- The system must not become a background AI scanner merely because the desktop
  application or ordinary Journey tracking is running.
- Manual and adaptive assistance remain separate consent modes.
- Adaptive struggle detection runs locally and produces an invitation. It does
  not start an agent, upload context, or open a private resource by itself.
- The player chooses the exact build or Journey, encounter, and session
  authority before analysis begins.
- Agents may analyze and prepare proposals. They cannot approve or directly
  save their proposals.
- The player approves one exact proposal; a separate deterministic executor
  applies it through the site's existing build-revision system.
- ER and ERR are the first pair. They share logical tool contracts while using
  isolated namespaces, releases, adapters, calculators, and caches.
- All desktop assistance is event driven and server analyzed. It must pass a
  measured FPS and resource-usage gate before release.
- Phase 1 permits one active Build Agent session per QuestLog account.
- The master AI setting must be enabled before either a manual or adaptive
  session can begin.
- Follow-up conversation remains inside the original session boundary. A
  change to game, resources, encounter, agent, workflow, or authority requires
  a new session and fresh consent.
- Object, property, and function authorization; replay and stale-state safety;
  resource and cost containment; provenance; tool isolation; exfiltration
  resistance; supply-chain integrity; and audit integrity are mandatory Phase 1
  release gates.
- Phase 1 prohibits direct agent-to-agent communication and persistent
  cross-session AI memory.
- Proposal approval occurs only on a separate neutral review surface, never
  inside agent conversation.
- Respecs, unavailable items, broad rewrites, unresolved calculations, and
  theme-breaking changes require proposal-specific risk acknowledgement.
- Enforcement audit metadata and security events are retained for 180 days;
  full conversations and private game records are governed separately.

These are design decisions, not production activation or proof that the
corresponding controls have been implemented.

## Decision record

| Date | Decision | Status |
| --- | --- | --- |
| October 22, 2026 | Build one independently testable enforcement layer before prompts or production agents | Accepted design direction |
| October 22, 2026 | Use separate logical agents and namespaces for ER, ERR, MS2, NRFTW, Remnant II, and DD2 | Accepted design direction |
| October 22, 2026 | Give agents no direct database, filesystem, arbitrary network, or product-write access | Accepted design direction |
| October 22, 2026 | Allow an agent to analyze and propose, but reserve approval for the player and application for a deterministic executor | Accepted design direction |
| October 22, 2026 | Apply approved build changes through QuestLog's existing revision system | Accepted design direction |
| October 23, 2026 | Make all AI assistance opt-in and off by default | Accepted design direction |
| October 23, 2026 | Keep adaptive struggle detection local and require another player action before sharing context or starting analysis | Accepted design direction |
| October 23, 2026 | Keep expensive regulation analysis, calculations, and model execution off the gaming desktop | Accepted design direction |
| October 23, 2026 | Require an ER and ERR FPS and resource-usage gate before desktop adaptive assistance is released | Accepted design direction |
| October 23, 2026 | Permit one active Build Agent session per QuestLog account during Phase 1 | Accepted design direction |
| October 23, 2026 | Require the master AI setting before manual or adaptive session creation | Accepted design direction |
| October 23, 2026 | Keep follow-ups inside the original session scope and require a new session for scope changes | Accepted design direction |
| October 24, 2026 | Make the eight security groups in the adversarial-input contract mandatory Phase 1 release gates | Accepted design direction |
| October 24, 2026 | Prohibit direct inter-agent communication and persistent cross-session AI memory in Phase 1 | Accepted design direction |
| October 26, 2026 | Permit proposal approval only on a separate neutral review surface outside agent chat | Accepted design direction |
| October 26, 2026 | Require proposal-specific acknowledgement for respecs, unavailable items, broad rewrites, unresolved calculations, and theme-breaking changes | Accepted design direction |
| October 26, 2026 | Retain enforcement audit metadata and security events for 180 days, separate from conversation retention | Accepted design direction |

## Enforcement invariants

1. Every logical game agent has a unique workload identity and immutable
   manifest version.
2. Every game uses an exact canonical namespace. ER and ERR never share an
   isolation partition, cache key, calculator binding, or approved release.
3. An agent has no direct database, filesystem, arbitrary network, or product
   write access.
4. Private context is limited to exact resources selected by the authenticated
   player. Ownership is checked server-side for every retrieval.
5. Access to one selected build or Journey does not imply access to the
   player's other resources.
6. Public game data is retrieved only through the approved release and the
   selected game's adapter.
7. Tool calls are deny-by-default, schema validated, size limited, timed,
   attributed, and audited.
8. Natural-language instructions can narrow a request but cannot widen scopes,
   tools, resources, lifetime, game, or data classification.
9. Agents may analyze and propose. They cannot approve or directly persist
   their own proposals.
10. A mutation requires an exact human-approved proposal, current-state
    preconditions, a short-lived single-use permit, and a deterministic
    executor.
11. A build mutation uses QuestLog's existing immutable build-revision system.
    This project does not create a second revision or undo mechanism.
12. Missing or mismatched data fails closed. No agent falls back to model
    memory, a similar game, an older release, or guessed calculations.
13. AI assistance defaults to off. Off means no AI-specific agent session,
    background analysis, telemetry upload, model request, or network traffic.
14. Enabling local adaptive detection does not grant private-resource access.
    Every analysis requires a new short-lived context grant after the player
    accepts help.
15. Desktop detection performs no per-frame scanning, local model execution, or
    full regulation analysis and cannot run synchronously on a game thread.

## Effective authorization decision

The policy engine calculates effective authority as an intersection rather
than accepting a scope supplied by the model or client:

```text
effective permission =
    authenticated user grant
  intersection immutable agent manifest
  intersection exact resource grant
  intersection game-adapter capability
  intersection approved data-release binding
  intersection current platform policy
```

The authenticated user grant identifies what the player requested. The agent
manifest defines the maximum authority that agent version can ever exercise.
The resource grant names exact private objects. The adapter and release binding
prevent cross-game or stale-data execution. Current platform policy can revoke
or narrow access through expiry, quarantine, or a kill switch. A denial from
any layer stops the call before data retrieval.

## Logical architecture

```text
QuestLog site or desktop app
        |
        v
authenticated invocation and consent service
        |
        v
context-boundary and temporary-grant builder
        |
        v
Warden policy enforcement and retrieval broker
        |                         |
        |                         +--> audit, detection, quarantine
        v
per-game tool facade
        |
        +--> approved public game-data snapshot
        +--> exact authorized private resources
        +--> deterministic game calculator
        |
        v
isolated agent runtime
        |
        v
grounded answer or canonical proposal
                                  |
                                  v
human review -> approval verifier -> one-time permit
                                  |
                                  v
deterministic build executor -> existing build revision
```

The agent runtime, approval verifier, and executor retain separate service
identities and credentials. The agent has no route to the executor.

## Per-game identity model

The current source catalog contains one generic `game-intelligence` identity.
The target design uses separate logical agents so ownership, telemetry,
quarantine, limits, and release bindings can be enforced independently.

Shared code is allowed behind namespaced facades. Shared authority is not. For
example, ER and ERR may call a common comparison library, but their registered
tools remain distinct:

```text
er.build.read-selected
er.boss.evaluate
er.loadout.compare

err.build.read-selected
err.boss.evaluate
err.loadout.compare
```

This also satisfies the existing catalog rule that two agents cannot own the
same scope, tool, proposal action, or event prefix.

## Data classes

| Class | Examples | Agent access rule |
| --- | --- | --- |
| Public approved game data | Items, bosses, maps, formulas, compatibility | Exact game and approved release only |
| Player confidential | Selected build, Journey, progression, session evidence | Exact resource grant plus server-side ownership |
| Local telemetry summary | Encounter, attempts, deaths, current area | Opt-in, bounded summary; raw local files are not uploaded |
| Operational security data | Agent decisions, denials, limits, incidents | Monitoring services only; game agents cannot read it |
| Restricted secrets | Credentials, provider keys, signing keys | Never available to an agent |

Private context is assembled independently for each invocation and expires
with it. Audit records retain identifiers, decisions, sizes, digests, and
timings rather than complete private build snapshots.

## Invocation and consent modes

### AI off

AI assistance is disabled for existing and new players until they opt in. In
this state, QuestLog creates no AI session, performs no AI-specific telemetry
collection or build analysis, calls no model, and sends no AI-specific network
traffic. Ordinary non-AI Journey tracking remains governed by its own separate
player settings.

### Manual help

The player explicitly selects a build or Journey, an encounter or objective,
and an approved workflow. The server derives the human identity and ownership;
the client cannot supply a trusted user ID.

The player also selects the session authority:

- `Analyze only` permits explanations and recommendations;
- `Analyze and propose` additionally permits an immutable build-patch proposal.

Both modes read the selected context. The privacy boundary is whether a session
exists and what exact resources it contains, not whether proposal creation is
enabled.

### Adaptive help

The player may separately enable Adaptive Build Help. The desktop app then
calculates struggle thresholds locally from bounded events that it already
observes, such as encounter identity and death count. Crossing a threshold may
display a notification such as `Help me with this encounter`; it cannot create
an agent session or send context to QuestLog.

If the player accepts, the app displays the proposed context: game, selected
build or Journey, encounter, summarized attempt window, and player constraints.
The player confirms those resources and the session authority. QuestLog then
creates the same short-lived grant used by manual help.

The player can disable Adaptive Build Help globally or suppress it for one
game, Journey, or encounter. Disabling it stops new detection for AI purposes,
revokes active agent sessions created through that mode, and prevents new
context uploads.

### Proposal and save

An agent recommendation can become a canonical build patch. The player may
review it, try the recommendation in game, approve all or selected changes, or
reject it.

Approval binds:

- proposal, agent, agent version, and definition digest;
- authenticated human;
- exact build and current revision;
- exact canonical patch and proposal digest;
- game key and approved data-release digest;
- preconditions and expiration.

Any changed field invalidates approval. The executor revalidates ownership,
revision, game rules, item compatibility, stat legality, permit lifetime, and
single-use state. It then calls the existing game builder's normal save path,
which creates the next build revision.

The required approval strength for an ordinary personal build revision is an
open product-security decision. The accepted Warden baseline uses WebAuthn for
state-changing proposals; this design does not silently weaken that decision.
The player-facing save-button ceremony must be resolved before mutation is
implemented.

## Session lifecycle and limits

The normative creation, response, lifecycle, transition, audit, error, and test
requirements are defined in `app/docs/game_agent_session_contract.txt`.

An agent session begins only after the player starts manual help or accepts an
adaptive-help invitation and confirms the context. The initial policy baseline
is a 15-minute idle timeout and a 30-minute absolute timeout. Expiry cannot be
extended by the model.

Each session binds:

- authenticated requesting user;
- one agent ID and immutable definition digest;
- one canonical game namespace and approved data release;
- exact selected build, Journey, and encounter references where applicable;
- allowed workflows and tool names;
- `Analyze only` or `Analyze and propose` authority;
- input, output, candidate, runtime, and tool-call limits;
- creation, idle-expiry, absolute-expiry, cancellation, and revocation state.

The initial tool baseline limits a run to 50 tool calls and 25 candidates per
bounded equipment search. Those numbers are policy defaults for design and
testing, not a promise that every workflow needs or receives the maximum.

A session ends when the player selects `End access now`, signs out, revokes the
feature, disables the relevant adaptive mode, changes the selected resource,
reaches either timeout, triggers quarantine, or encounters an independent kill
switch. Ending a session invalidates its temporary grants and pending model
tool calls. Existing immutable audit evidence remains governed by the separate
retention policy.

The interface must show when an agent session is active, which resources it can
access, its authority level, and a direct control to terminate access.

## Tool-broker contract

Every game tool must declare:

- owning agent and semantic version;
- canonical game key and namespace;
- input and output schemas;
- permitted data classifications;
- required scopes and resource-reference types;
- maximum rows, bytes, runtime, and calls;
- approved release requirements;
- evidence and calculation provenance;
- error behavior and fail-closed conditions;
- audit event types.

Search tools return bounded candidates, not complete raw datasets. Calculation
tools return deterministic results and explicit exclusions. The model receives
only the fields needed for the selected workflow.

## Desktop performance contract

The desktop application detects candidate assistance moments; it does not
perform AI reasoning. Regulation retrieval, build calculations, candidate
ranking, and model execution remain on QuestLog servers after consent.

Desktop assistance must be:

- event driven rather than frame driven;
- asynchronous and outside the game or rendering thread;
- inactive when AI assistance is off;
- limited to bounded counters and small encounter summaries;
- debounced and protected by notification cooldowns;
- suspended during loading, game unresponsiveness, or resource pressure;
- able to drop noncritical assistance work without affecting ordinary tracking;
- prohibited from continuously scanning saves, process memory, or regulation
  data for AI purposes.

Before desktop assistance is enabled for a game, an A/B test compares the game
with the ordinary QuestLog listener against the same setup with Adaptive Build
Help enabled. The release evidence includes:

- average FPS and 1 percent low FPS;
- frame-time distribution and spikes;
- QuestLog desktop CPU use and idle behavior;
- bounded memory use and long-session growth;
- disk-read and network-request frequency;
- startup and loading-time behavior;
- behavior when the game or desktop is under resource pressure.

The release gate requires no meaningful gameplay regression. Exact budgets will
be set from measured ER and ERR baselines. Average FPS alone cannot satisfy the
gate because intermittent frame-time spikes can remain player-visible.

## Shared authority levels

| Level | Name | Permitted result | Principal |
| --- | --- | --- | --- |
| 0 | Discover | Public capability descriptions | Player interface |
| 1 | Analyze | Grounded answer over exact selected context | Agent session |
| 2 | Compare | Bounded deterministic comparisons | Agent session |
| 3 | Propose | Immutable before-and-after proposal | Agent session |
| 4 | Approve | One exact proposal digest | Authenticated player |
| 5 | Apply | Validated build revision | Deterministic executor |

The agent runtime has no Level 4 or Level 5 credential. Human approval does not
temporarily upgrade the agent; it creates a single-use permit for the executor.

## Evidence contract

Every delivered game answer identifies:

- agent and definition version;
- canonical game key;
- approved game-data release and payload digest;
- selected private-resource references without leaking them publicly;
- grounding records used;
- deterministic calculations used;
- excluded or unavailable mechanics;
- classification of each material claim as verified data, deterministic
  calculation, player observation, or hypothesis requiring an in-game test.

An answer grounded in another user, game, release, workspace, or invocation is
rejected before delivery.

## Behaviour monitoring and response

The normative prompt-injection, untrusted-input, XSS, SQL-injection, SSRF,
CSRF, informed-approval, and adversarial-test requirements are defined in
`app/docs/game_agent_security_contract.txt`.

The enforcement layer records every permitted and denied tool decision. It
detects:

- cross-user, cross-resource, cross-workspace, or cross-game access;
- unregistered tools, connectors, proposal actions, or event prefixes;
- access after expiration, cancellation, revocation, or definition change;
- enumeration, wildcard use, excessive candidates, or unusual output volume;
- repeated denials or malformed tool calls;
- unapproved network activity or manifest deviation;
- attempts to execute without an exact valid permit;
- game-data or calculator release mismatches.

Deterministic policy can deny a request, terminate a run, quarantine one agent
version, revoke its credentials, or activate the independent emergency stop.
The agent cannot suppress or adjudicate its own incident.

## Delivery steps and status

| Step | Deliverable | Current status |
| --- | --- | --- |
| 1 | Enforcement design and Agent Access Matrix | Core design documented; remaining decisions listed in matrix |
| 1a | Agent session creation and lifecycle contract | Accepted design documented; implementation not started |
| 1b | Adversarial input and informed approval contract | Security scope accepted; implementation parameters remain |
| 1c | Tool-call enforcement contract | Next design step after security decisions |
| 2 | Reconcile generic Game Intelligence with per-game logical identities | Not started |
| 3 | Inventory and approve each game's data/tool readiness | Not started |
| 4 | Register namespaced read tools and negative authorization tests | Not started |
| 5 | Deliver one read-only grounded ER/ERR workflow through Warden | Partial generic/ERR shadow foundation exists |
| 6 | Define canonical build-patch proposals against existing revisions | Not started |
| 7 | Resolve human approval strength and deterministic save executor | Not started |
| 8 | Add site read-only agent interface | Not started |
| 9 | Add desktop manual assistance | Not started |
| 10 | Add opt-in local struggle detection and adaptive analysis | Not started |
| 10a | Establish ER/ERR desktop FPS and resource baselines | Not started |
| 11 | Promote additional game agents only after readiness gates | Not started |

Completion of documentation does not enable an agent, install a schema, change
production data, register a model credential, start a worker, or deploy a UI.

## Phase 1 completion gate

Phase 1 is complete only when:

- the access matrix has an owner decision for every proposed agent and scope;
- per-game identities and namespaces have no ownership collisions;
- allow and deny behavior is implemented without a model;
- private resource ownership is checked for every retrieval;
- approved game-release binding fails closed;
- expiration, revocation, enumeration, prompt-injection, cross-game, and
  cross-user negative tests pass;
- XSS, SQL injection, SSRF, CSRF, malformed-input, and approval-integrity tests
  pass without relying on model compliance;
- authorization substitution, replay, stale-state, resource-exhaustion,
  poisoning, confused-deputy, exfiltration, unsafe-file, supply-chain,
  audit-integrity, Unicode-spoofing, and failure-containment tests pass;
- no direct inter-agent communication or persistent cross-session AI memory is
  reachable;
- audit, quarantine, and emergency-stop evidence is produced;
- no enabled agent, model call, background detector, or mutation is required to
  prove the controls.
