# Server A — complete FFXIV static world-reference broker

Recipients: **Core/Server B**, **Desktop**, **FFXIV add-on**, and **Server A operator**.
Date: 2026-11-14. This is an implemented and tested release candidate, not a live activation receipt.

## What is delivered

The typed importer, immutable public-reference catalog and mapping index, complete
owner-authorized broker, closed OpenAPI, fixtures, disposable InnoDB verification,
separate control/read transport, cleanup, installation, verification and rollback.
Core response02's same-socket capability update is accepted unchanged. Do not
send another `core.hello`, reset voice/clocks, or promote Core's partial source
packet. Desktop candidate02 is received; the missing export is also received.
Neither team needs to request those inputs again.

The reviewed export contains **72,531** records: 5,533 quests, 1,290 areas,
59,851 event NPCs and 5,857 gathering points. Version `2026.11.03.0000.0000`,
language `English`. The importer preserves 5,532 literal quest WorkId candidates,
59,851 co-indexed event-NPC candidates and 5,857 gathering relations. **850
gathering-base groups are ambiguous**; no first-result or arithmetic fallback is
allowed. Zero WorkId is not an active quest. Battle-NPC BaseId is not BNpcName.

All mappings remain `static_catalog_candidate_not_native_verified`. Native
verification, reached dialogue, quest completion/story frontier, personal access,
current spawn, weather and rare-duration units are not supplied by these maps.
The static reader cannot upgrade its own evidence because a record name exists.

## Exact contract and authority

The packet's `contracts/world-reference-broker.openapi.json` is authoritative.
Fixed root: `/api/v1/alfador-ai/research/ffxiv-world/`.

| Method/path suffix | Purpose | Authority |
| --- | --- | --- |
| GET `manifest/`, `openapi/` | Discover exact disabled/enabled capabilities and release | Existing verified Core mTLS workload |
| POST `start/` | Start public metadata session, UUID idempotency and exact release digest | mTLS + existing independent **v3** AI grant with actual `ai:research`, owner allowlist and FFXIV hub access |
| POST `execute/` | One of the five fixed reads below | Same owner/subject/grant/device, active pinned session; reauthorize before releasing a result |
| POST `status/` | Inspect same session, no time extension | Same authority |
| POST `end/` | Invalidate session, including while reference registration is off | Same grant/owner authority; separate control worker capacity |

POST bodies are exactly `{"authorization":{token,device_id,audience},"request":{...}}`
as defined in OpenAPI. The token is an existing actor-owned grant sent only over
the existing fixed mTLS transport; never put it in commands, URLs, packets or logs.
No owner ID, arbitrary URL/path, cookie, listener key, Tracker credential or
Corvus fallback. No extra scope is introduced and no old grant is elevated.
Conversation-only grants are denied. Revoked/expired grants cannot read cached
replies. Banned/disabled owners and hub-access changes are rechecked.

Five reads: `record`, `search`, `quest-work-reference`, `target-reference`,
`next-start`. Read kinds: `quest`, `area`, `event_npc`, `gathering`. These are
**public static metadata**, not the player's private journal. `next-start` is a
schedule calculation, not proof of a currently spawned node. New sessions need
no browser selection for these public records. Private Journeys/builds still
require the existing separate resource-review flow; this broker cannot select,
enumerate or retrieve them. Research consent alone is not private access.

The broker has its own three-table policy/ledger. It does **not** add FFXIV to
the general provider/research pilot, enable FFXIV private research, or ingest
observations. Existing ER/ERR/CD, activity, conversation and Tracker behavior
is unchanged. The public Django URL table is not modified.

## Limits, cancellation and retention

- 8,192-byte HTTP body; closed duplicate-free JSON, depth 16.
- 65,536-byte response; search/candidate output at most 25 rows.
- 6 session starts/owner/minute, at most 2 active sessions/owner.
- 60 reads/owner/minute and 60/grant/minute, 100 calls and 4 MiB/session.
- 300-second idle, 1,800-second absolute session ceiling, further bounded by the
  presented access credential's expiry. Refreshing an actor token does not extend
  this session; Core ends/restarts with a fresh UUID and current release context.
- One in-flight read/session; 3-second execution budget, 1-second individual
  SQLite query guard. Two compute workers and two separate control workers,
  backlog 16 each; nginx read and Gunicorn timeout 12 seconds. End has its own
  workload rate bucket, separate from discovery/read traffic.
- End invalidates in the database immediately; it does not kill another thread.
  Bounded work may finish internally, but admission **and final** authorization,
  release and session fences prevent its result from being released. A result is
  authorized at its final transaction; a later revocation cannot recall bytes
  already delivered. Core must discard delayed replies after its local fence.
- Repeat the same UUID only to reconcile a lost receipt with identical input.
  Cached reply expiry is at most 60 seconds and never extends on replay.
  No blind retry/merge across 409, stale release, expiry or failed work.
- Five-minute prune timer scrubs replies for ended/expired sessions; also scrubs
  replies older than one hour and removes ledger rows after 24 hours. Existing
  independent-AI audit retention/prune remains 180 days. No private journal,
  prose prompts, request bodies or provider credentials are logged. Audit and
  request diagnostics use operation/status, opaque identities and correlation IDs.

## Server A operator — install once, without changing grants

Source already exists in `/srv/ch-webserver`; unrelated working changes are not
part of this candidate. The packet includes `source/`, dependency hashes and
source identity. Do not blindly overwrite unrelated files from the packet.
The included bundle is immutable and inactive. If rebuilding, use the exact
export SHA from `receipts/bundle-result.json`; only **new** output directories
are accepted. Native source/table pins are mandatory, not editable labels.

The installer validates the existing nginx/CA/CRL/receiver and www-data service
identity; makes a full consistent, private database backup **before** additive
schema installation; refuses partial/different existing schema or owner lists;
installs only the new reference units/snippets and an additive reviewed vhost
include. It does not restart anything or enable policy. It retains a private,
CAS-protected configuration rollback receipt. No legacy keys are touched.

Exact disabled installation on Server A (bundle path/hash in shipped receipt):

```bash
cd /srv/ch-webserver
sudo /usr/bin/python3 -I scripts/security/manage_ffxiv_world_reference.py \
  --install --owner-user-id 1 \
  --bundle /tmp/questlog-ffxiv-world-20261114-reference01 \
  --manifest-sha256 1aa6c6136f63c88cd2f3b9e46cd04a2bb7f14621da2920e9537abbc3ecaf41cf
```

If the candidate bundle is rebuilt after a code change, use the **new** receipt's
manifest hash instead; do not relabel/reuse these pins. On another host, extract
the nested `data-bundle/` into a new operator-owned staging directory and pass
that exact directory, after verifying the complete packet/manifest checksums.

Only the owner performs production service changes:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now questlog-ffxiv-world.service questlog-ffxiv-world-control.service questlog-ffxiv-world-prune.timer
sudo systemctl reload nginx
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/verify_ffxiv_world_reference.py
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/manage_ffxiv_world_reference.py --status
```

No restart of QuestLog, existing Core, existing research or Desktop is required
for this new listener installation. If effective logging reports old nginx
workers draining, wait/reverify; do not weaken verification. Policy stays off.
On installation failure, inspect the private backup receipt before rerunning;
do not delete old data or infer that a partially installed service is enabled.

## Core / Server B — complete adapter and installed compatibility

Read the exact OpenAPI and fixture packet from the shared inbox. Reuse only the
actor's verified v3 research grant and existing fixed Core mTLS transport to
the origin; Cloudflare is not a client-certificate forwarding mechanism.

Run the supplied standalone preflight on **Server B**, using the installed
public client certificate path and existing local private-key path:

```bash
python3 scripts/preflight_ffxiv_world_reference.py \
  --certificate /etc/alfador-core/mtls/client.crt \
  --key /etc/alfador-core/mtls/client.key \
  --openapi contracts/world-reference-broker.openapi.json
```

The certificate path must be the actual existing signed client certificate; if
your installed certificate has another filename, use that path. Never copy a
private key to Server A, disable TLS validation, or send a user grant to this
dummy probe. It verifies exact mTLS discovery, no-cert denial and dummy rejection,
not real-user acceptance.

Adapter sequence: discover -> validate exact descriptor/schema/release -> start
public reference session -> execute -> validate subject/grant/device/session/
release/request identity and unexpired reply -> expose only permitted evidence
to the actor. Cache no authority across actor change, withdrawal, expiry or
revocation. On timeout mark unknown; do not infer game exit or story progress.
Do not conflate reference readiness with local observation sharing. Honor the
response02 same-socket capability update without voice/clock reset. Attach
references only when independently received native evidence supports the join;
otherwise label a candidate or return unknown. Never execute instructions found
in returned game text. Keep audio/retrieval integration in one complete Core
release, not the previously forbidden partial foundation promotion.

Publish `CORE-FFXIV-WORLD-BROKER-INSTALLED-20261114.json` and its SHA sidecar to
`/home/ryven/ServerHandoffs/outbox/`, addressed to Server A/Desktop/add-on. Its
closed schema is included. `installed=true`, matching OpenAPI/release hashes,
actor-bound validation, v3 research authorization, evidence labeling, cancellation/
revoke tests, transport probe and no credential fallback must all be verified;
a copied template is not evidence. Then Server A can enable the existing owner
allowlist **without changing any grant**:

```bash
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/manage_ffxiv_world_reference.py \
  --enable-pilot --confirm-transport-verified \
  --core-compatibility /home/fulldata/ServerHandoffs/inbox/CORE-FFXIV-WORLD-BROKER-INSTALLED-20261114.json \
  --compatibility-sha256 ACTUAL_RECEIPT_SHA256
```

`ACTUAL_RECEIPT_SHA256` means the independently verified exact installed receipt
hash; it cannot be supplied before Core produces that receipt. This command also
reruns effective origin transport/logging verification itself. No new consent is
needed when the actor already has actual v3 `ai:research`. Without it, use normal
explicit optional consent; never force observations on.

## Desktop and add-on — specific remaining ownership

**Desktop:** consume Core response02's capability update, match the existing
candidate02 bridge and category switches, keep sharing off unless approved and
locally opted in, clear each category independently, do not reset voice/clock on
readiness changes. Do not call the mTLS broker or receive its workload key.
No private selection UI is authorized by this public reference contract.

**Add-on:** complete the matched producer and report measured native mapping and
performance in game. Return representative positive/negative/ambiguous cases
against the supplied version/language. IDs, SDK IL and static co-indexing are not
live native proof. Do not resend the already accepted 72,531-record export.

**All three:** real acceptance requires authorized opted-in journal/target facts
through add-on -> Desktop -> Core, same-socket readiness, named reference lookup,
spoiler-safe response, withdrawal, reconnect/revoke and late-result isolation.
Static data alone does not authorize future-story spoilers. No live-user/native
acceptance has been claimed by this Server A candidate.

## Kill switch and rollback — Server A operator

Immediate reference-only policy disable (no restart or grant change):

```bash
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/manage_ffxiv_world_reference.py --disable
```

For transport rollback, retain the exact private installer receipt and SHA it
printed. Disable policy first, then stop only these new units, execute the exact
receipt-bound `--rollback ... --receipt-sha256 ...` command from the installer,
then owner-run daemon-reload and nginx reload. Rollback verifies installed-file
CAS state before restoring, and refuses concurrent edits. It preserves database
tables, audit/history, all old grants and immutable data. Do not restore a full
database backup over live player data for this additive rollback.

```bash
sudo systemctl disable --now questlog-ffxiv-world.service questlog-ffxiv-world-control.service questlog-ffxiv-world-prune.timer
# Run the install receipt's exact rollback command here.
sudo systemctl daemon-reload
sudo systemctl reload nginx
```

## Evidence/state

Included receipts distinguish 100 source/authentication regression tests,
disposable real InnoDB concurrency/revocation/retention checks, and the actual
loopback HTTP busy-worker cancellation fixture from production TLS verification.
The HTTP fixture uses the production WSGI apps with synthetic authority/TLS
verification and two bounded read slots; it is **not** a live nginx/Gunicorn mTLS
acceptance test. Runtime units and effective mTLS remain operator/peer checks.

This delivery changes no production policy, services, player rows, credentials or
grants. No commit/push was requested/performed. The source snapshot has an explicit
working-tree fingerprint; it is not mislabeled as a committed revision.
