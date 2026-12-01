# Desktop FFXIV coordination intake receipt

Date: 2026-11-11

Coordination revision: `alfador-coordination-20261111-v1`

Archive received: `/tmp/alfador-coordination-20261111-v1.zip`

Archive SHA256:
`783f9234ec0316a452070825670cd7128d3968914978a65cd827e07543c6187c`

## Acceptance result

Accepted as the common Gate A coordination input and source-evidence snapshot.
It is not accepted as a Desktop FFXIV implementation, remote protocol agreement,
Server A activation receipt, installer, deployment, or live owner acceptance.

The outer 34-entry manifest verified file size and SHA256 for every entry. The
nested eight-file Server A manifest also verified. No secret was declared in the
packet manifest. No service, Git, account, permission, or runtime state was
changed while reviewing it.

## Exact contract comparison

- The included `server-a-ffxiv-read-requirements.v0.json` is semantically
  identical to Server A's canonical copy. Formatting differs, so byte hashes do
  not match; no requirement delta exists.
- The included `research-authorization.openapi.json` is byte-for-byte identical
  to Server A's copy: SHA256
  `b2ce668faf65ff6add9ebee3d4ab053a852707369d3194203a863da3e357586d`.
- The included `research-authorization.fixtures.json` is byte-for-byte identical
  to Server A's copy: SHA256
  `5f96a2de0593fe23141a894c832a7f36ca9ae773051913ca75024fbebb4c3b21`.
- The packet includes Server A v3 authorization and Tracker unlink contracts but
  not Server A's newer research-broker OpenAPI, fixtures, operation matrix, or
  candidate transport. It does not supersede those Server A artifacts.

## Producer source evidence accepted

The snapshot establishes the current reviewed local candidate:

- Pipe: `alfador.ffxiv.observations.v2`.
- Schema: `alfador.ffxiv.local-observation.v2`.
- Direction: add-on is outbound client; Desktop/monitor is same-Windows-user
  server; no remote listener or command channel.
- Framing: four-byte signed little-endian payload length, then strict UTF-8 JSON.
- Bounds: payload 1..4096 bytes, JSON depth 8, queue 32, two-second write deadline,
  evidence maximum age ten seconds, maximum future skew five seconds.
- Session: 32 lowercase hex evidence generation; a new session begins only with
  `context_changed` at sequence 1; sequence must strictly increase.
- Context: 64 lowercase hex ephemeral character reference, job, level, effective
  level, territory, optional duty/current world, and zone instance.
- Payloads: own vitals, current-area FATE, or allowlisted unlock; payload type must
  exactly match event kind.
- Strict codec: missing, duplicate, unknown, mismatched, invalid-range, stale,
  reordered, retired-session, or cross-character data is rejected.
- No offline replay: disconnect clears the queue; stale/session-mismatched queued
  observations are dropped.

This is source evidence, not plugin attestation or server-account ownership. The
packet still requires the producer developer to freeze a standalone JSON Schema,
complete fixtures, reset/withdrawal matrix, pinned source revision, and test
receipt.

## Desktop candidate accepted boundary

The included Desktop candidate is a scoped source overlay on base
`8f5c8b5093f64fd6f63452c27ed697b805e49d50`, app version 1.0.31, from an
unpublished dirty working tree. Its manifest hash is
`7c9a6ce10b3a1483dabcf394f0818446631a1c88562d3631e47be1c6b211903b`.

The supplied receipt reports 59/59 suites, typecheck, architecture, formatting,
and lint passed, with two pre-existing unrelated lint warnings. Those results
cover v1/v2 preservation, optional v3 research consent/receipt handling, and
Tracker unlink/reconciliation. The overlay contains no FFXIV-named receiver or
bridge file, no private research broker client, and no live owner acceptance.

Therefore:

- v3/unlink compatibility: source candidate evidence accepted for its stated
  boundary;
- FFXIV local receiver/forwarder: not implemented by this overlay;
- Core remote FFXIV schema: not supplied;
- Server A research activation: not authorized;
- installation, deployment, registration, reload, and live acceptance: not done.

## Server A action taken

Server A retained its existing v3 authorization and research-broker candidates,
adopted the included read requirements without semantic change, recorded the
producer's exact local-wire evidence in the execution directive, and created
`server-a-ffxiv-capability-matrix.v1.json` as the current implementation ledger.

The next Server A engineering work is driven row-by-row from that matrix. Public
reference adapters are not blocked on Desktop FFXIV transport. Private owner
reads remain bound to the disabled selected-resource research broker and its
separate installation/registration/live-acceptance gates.

## Next artifacts by technical owner

- FFXIV producer: frozen JSON Schema, positive/negative fixtures, category
  withdrawal/reset matrix, source revision, build/test receipt, and safe private
  installation/removal runbook.
- Desktop: production same-user receiver, golden-fixture validator, forwarding
  state machine, consent/reconnect/reset UI, and compatibility receipt against
  exact producer and Core schema hashes.
- Server B Core: one closed remote FFXIV schema/capability, fixtures, volatile
  evidence-store lifecycle, tool policy, and compatibility receipt.
- Server A: typed read adapters/OpenAPI/fixtures and release pins for each matrix
  row, with unsupported provider gaps published honestly.

These are owned implementation outputs. They are not questions for the product
owner and must return as consolidated packets against the coordination revision.
