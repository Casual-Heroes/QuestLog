# QuestLog game-agent access matrix

Status: working matrix for owner review. Nothing in this matrix enables an
agent or grants production access.

Alfador update (2026-11-05): see [Step 1 service contract](alfador_service_step1.md)
for dedicated service identity, public build/Journey reads, owner-only proposed
writes and the absolute deletion ban. Earlier Journey-write denials remain the
runtime default until separately reviewed typed operations are implemented.

Created: October 22, 2026. Updated: October 23, 2026.

Companion design: `app/docs/game_agent_enforcement_design.md`.

Session contract: `app/docs/game_agent_session_contract.txt`.

Security contract: `app/docs/game_agent_security_contract.txt`.

Platform baseline: `app/docs/warden_agent_control_plane_decision.txt`.

## Matrix rules

- `Allow` means the capability may appear in the immutable manifest. Every
  invocation still requires the exact workflow, context boundary, resources,
  scopes, tools, lifetime, and authenticated human.
- `Conditional` means a separate human-approved proposal and single-use permit
  are required.
- `Deny` is an enforced prohibition, not prompt guidance.
- Private-resource access always means one or more exact selected references;
  it never means listing or reading all resources owned by the player.
- Build changes use the site's existing build revisions and normal game-specific
  save validation.
- AI assistance is disabled by default. Enabling local adaptive detection does
  not create an agent session or grant access to a build, Journey, or telemetry.
- An agent can analyze and create a proposal. Only the authenticated player can
  approve it, and only the deterministic executor can apply it.
- Phase 1 permits one active Build Agent session per QuestLog account.
- Manual and adaptive session creation both require the master AI setting.
- Follow-ups retain the session's original agent, game, resources, release,
  workflow, authority, and limits. Changing one requires a new session.
- Direct agent-to-agent communication and persistent cross-session AI memory
  are prohibited in Phase 1.
- Every client property, private object, tool call, result, proposal, permit,
  component version, and cumulative resource use remains subject to the
  mandatory security gates in `app/docs/game_agent_security_contract.txt`.

An operation is allowed only when every authority layer agrees:

```text
effective permission =
    authenticated user grant
  intersection agent manifest
  intersection exact selected resources
  intersection game-adapter capability
  intersection approved data release
  intersection current platform policy
```

A denial at any layer is final. Natural-language instructions cannot widen the
intersection.

## Shared permission levels

| Level | Name | Authority | Holder |
| --- | --- | --- | --- |
| 0 | Discover | Read public agent availability and capability descriptions | Player interface |
| 1 | Analyze | Read exact selected context and approved same-game data | Agent session |
| 2 | Compare | Run bounded deterministic calculations and comparisons | Agent session |
| 3 | Propose | Create an immutable before-and-after build proposal | Agent session |
| 4 | Approve | Approve one exact proposal digest | Authenticated player only |
| 5 | Apply | Revalidate and save the approved change as a build revision | Deterministic executor only |

`Analyze only` and `Analyze and propose` control agent authority after the
player starts a session. They are not privacy modes: both require access to the
selected context. Privacy is controlled separately by whether AI assistance is
off, manually invoked, or adaptively offered.

## Proposed agent registry

The owner has selected separate per-game logical agents rather than one
omnipotent game agent. The IDs below are proposed replacements or
specializations of the current generic `game-intelligence` identity. They are
not registered yet.

| Agent | Proposed ID | Namespace | Initial purpose | Readiness |
| --- | --- | --- | --- | --- |
| Elden Ring Build Advisor | `er-build-advisor` | `game:elden-ring` | Builds, boss matchups, progression, affinity and equipment comparisons | Candidate for first controlled pair |
| Elden Ring Reforged Build Advisor | `err-build-advisor` | `game:elden-ring-reforged` | ERR builds, bosses, Fortunes, Enkindling, Curios, affinities and hidden-interaction tests | Generic ERR shadow path exists; split identity not implemented |
| Mortal Shell II Build Advisor | `ms2-build-advisor` | `game:mortal-shell-2` | Weapons, Shells, Tarstones, bosses and progression | Data/tool readiness inventory required |
| No Rest for the Wicked Build Advisor | `nrftw-build-advisor` | `game:no-rest-for-the-wicked` | Builds, items, runes, crafting and encounters | Data/tool readiness inventory required |
| Remnant II Build Advisor | `remnant2-build-advisor` | `game:remnant-2` | Archetypes, weapons, traits, rings, amulets and bosses | Data/tool readiness inventory required |
| Dragon's Dogma 2 Wiki Advisor | `dd2-wiki-advisor` | `game:dragons-dogma-2` | Wiki, vocation, quest, location and encounter guidance | Canonical Warden game key and readiness contract required |
| Future game advisor | Not assigned | New exact namespace | Only after robust data and deterministic tools exist | Denied until separately approved |

## Common capability matrix

| Capability | Base analysis grant | Separate human approval | Default result |
| --- | --- | --- | --- |
| Read approved public data for the agent's game | Required | No | Allow |
| Read one explicitly selected owned build | Exact reference and ownership | No | Allow |
| Read one explicitly selected owned Journey | Exact reference and ownership | No | Allow |
| Read selected session/encounter summary | Exact reference or approved telemetry envelope | No | Allow |
| Search bounded compatible equipment | Approved game, release, filters and result limit | No | Allow |
| Run deterministic calculations | Approved calculator bound to the same release | No | Allow |
| Compare current and proposed loadouts | Selected build revision and bounded candidates | No | Allow |
| Resolve QuestLog database and map links | Same-game public records only | No | Allow |
| Create a canonical build-patch proposal | Exact selected build | No | Allow |
| Apply an unchanged build-patch proposal | Current revision, exact digest and valid permit | Yes | Conditional |
| Read another owned build not selected | None | Not available inside the run | Deny |
| List builds or Journeys | None | Not available to game agents | Deny |
| Read another player's private resource | None | Cannot be approved by requester | Deny |
| Change a Journey | No Phase 1 proposal schema | Not approved | Deny |
| Query the database directly | None | Never | Deny |
| Read files or arbitrary URLs | None | Never | Deny |
| Call another agent or shared memory | None | Never | Deny |
| Change its manifest, limits, tools, or release | None | Deployment governance only | Deny |
| Approve or execute its own proposal | None | Human plus separate executor required | Deny |

## Private-resource matrix

| Resource | Classification | Required binding | Maximum Phase 1 access |
| --- | --- | --- | --- |
| Build | Confidential | Owner, build ID/token, game, current revision | Read exact revision; propose exact patch |
| Journey | Confidential | Owner, Journey ID/token, game | Read progression needed for obtainability |
| Gameplay session | Confidential | Owner, session ID, game | Read bounded encounter evidence |
| Desktop telemetry envelope | Confidential | Opt-in, game, encounter, time window | Read summarized attempts/deaths/area only |
| Public boss | Public | Game key, boss ID, release digest | Read approved profile |
| Public item/catalog record | Public | Game key, category, item ID, release digest | Read bounded fields |
| Map placement | Public | Game key, marker ID, release digest | Resolve player-facing map link |
| Agent audit/incident data | Restricted operational | Monitoring identity | Game-agent access denied |
| Credentials and signing material | Restricted secret | Dedicated platform identity | Agent access denied |

## Per-game tool ownership

Names are proposed contracts. Shared implementation may sit behind them, but
the registered authority remains game-specific.

| Tool family | ER | ERR | MS2 | NRFTW | Remnant II | DD2 |
| --- | --- | --- | --- | --- | --- | --- |
| Approved release read | `er.release.read` | `err.release.read` | `ms2.release.read` | `nrftw.release.read` | `remnant2.release.read` | `dd2.release.read` |
| Selected build read | `er.build.read-selected` | `err.build.read-selected` | `ms2.build.read-selected` | `nrftw.build.read-selected` | `remnant2.build.read-selected` | Not initially proposed |
| Selected Journey read | `er.journey.read-selected` | `err.journey.read-selected` | `ms2.journey.read-selected` | `nrftw.journey.read-selected` | `remnant2.journey.read-selected` | `dd2.journey.read-selected` |
| Boss/encounter evaluation | `er.boss.evaluate` | `err.boss.evaluate` | `ms2.boss.evaluate` | `nrftw.encounter.evaluate` | `remnant2.boss.evaluate` | `dd2.encounter.explain` |
| Equipment search | `er.equipment.search` | `err.equipment.search` | `ms2.equipment.search` | `nrftw.equipment.search` | `remnant2.equipment.search` | `dd2.catalog.search` |
| Requirement validation | `er.requirements.validate` | `err.requirements.validate` | `ms2.requirements.validate` | `nrftw.requirements.validate` | `remnant2.requirements.validate` | Not initially proposed |
| Deterministic calculation | `er.build.calculate` | `err.build.calculate` | `ms2.build.calculate` | `nrftw.build.calculate` | `remnant2.build.calculate` | Not initially proposed |
| Loadout comparison | `er.loadout.compare` | `err.loadout.compare` | `ms2.loadout.compare` | `nrftw.loadout.compare` | `remnant2.loadout.compare` | Not initially proposed |
| Link resolution | `er.links.resolve` | `err.links.resolve` | `ms2.links.resolve` | `nrftw.links.resolve` | `remnant2.links.resolve` | `dd2.links.resolve` |
| Build-patch proposal | `er.build.propose-patch` | `err.build.propose-patch` | `ms2.build.propose-patch` | `nrftw.build.propose-patch` | `remnant2.build.propose-patch` | Not initially proposed |

No tool in this table is considered available merely because a similarly named
view or calculator exists. Each requires a reviewed adapter, schema, release
binding, ownership resolver where applicable, result limits, audit events, and
negative tests.

## Proposal actions

| Agent | Proposed action | Target | Executor requirement |
| --- | --- | --- | --- |
| ER | `er.build.revision.create` | Selected ER build and current revision | Existing ER build save/revision validation |
| ERR | `err.build.revision.create` | Selected ERR build and current revision | Existing ERR build save/revision validation |
| MS2 | `ms2.build.revision.create` | Selected MS2 build and current revision | Existing MS2 build save/revision validation |
| NRFTW | `nrftw.build.revision.create` | Selected NRFTW build and current revision | Existing NRFTW build save/revision validation |
| Remnant II | `remnant2.build.revision.create` | Selected Remnant II build and current revision | Existing Remnant II save/revision validation after readiness review |
| DD2 | None in Phase 1 | None | Read-only wiki/Journey guidance |

Every proposal must include the current revision as a precondition. A stale
proposal is rejected and recalculated; it is never merged silently.

## Adaptive-assistance matrix

| Activity | AI off | Manual help | Adaptive help enabled | May mutate a build? |
| --- | --- | --- | --- | --- |
| Run AI-specific background work | Deny | Deny until invoked | Deny until player accepts help | No |
| Detect repeated deaths locally | Deny for AI purposes | Not required | Allow through bounded event counters | No |
| Notify the player that help is available | Deny | Player opens the feature | Allow after local threshold and cooldown | No |
| Create an agent session | Deny | Player explicitly starts it | Player explicitly accepts the notification | No |
| Send an encounter summary | Deny | Exact invocation envelope | Exact declared fields after acceptance | No |
| Read selected build/Journey | Deny | Short-lived exact resource grant | Short-lived exact resource grant | No |
| Analyze only | Deny | Player-selectable | Player-selectable | No |
| Create a build-patch proposal | Deny | Player-selectable | Player-selectable | No |
| Apply proposal | Deny | Separate exact approval | Separate exact approval | Conditional through executor only |

Adaptive assistance never creates standing read or write authority. Enabling
the detector permits local event counting only. A death threshold may produce
a local notification, but it cannot create a session, upload context, open a
build, or call a model without the player's next explicit action.

## Desktop performance matrix

| Runtime activity | Allowed | Rule |
| --- | --- | --- |
| Reuse an existing death or encounter event | Yes | Event driven; no additional game scan |
| Maintain a bounded local attempt counter | Yes | Constant-size state with debounce and cooldown |
| Run work on the game or rendering thread | No | All assistance work remains out of process and asynchronous |
| Poll a save file every frame | No | No per-frame or high-frequency save scanning |
| Load a complete regulation dataset on the desktop | No | Retrieval and calculation remain server side |
| Run a local language model | No | Model execution remains server side |
| Start analysis at the death threshold | No | Threshold creates only a local invitation |
| Continue under detected resource pressure | No | Suspend or drop noncritical assistance work |
| Send AI network traffic while assistance is off | No | Off means no AI-specific telemetry or model traffic |

Each desktop-enabled game agent must pass an A/B release gate against the
ordinary QuestLog listener. The gate measures average FPS, 1 percent low FPS,
frame-time spikes, desktop CPU, memory growth, disk-read frequency, request
frequency, loading behavior, and long-session stability. Exact numeric budgets
remain to be calibrated from measured ER and ERR baselines; no game advances
on an average-FPS result alone.

## Game-data readiness gate

Before an agent moves beyond `disabled`, its owner must verify:

- canonical game key and unique namespace;
- immutable approved release with manifest and payload digests;
- player-facing item and boss identities;
- deterministic calculator boundaries and explicit unknowns;
- compatibility, requirements, progression, and obtainability data needed by
  its workflows;
- map/database links where claimed;
- private build/Journey ownership resolvers;
- bounded tool schemas and result limits;
- grounding and evidence labels;
- cross-user, cross-game, stale-release, enumeration, expiry, and malformed
  request tests.

If a game lacks enough verified data for a build advisor, it may receive a
narrower read-only wiki advisor or remain disabled. The system must not imply
feature parity.

## Decisions still required

1. Approve the proposed initial IDs and namespaces.
2. Decide risk-based reauthentication and step-up rules for ordinary personal
   build-save proposals. Reauthentication on every reversible revision is not
   assumed.
3. Decide whether players may retain conversation transcripts separately from
   the accepted 180-day enforcement-audit retention period.
4. Complete a focused readiness inventory for each game before approving its
   tool rows.
5. Decide which session authority is preselected in the interface: `Analyze
   only` or `Analyze and propose`. AI availability remains off by default either
   way.
6. Establish measured desktop resource budgets from ER and ERR baseline tests.
