# Server A delegated research broker candidate

> Historical candidate02 notes below. The current controlling operator/Core/
> Desktop instructions and measured state are in `SERVER_A_EXECUTION_PACKET.md`
> and the packet's `acceptance.json` / `SOURCE-IDENTITY.json`. Do not use the
> original uninstalled-state statements below as the current installation receipt.

2026-11-11. **Implemented source and synthetic tests, registration disabled.**
This is not installation, live transport, real-owner acceptance, universal game
parity, or permission to activate research. No production schema installation,
credentials, registration, reload, commit or push accompanies this candidate.

## Recipient and complete broker candidate

**Recipient: Server B / Alfador Core developer.** Desktop separately needs the
authorization/receipt contracts for compatibility and the unlink contract for
its visible Unlink action. Do not treat a Desktop intake packet as the Core
broker source package.

```text
/tmp/questlog-ai-research-broker-server-a-20261111-candidate02.zip
```

This is the complete broker component snapshot: AI source, browser templates,
authorization and broker OpenAPI, operation matrix, fixtures, tests, operator
command, dedicated service/nginx/Gunicorn candidate files and acceptance gates.
It includes standalone Core v3 receipt schema/fixtures for review. Its companion
`.sha256` and internal `MANIFEST.sha256` provide integrity checks. Core's intended
destination is `/home/ryven/alfador-migration/20261111/` on Server B.

This is a QuestLog component candidate, not a standalone installation or a copy
of installed game data. It depends on the existing QuestLog all-game adapters
and approved runtime configuration. No credentials or game archives are bundled.

## Earlier authorization-only snapshot (history, not the broker packet)

```text
/tmp/questlog-ai-v3-authorization-server-a-20261111-candidate01.zip
SHA256 fba83eb7fff6437db35d9a24d58c9b3e2822eca3891eb7af93a70a793079297e
```

26 source/schema/fixture/test/template files plus `MANIFEST.sha256`. This is the
earlier authorization-only snapshot, frozen before the broker additions. It
contains no `.env`, certificate, private key, live account export or credential.
The separate broker candidate supersedes its incomplete-broker status, not its
v1/v2 preservation or v3 explicit-consent boundaries.

## Exact contracts

- `research-authorization.openapi.json`: v3 consent, tokens, introspection,
  activity and proposed Core connection receipt; old versions stay distinct.
- `research-broker.openapi.json`: closed private mTLS envelopes and operation
  argument variants. Native calculation payloads/options are validated by their
  game-specific fixed contract, fetched through `contract`.
- `research-operation-matrix.json`: implemented per-game catalog/calculation and
  selected-resource lanes. This is a source matrix, not enabled-release evidence.
- `research-broker.fixtures.json`: synthetic session/result/errors, no tokens.
- `app/alfador_ai/test_research_*.py`: authorization, session and process tests.

Proposed public discovery after operator installation/reload:

```text
GET /api/v1/alfador-ai/research/manifest/
GET /api/v1/alfador-ai/research/openapi/
```

Private POST routes, **only** on the separate reviewed Unix/mTLS listener:

```text
/api/v1/alfador-ai/research/session-request/
/api/v1/alfador-ai/research/session-status/
/api/v1/alfador-ai/research/execute/
/api/v1/alfador-ai/research/end/
```

Each request is exactly `{ "authorization": { "token", "device_id", "audience" },
"request": <the operation-specific object> }`. These names denote fields, not
literal example credentials. Core uses only the signed-in actor's independent
v3 AI token. No Authorization header, query, cookie, Origin, owner override,
Tracker/Corvus credential or arbitrary URL is accepted. The public Django routes
always reject private operations, including spoofed mTLS headers.

## Session and browser review

`session-request` requires canonical `game`, `mode` (`public` or `selected`) and a
canonical UUID `request_key`. It authenticates the AI actor and checks current
game-hub access and operator-approved release evidence. A pending request lasts
300 seconds. No record list or private context is returned to Core.

The returned `/alfador-ai/research/{session_id}/` is a neutral, authenticated,
CSRF-protected QuestLog review. Public mode grants catalog and non-saving math
only. Selected mode lets the owner add up to four exact typed records across
pages/categories, then approve the displayed selection. Staging records is not
approval and is never exposed as private authority to Core. Choices are bound
to the request, owner-authorized source, kind and full revision; names alone
never select a record. Cancel or a used/stale review cannot approve a session.

One pending/active session per owner across grants. The approved session binds
owner, subject, grant, device, game, release/calculator fingerprints and exact
opaque resource handles. It expires after 900 seconds idle or 1,800 seconds
absolute. Status reads/replays do not extend authority. Changing selection,
game, version or revision requires ending the old session and fresh review.

Owner/device/grant must match on every status, tool and end request. Refresh on
the same grant lineage works; a new grant cannot take over an old session. A
revoked old grant cannot keep the owner's admission slot hostage. Revoke through
the existing AI connections UI if access to the old grant is lost. No automatic
newest-build/Journey/session selection or implicit migration.

## Tools and limits

Public: `search`, `record`, `record-data`, `contract`, `calculate`.
Selected: `selected-record`, `selected-progress`, `selected-calculate`,
`selected-compare`. Each game's matrix reports the actual native supported
calculations. Build comparisons bind each side independently; `audit-compare`
accepts exactly two, other native comparisons up to four. Journey progress reads
are exact selected-Journey children/objectives. Ownership is enforced in the
backing query, not inferred from an ID/handle.

Not exposed: private lists, owner-wide trends, generic SQL/URLs/tools, writes,
deletes, publishing, account administration, Steam libraries, and cross-agent
memory. The existing native boss-wall/run-compare engines join build histories
beyond the selected resource boundary, so **they are explicitly unsupported in
this broker pending a narrow adapter**. Their availability in Corvus does not
authorize them here. Public IGDB/utility-specific lanes also need a separate
bounded broker mapping; no catch-all route is provided.

- 50 admitted calls/session; failed calls count. Search/field pages up to 25.
- 512 KiB maximum response; 8 MiB cumulative accepted responses/session.
- 128 KiB UTF-8 JSON input, no duplicate/unknown envelope or operation fields.
- One in-flight call/session, four global database slots, two dedicated HTTP
  workers. Workload 240/minute, owner/grant 120/minute. Honor Retry-After.
- 20-second computation deadline. Calculation runs in a spawned child, separate
  from authorization transactions, with bounded pipe output. Timeout terminates
  and, if needed, kills/joins it **before capacity is reused**. Linux parent-death
  SIGKILL prevents orphan work if Gunicorn exits. Unconfirmed termination ends
  the session and indefinitely quarantines that slot for operator investigation.
- Dedicated Gunicorn 25-second watchdog, backlog 16, systemd 1-GiB memory bound;
  these transport controls are candidate files, not installed runtime evidence.
- Selected evidence at most 4 MiB/resource and 10,000 rows/progress section;
  larger resources return an explicit capacity error, never silently truncate.

The output is typed **untrusted data**, not executable instructions. It preserves
native metrics/tradeoffs and public QuestLog links while removing owner/credential
fields, capability links and unsafe external URLs. Models must not turn an
uncalled tool into a claim that data is missing, nor assume AR is damage-per-hit.

## Revision, revocation, replay and cancellation

Before admission and before release of results: current AI consent/account,
owner policy, actor binding, session state/deadlines, game-hub access, release
pins and selected-record revisions are checked. No grant/account lock survives
across calculation execution. Changed/revoked/ended authority discards computed
results, stores no successful private reply and returns a safe error.

AI revisions hash the complete native record projection including R2 attachments;
Journey revisions also hash child progress and objective state. This intentionally
invalidates a session when selected private evidence changes. It is not an editor
save revision. Native intelligence with broader dependencies is excluded.

Each execute request includes a canonical UUID `call_key` bound to the exact
request digest. Exact completed retries can return the same actor/session-bound
receipt only after fresh authorization and revision checks. In-progress/failed
calls are never blindly re-executed. Status/error recovery uses the same session;
do not invent an alternate endpoint or swap in legacy credentials.

`end` invalidates the session immediately; ongoing work cannot release results.
Revocation/expiry/account switch also wins final verification. Disconnection
alone is not remote revocation; Core must explicitly end or revoke as appropriate.

Audit records retain safe owner/grant/session correlation, decision/error code,
duration and bytes, never prompt/private content or tokens. Call replies contain
authorized data and must be cleared after session expiry; security metadata has
the agreed 180-day retention. **Prune scheduling/monitoring integration remains
an activation gate**, not a claim that this source schedules jobs. Boundary
violations deny access and end the exact actor-owned session for prohibited tools
or private-handle abuse. No automatic external alerts are configured here.

## Release pinning and rollout gates

`web_ai_research_releases` starts empty. Operator provisioned, independently
verified documents bind canonical game/version, 64-hex data/calculator digests,
and small immutable application manifest/source files (relative `app/` paths,
SHA256, no symlinks). Each admission/final check rehashes those declared files;
unapproved games and changed files fail closed. **A manifest hash alone does not
prove native loader parity**: verify the documents actually bind every active
native data/calculator dependency, immutable release deployment and active-release
switch behavior before registering any game. No guessed release pins are shipped.

`manage_alfador_ai_research install` explicitly backs up and adds policy/session,
pin, call, security and worker-slot tables. It changes no old grants and leaves
registration disabled. It has not been run for this candidate. No enable command
is supplied. `RESEARCH_ROLLOUT_APPROVED` is false in source and database gates
remain mandatory; do not change it to bypass verification.

Remaining activation gates:

1. Review exact candidate and operation matrix, including excluded intelligence.
2. Explicit backed-up schema installation; real InnoDB admission/replay/revoke-
   during-work/concurrent-end tests using disposable rows. Synthetic SQLite
   passes are not this evidence.
3. Validate each native release pin, owner isolation and representative calculator
   parity; bound native/source data and child fingerprints under real workloads.
4. Review/install dedicated research service, nginx mTLS forwarding/stripping and
   Unix permissions; verify effective logging, CA/CRL, timeouts, memory and public
   denial. The source service/snippet/config do not install themselves.
5. Privacy retention cleanup and safe audit monitoring; no raw records in logs.
6. Core/Desktop verify exact v3 authorization/session/result schemas, identity and
   deadlines, scope loss, delayed result rejection, renewal/reconnect and optional
   consent. Review exact compatible builds, then explicit owner-pilot registration.
7. Fresh owner consent and disposable/owned end-to-end acceptance. V1/v2 grants
   remain unchanged. No AI authority is inferred from Tracker/Corvus access.
