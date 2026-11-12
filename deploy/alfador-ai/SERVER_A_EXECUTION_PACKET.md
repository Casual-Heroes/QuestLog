# Server A execution packet — research, Tracker and FFXIV

2026-11-11. This is the controlling handoff. Earlier candidate01/candidate02 and
extension-only notes are historical. Read `acceptance.json` and
`SOURCE-IDENTITY.json` in this packet for its exact source and measured state.
Do not infer production activation from a schema, test, source file or ZIP.

## Who receives this

| Recipient | Required work and artifact |
| --- | --- |
| Server A operator (Ryven) | Install/reload the reserved research listeners below; return the verifier receipt. No credentials in chat. |
| Server B / Core developer | Receive the entire ZIP, not just the authorization JSON. Implement the closed broker/session contract and return compatibility evidence. |
| Windows Desktop developer | Use Tracker OpenAPI/unlink/retry contracts and the independent v3 receipt. Keep private selection controls disabled pending the Core agreement. |
| FFXIV add-on developer | Typed opted-in local observations only. Use the capability matrix to distinguish reference, provider reports and verified account state; no API credentials or game automation. |

Intention: the assistant explains QuestLog's evidence and server calculations.
Tracker remains independently usable without AI. Research consent alone does
not expose private builds, Journeys or FFXIV records. Exact private selections
need separate browser approval and a contract agreed with Core first.

## Completed on Server A versus remaining operator work

- Research schema: installed disabled after a verified private SQL backup. No
  existing grant elevation, token issuance or Journey mutation.
- InnoDB: actual concurrent admission/replay/call/end/revocation/revision tests
  passed on uniquely named disposable tables; synthetic auth/native adapters,
  real broker SQL/locks/final checks. Cleanup verified. Not real-owner acceptance.
- Transport fixtures: real loopback HTTP cancellation with both work slots busy;
  cancelled results withheld while another actor remains unaffected. Separate
  ephemeral nginx/certificate tests cover mTLS/header stripping. These are NOT
  installed-origin transport acceptance.
- Two calculation HTTP workers and two reserved control workers use different
  Unix sockets. `end` has its own rate bucket so calculation limits cannot
  prevent cancellation. Worker termination remains bounded and quarantined if
  unconfirmed; no capacity reuse until termination is confirmed.
- Pruning is integrated with the existing AI prune job: expired/ended private
  responses and selection material scrubbed in bounded batches, security events
  and session tombstones retained at most 180 days plus batch scheduling lag.
  Unconfirmed worker leases are never released by cleanup. Audit-write failures
  emit only a fixed diagnostic and correlation ID, not request/SQL content.
- Research registration and private-selection agreement gates remain false.
  Core/Desktop compatibility and authenticated owner acceptance are not claimed.
- Root transport installation could not run from the agent: non-interactive sudo
  requires the operator's password. Enter it only in your own Server A terminal;
  do not send it to any developer or include it in this packet.

## Server A operator: install and verify

Run in `/srv/ch-webserver` on Server A. Use the reviewed source revision named
in the ZIP. Do not extract `source/` over a live checkout or reset unrelated work.
Existing application `.env`, database configuration, mTLS CA/CRL and certificate
identity remain unchanged; no new password/token/Steam key is needed.

The additive schema has already been installed. On a replacement server only,
run the backed-up installer explicitly before the checks:

```bash
chwebsiteprj/bin/python manage.py manage_alfador_ai_research install
chwebsiteprj/bin/python manage.py manage_alfador_ai_research verify-mysql
chwebsiteprj/bin/python manage.py manage_alfador_ai_research pin-releases
```

`pin-releases` provisions ER/ERR and the local FFXIV catalog inventory while
registration is off. It does not certify an unknown FFXIV game patch. It pins
the full local native source/data inventory, not just release labels; bytes are
verified before/following work and actual worker file opens are constrained to
that inventory. No data archives or private database rows go to Core. Re-run
after a deliberate native code/data update while research remains disabled.
Do not enable a game that fails pin validation or latency acceptance.

Install root-owned service/nginx files (no reload occurs inside the installer):

```bash
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/install_alfador_ai_research.py --install
```

Continue only if it reports `installed_not_reloaded`. Retain its private backup
receipt, checksum and printed `rollback_command`. It verifies existing mTLS,
logging receiver, service identity, nginx syntax and systemd units; it refuses
unexpected policy, conflicting files or concurrent edits instead of overwriting.

Then the operator runs:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now questlog-ai-research.service questlog-ai-research-control.service questlog-ai-prune.timer
sudo systemctl restart casualheroes
sudo systemctl restart questlog-tracker-stream.service
sudo systemctl reload nginx
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/verify_alfador_ai_research.py
```

The site restart loads discovery, v3 source and unlink/read handlers. The Tracker
sidecar restart loads safe stream error codes; it does not reset Journey data.
The verifier checks current logging/worker drainage, exact installed candidates,
service/socket protection, disabled origin discovery and no-certificate denial
on all four private research routes. It changes no registration or credentials.
If old nginx workers are draining, re-run verification after they finish; do not
disable logging controls. No positive Core grant acceptance is inferred.

## Server B / Core developer: transport and implementation

Read `research-broker.openapi.json`, `research-authorization.openapi.json`,
`core-v3-receipt.schema.json`, fixtures, operation matrix and FFXIV matrix from
THIS ZIP. Use the existing Core workload certificate/private key and the actor's
own independent v3 grant. No Tracker, Corvus, cookie or pilot-owner fallback.

The broker is fixed POST paths under `/api/v1/alfador-ai/research/`: request,
status, execute and end as named exactly in OpenAPI. Outer JSON is exactly
`authorization` plus `request`. Authorization contains token/device_id/audience;
it never contains owner/user/Steam IDs. Tokens never enter model context, logs,
browser URLs or handoff receipts. Do not forward arbitrary headers or URLs.

For an origin transport probe on Server B, use the existing reviewed certificate
and key paths below only if those remain the installed paths. This deliberately
incomplete-schema probe contains no user credential:

```bash
sudo curl --noproxy '*' --silent --show-error --include \
  --resolve questlog.casual-heroes.com:443:192.168.1.154 \
  --cert /tmp/core-server-b.crt \
  --key /etc/alfador-core/mtls/client.key \
  --header 'Content-Type: application/json' \
  --data '{"authorization":{},"request":{}}' \
  https://questlog.casual-heroes.com/api/v1/alfador-ai/research/end/
```

Expected with a recognized, valid workload certificate: safe JSON 400, never
game data. Without a certificate: 403. A 503 is NOT acceptance. Direct origin
resolution is necessary for the existing mTLS architecture: Cloudflare's TLS
termination does not forward the original workload client certificate. Do not
disable certificate verification or expose the Unix listeners on TCP.

Core must agree the exact session/browser selection contract BEFORE Desktop
builds selection controls. Return an explicit agreement/compatibility receipt,
not a new proposed endpoint. Implement actor-owned sessions, strict scope and
receipt versions, same-grant refresh, explicit end, late-result fences, bounded
tools and objective-aware native calculation synthesis. Honour errors and
Retry-After; never retry an admitted failed/in-flight call with a new key.
Return v1/v2 preservation, v3 partial consent, cancellation/revocation and
cross-owner tests against this exact source/schema digest.

## Desktop developer: fix the wait banner and complete the Tracker loop

The investigated Server A window contains an items read rejected with
`409 revision_conflict` immediately after tracking started, plus earlier
`enrollment_required_for_this_device`. No 429 was found in the inspected
application audit/access window. That does not prove a proxy/other request never
returned 429; retain the actual endpoint/status/error/request-ID for diagnosis.

- 409 revision_conflict: discard the partial collection snapshot, fetch current
  state, and restart page zero with that exact progress_revision. Keep every
  following page bound to it. Bound retries; show a synchronization message if
  gameplay changes again. Do not display a rate-limit countdown for this code.
- Enrollment-required: display the exact link/recovery state. Never turn it into
  a wait countdown, silently transfer, clear save locks or require unrelated login.
- 429: honour Retry-After. New stream codes distinguish connection/owner capacity
  from rate_limited; 503 distinguishes provider busy/timeout. Closed SSE requires
  a newly authorized snapshot. Keep last received data explicitly stale; do not
  animate idle server clocks as fresh authority.
- Read unlink contract: owner confirmation retires the exact binding, records
  durable unlink evidence and disarms it. New enrollment is fresh approval, not
  resurrection of an old receipt. Preserve all Journey totals/history/builds.
- Manual tracking actions, heartbeat, events and collection pages use their
  existing exact granted scopes, revisions and idempotency. Reads never arm.
- AI remains separate: v3 optional unchecked research can be declined while
  conversation works. Private selection stays disabled until Core agrees the
  broker contract. Research never enables local observation sharing or writes.

Return measured gameplay event -> Server A ingestion -> authoritative Desktop
display latency, independently advancing active clocks, reconnect/stale behavior,
refresh/revoke, unlink/re-enroll and unchanged save locks. Synthetic tests and
successful read-only GETs do not constitute this owner acceptance.

## FFXIV developer and known limitations

Read `ffxiv-capability-matrix.json` (`extension_evidence.reads`) and the closed
argument schemas/fixtures. Broker operations now include bounded market,
cached housing, community hunt reports, published guides, gathering reference,
ocean schedule, reset reference, public LFG and exact-selected stored records.
Market uses the existing shared provider cache and an independent owner 12/min
admission budget, not a second upstream monitor. Provider/patch/instance/timing
omissions remain explicit; timestamps and null/empty/false are not interchangeable.

Missing dependencies and owners:

- FFXIV data/provider work: complete item/job/zone/unlock/prerequisite datasets,
  verified patch identities, worldwide FATE coverage, hunt occurrence/retraction
  history and weather/folklore gaps require authoritative sources. Server A must
  not invent them. Community sightings/predictions are not proof a mark is alive.
- Server A product work: reset checklists are browser-local, not a verified
  account store; authorized FC/group intentions need their own reviewed boundary.
- Core agreement and compatibility: owned by Server B/Core. Desktop selection
  implementation follows it, not the reverse. No broad private enumeration.
- Selected-only intelligence adapters remain separate work: native boss-wall and
  run-trend engines currently join unselected histories and are NOT exposed by
  research scope. Corvus availability is not delegated AI authority.
- Native source/data pins for games beyond initial ER/ERR/local FFXIV remain
  unapproved. Matrix support is implementation inventory, not enabled authority.

## Rollback

Research registration is still disabled. Stop only the two new research services:

```bash
sudo systemctl disable --now questlog-ai-research.service questlog-ai-research-control.service
```

Run the exact `rollback_command` printed by this installation, using its receipt
and SHA256. It restores only receipt-bound unchanged files, preserves unexpected
concurrent edits and moves newly installed files into the private backup rather
than destroying them. Then run `sudo systemctl daemon-reload` and
`sudo systemctl reload nginx`, followed by the existing logging verifier.
Keep additive DB tables/pins disabled; do not drop history or restore a full DB
over live player changes. Full SQL restore is a separate maintenance/recovery
operation requiring its own explicit approval. Existing conversation/activity,
Tracker grants and the ordinary site must remain available throughout.
