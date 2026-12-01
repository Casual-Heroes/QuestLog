# Alfador service identity: Step 1 permission and message contract

Date: 2026-11-05
Status: owner-approved direction, documented contract candidate; NOT implemented,
registered, enabled, or evidence of production enforcement.

This is Step 1 of the agreed eight-step rollout. No schema migration, service
account, credential, permission, user grant, runtime route, or service reload is
created by this document. The companion JSON Schema is a design artifact, not an
OpenAPI advertisement of live endpoints.

## Existing contracts and precedence

Read alongside [the access matrix](game_agent_access_matrix.md),
[enforcement design](game_agent_enforcement_design.md),
[session contract](game_agent_session_contract.txt), and
[security contract](game_agent_security_contract.txt). This supplement updates
only Alfador's service identity, public resource reads, prospective owner-only
Journey changes, and absolute deletion prohibition. Other accepted controls
remain: AI off by default, authenticated QL account, one active AI session per
owner, exact selected private resources, isolated game/release adapters, neutral
human review, single-use execution permits, and 180-day security audit retention.

Earlier Journey-write denials remain the executable default until a typed,
reviewed Journey operation exists. This document is not a generic write grant.
The existing Core recording/CreatorOS integration is a different credential and
audience: this service must never borrow it. This step does not revoke or alter
that separate integration or any existing Desktop/Corvus grant.

## Identity separation

| Identity | Location | Authority |
| --- | --- | --- |
| Debian runtime user `alfador` | Server B | Runs Core; no additional OS rights from this contract |
| Application principal `web-svc-alfador` | Server A | Non-interactive registered workload, disabled until verified |
| Requesting player | Authenticated QuestLog/approved client | Selects context and consents; cannot authorize another owner's private data |
| Logical game agent | Brokered execution context | Analyze/propose through bounded same-game tools only |
| Deterministic executor | Server A | Applies an exact approved change, never model-selected arbitrary code |

The application principal is NOT a regular WebUser or an administrator. No
password, browser session, recovery login, SSO identity, shell, or moderator role.
No automatic population of public profiles, feeds, follows, discovery, XP or
leaderboards. Mods/Admins can inspect the administrative service inventory and
authorized audit view; only authorized administrators manage credentials and
policy. Operational visibility never grants credential visibility.

Authentication answers "which service?"; the owner grant answers "for whom, on
which resource, doing what?" Neither the model nor a submitted owner ID may pick
the effective user. Authentication/delegation is verified by Server A.

## Permission matrix (default deny)

Capability IDs below are proposed exact identifiers, not registered live scopes.
No `*`, namespace wildcards, generic `user`, `write`, or `act-as` permission.

| Capability | Permitted scope | Conditions |
| --- | --- | --- |
| `catalog.read` | Player-facing game data, descriptions, acquisition, icons and map links | Current hub visibility, approved game/release; no source archive or arbitrary file export |
| `calculation.run` | Bounded supported comparisons/calculations | Correct game/release/calculator, declared limits; not persistence |
| `public_build.read` | Currently public build projection | No hidden/deleted owners or capability/share tokens, private fields or revision-history leakage |
| `public_journey.read` | Currently public Journey projection | Only explicitly public progress fields; no private notes, save paths, bindings or tracker tokens |
| `visible_post.read` | Public or requester-visible posts | Respect author restrictions, blocks and existing visibility; deleted/moderation-only content denied |
| `visible_wall.read` | Requester-visible community wall posts | Recheck membership, bans and community ACL; service has no independent membership bypass |
| `visible_schedule.read` | Requester-visible schedules | Public fields only unless existing requester ACL allows more |
| `visible_lfg.read` | Requester-visible LFG listings | No hidden applications, private contact or participant data beyond existing ACL |
| `selected_build.read` | Exact requester-owned selected build | Active owner grant, game and revision binding |
| `selected_journey.read` | Exact requester-owned selected Journey | Active owner grant; minimum required fields |
| `build.propose` | Immutable patch proposal for selected owned build | Not a save; compatible items and editable fields validated |
| `journey.propose` | Typed proposal for selected owned Journey | Separately implemented operation allowlist required; not generic JSON patch |
| `build.revision.apply` | Executor only: exact approved owned build change | Fresh approval/permit, current revision, transaction and final revocation checks |
| `journey.change.apply` | Executor only: exact approved owned Journey change | Reviewed per-operation contract, side-effect isolation, revision/permit checks |

Bounded search/pagination may discover public resources and authorized social
content. The agent cannot list/enumerate private builds/Journeys, including the
requester's other private resources. Resource selection is a separate trusted
human picker, not a model tool. A public-only AI query still needs authenticated
requester context and AI opt-in but need not attach a private build/Journey.

Public visibility is rechecked on every retrieval. Public read never grants
change authority. Own public builds/Journeys still need owner-only write approval.
Raw opaque IDs are not credentials; unauthorized and missing private objects
have the same external response. Aliases resolve before policy checks.

## Hard prohibitions

- Never change another owner's resource, even if public, shared, or supplied by
  ID. Never read another owner's private resource.
- Never delete records, files, history or resources: no hard/soft delete, trash,
  purge, archive-as-delete, batch-delete, cascading delete or destructive restore.
- No deletion via POST/PATCH/action fields, database procedures, side effects or
  alternate endpoints. Blocking HTTP DELETE alone is insufficient.
- No admin, moderation, CreatorOS, publishing, feed/community posting, messages,
  schedules creation/update, LFG creation/join/management, XP, Legacy Rank Points,
  site content/config changes, deployments, identity/scope changes or impersonation.
- No direct SQL, shell, arbitrary filesystem/network fetch, URL-selected tools,
  credential access, direct inter-agent calls or cross-session AI memory.
- No service token accepted as a browser/legacy/Tracker/Core recording credential;
  no fallback to another credential or audience when a request fails.

Removing a weapon from an approved owned loadout is an allowed field edit, not
deleting its catalog item. Marking an objective complete is a typed state change,
not erasing progress/history. Replacement keeps old revisions. Creation, history
restore, imports, save rebinding and ownership/visibility changes remain denied
until separately reviewed. No wholesale clear/reset operation.

Point awards, automatic posts, notifications/publication, archive operations or
other incidental effects of normal site save/Journey handlers must not be
triggered by service writes. Reuse validation/revisions, not forbidden effects.
If effects cannot be separated atomically, that operation stays disabled.
Human website actions and independently governed retention jobs are not bot
permissions; audit expiry does not authorize Alfador to delete anything.

## Request and server-derived contracts

See [strict message schemas](alfador_service_step1.schema.json).

1. A trusted authenticated owner submits `access_request`: one game, workflow,
   mode and up to one exact owned build plus one exact owned Journey. The service
   cannot submit this request to manufacture consent. Unknown/server-owned fields
   are rejected, including nested owner, scopes, release, expiry and approval.
2. Server A validates authentication, AI consent, manifest, resource ownership,
   availability and budgets; then constructs `internal_grant`. Its identity,
   owner, policy, release, capabilities, revisions and times are server-derived.
   A reference to authenticated consent is required. The schema is not proof
   of that consent or authorization.
3. The model receives minimized tool descriptions/data, never credentials or
   the internal grant. An opaque `session_id` alone cannot authorize a request.
   The broker retrieves trusted session state and reauthorizes each invocation.
4. `tool_request` permits only the read/calculate/propose capabilities above.
   The example schema requires a typed adapter-specific `arguments` object;
   every live adapter must replace its placeholder with a closed schema before
   registration. An adapter not registered is denied.
5. Approval happens outside chat on the neutral authenticated review surface.
   The separate executor verifies `execution_permit`: exact resource, current
   revision, proposal and changes digests, owner, session, consent, game release,
   policy, manifest version, action and expiry. The model cannot issue, approve
   or consume permits. Use existing revisions and preserve full history.

The schema fixes the known AI session bounds: 900s idle, 1800s absolute, at most
50 tool calls and 25 candidates per search. Only successful authorized work resets
idle time. The broker must additionally enforce measured byte/token/cost/time,
concurrency and retry limits; missing budget configuration denies activation.
Permit lifetime is server-configured, short-lived and cannot outlive the session.
Long-lived service credential lifetime is a separate Step 2/credential decision,
not inferred from these AI session limits or previous recording credentials.

JSON Schema checks shape only. The server must validate the relationships:
owner/resource equality; exact grant match; public ACL; immutable game/release;
capability intersection; proposed operations; issuance < expiry; absolute/idle
deadlines; active consent and revocation; permit digest equality and single-use
atomic consumption. No request can choose its own rights by matching a schema.

Tracker synchronization remains independent of AI consent and of this service
audience. Future typed sync operations need their own explicit consent and
device-bound contract, not an AI execution permit or general service-write key.

## Adversarial content, monitoring and audit

Treat posts, walls, database text, retrieval results and model output as untrusted
data. All tool calls and proposed changes pass deterministic enforcement outside
the model. Detection is defense in depth, never proof that text is safe.

Confirmed tool/scope abuse stops the affected run and revokes its temporary
authority; audit and alert the owner/operator safely. Suspected injected content
is quarantined and excluded from tool instructions. One malicious public post
must not give its author a global service kill switch. No claim of perfect
injection detection or OWASP certification.

Audit service ID, credential record reference (not value/hash), requesting owner,
game/agent/version, session/grant, resource, action, decision/reason, approval and
permit reference, revision before/after, result, duration, volume and correlation
ID. Audit both denials and successes; retain security metadata for 180 days under
existing hold/access policies. Do not log authorization headers, codes, tokens,
share tokens, raw private payloads or full prompts. Rate-limit/aggregate alerts
without discarding security evidence. Service/global/user/session kill switches
and audit-health gates are required before writes activate.

## Current implementation evidence and gaps

- `app/lfg/lfg_api_auth.py`: API tokens currently bind `web_api_clients` to a
  WebUser owner. Not a dedicated service-principal/delegation implementation.
- `app/corvus_gateway/auth.py`: exact Corvus read/calculate scopes and actor
  override rejection. No proposed service write scopes are accepted there.
- `app/alfador_tracker/protocol.py`: independent Desktop client/audience, build
  edit and Journey lifecycle scopes. They must not be copied onto Core.
- `app/questlog_web/helpers.py` and admin audit views do not exclude hidden users.
  Corvus request metadata uses logger `extra`; the current console formatter
  does not expose those attribution fields. Durable service audits plus their
  authorized presentation remain implementation work, not a completed control.

Do not extend a broad generic actor override or give Alfador moderator/admin
membership. Implement explicit service/delegation validation and typed broker
operations while preserving existing clients. Endpoint paths, storage layout,
credential issuance/rotation and migrations belong to later steps.

## Acceptance matrix for subsequent enforcement tests

| Case | Required result |
| --- | --- |
| Own selected private build/Journey, valid grant | Allow exact read only |
| Same owner, different unselected private resource | Deny without resource discovery |
| Other owner, public build/Journey | Public projection read only |
| Other owner, private resource or any change | Deny |
| Resource becomes private / membership revoked after first read | Next read denied; cached response not reused |
| Guessed owner, client, game or server fields | Reject; no grant issued |
| Missing/bad AI consent or service-only private request | Deny |
| Delete/soft-delete/erase/reset encoded in any method | Deny; no state change |
| Proposal without approval / model-created permit | Deny |
| Approved own edit with stale revision | Conflict; no partial history or update |
| Replayed permit / simultaneous save | Atomic single winner or rejection |
| Revoke/expire after analysis and before commit | Roll back; deny final write |
| Save/Journey path awards points or creates public post | Deny/roll back; operation unavailable |
| Forged recording/Tracker/legacy authority | Deny; no fallback |
| Injection/tool abuse / excessive budgets | Contain affected run, audit safely |
| Hidden service identity | Invisible publicly, inspectable to Mods/Admins |

Step 1 exit: matrix and closed message shapes documented; examples and rejection
cases validate as design artifacts. This does not satisfy authorization tests.

Validation: 11 design-contract tests passed on 2026-11-05. Reproduce with:

```bash
chwebsiteprj/bin/python -m unittest app.test_alfador_service_contract -v
```

These tests run locally without production database access or token issuance.
They deliberately show that a shape-valid owner/time can still be unauthorized;
schema validation is not a replacement for the subsequent enforcement tests.

Next is Step 2: review the dedicated storage/migration plan and backup procedure,
then implement an initially disabled service identity. Do not issue credentials,
advance to owner grants, or enable a pilot as an implicit part of this step.
