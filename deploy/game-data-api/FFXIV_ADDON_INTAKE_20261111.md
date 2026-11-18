# FFXIV add-on full-integration intake receipt

Date: 2026-11-11

Archive: `/tmp/alfador-ffxiv-integration-20261111.zip`

Archive SHA256:
`4c2b8f218100aca0ea56114e7fc7f495f374bd3a4c50ebd948a883eda30cd7bd`

Producer repository: `Casual-Heroes/alfa-ffxiv`

Declared source commit: `ff546af6fc5e338e910b16ae06f654529c65c506`

Plugin version: `0.2.1`

## Decision

Accepted as the canonical add-on Gate A producer contract and concrete remote
Core/Desktop proposal. It is not a Core/Desktop implementation, Server A API,
permission registration, plugin installation, deployment, or live acceptance.

All 38 packet manifest hashes verified. Every included JSON file parsed. The
archive contains no declared credentials or game captures. The source commit is
declared and content-pinned by the packet; it was not independently resolved
against the producer's remote Git repository from this Server A workspace.

## Frozen local producer contract

- JSON Schema: `urn:alfador:ffxiv:local-observation:v2`, content SHA256
  `0082c730c74ae11891bf92c6ca5eaf11fdd91321ec2bc0b7e89c5c6b1d91aef3`.
- Portable fixtures: 24 cases, content SHA256
  `2aef1805b496620c3d2d618994dc862efb2be3d7788b4c294ed7df092cb91193`.
- Pipe: `alfador.ffxiv.observations.v2`; same-Windows-user, add-on output client,
  Desktop input server, one consumer.
- Frame: signed little-endian four-byte positive length plus exact UTF-8 JSON;
  body 1..4096 bytes; JSON depth 8; duplicate/missing/unknown properties denied.
- Queue: 32. Overflow closes the pipe. Stop, unload, category change, and overflow
  are EOF withdraw-all. Pending frames are discarded.
- Reconnect: new evidence session, `context_changed`, sequence 1, fresh baseline;
  no offline replay or inherited facts.
- Time: source age at most ten seconds, future skew at most five seconds, producer
  write deadline two seconds, Desktop read deadline thirty seconds.
- Facts: context/heartbeat/unavailable/logout, own death/alive, duty lifecycle,
  queue pop, own vitals, partial current-area FATE, and allowlisted unlock.
- Category change does not add an unannounced v2 mask. EOF clears every fact;
  enabled categories repopulate after the fresh baseline.

The executable codec remains authoritative for cross-field equality, byte,
freshness, ordering, and lifecycle rules that JSON Schema cannot express.

## Producer evidence

The supplied receipt reports:

- `.NET 10`, `net10.0-windows`, installed Dalamud API 15;
- `dotnet build Alfa.Ffxiv.slnx --configuration Debug`, zero warnings/errors;
- `dotnet run --project tests/Alfa.Ffxiv.Tests --no-build`;
- 63 lifecycle/real-pipe synthetic checks;
- 24 portable codec fixtures;
- EOF withdrawal and fresh reconnect passed;
- no game, Core, credentials, private captures, automatic plugin load, or live
  voice acceptance.

This Server A host has no `dotnet` executable, so those Windows/.NET results were
not rerun here. Manifest, JSON syntax, source-to-contract consistency, and the
withdrawal source delta were independently inspected.

## Remote Core/Desktop candidate

Accepted as the concrete proposal Core must implement or amend in one packet:

- capability `ffxiv.local_observations.v1`;
- messages `ffxiv.sharing`, `ffxiv.observation`, and `ffxiv.clear`;
- acknowledgement `ffxiv.sharing.receipt`;
- schemas `alfador.ffxiv.sharing.v1`, `alfador.ffxiv.forward.v1`,
  `alfador.ffxiv.clear.v1`, and `alfador.ffxiv.sharing-receipt.v1`;
- server receipt bound to the authenticated actor, connection, authorization
  lineage, request and expiry; no client owner selector or bearer use;
- local body 4096 bytes, remote message 8192 bytes, maximum source age ten
  seconds, future skew five seconds;
- fresh `bridge_generation` per local pipe; clear and retired-generation fences.

This candidate does not itself establish the independent-AI consent claim. Core
must map it to the accepted current authorization contract and advertise it only
when the receiver and policy are implemented and enabled.

## Server A amendment to the packet proposal

The add-on's Server A instructions propose `ai:ffxiv:read` and a parallel
`/api/v1/alfador-ai/ffxiv/` API. Server A does not adopt those names because a
source-tested independent `ai:research` authorization and selected-resource
broker candidate already exists.

Server A will instead:

1. retain `alfador-ai-connect-v3` optional `ai:research` consent;
2. use the existing public/selected research session modes;
3. extend the existing `/api/v1/alfador-ai/research/` manifest, OpenAPI, operation
   matrix, execute adapter and fixtures with typed FFXIV operations;
4. keep private FFXIV resources behind exact owner-selected opaque handles;
5. preserve current v1/v2 grants without elevation or credential fallback.

This is a concrete contract amendment, not a request for the owner to choose a
scope or route. Core/Desktop consume the regenerated Server A broker contract.

## Gate status after intake

- Add-on local schema/fixtures/lifecycle: source-complete.
- Add-on remote messages: concrete candidate awaiting Core adoption/amendment.
- Desktop FFXIV receiver/forwarder: implementation pending with Desktop.
- Core receiver/evidence store/policy: implementation pending with Server B.
- Server A FFXIV reads: capability matrix complete; typed adapter implementation
  proceeds independently of the local observation vertical slice.
- Installation, registration, reload, fresh consent and live acceptance: not done.

No additional design packet is needed from the add-on developer for Gate A.
Future add-on changes must update schema, fixtures, source commit, manifest and
test receipt together.
