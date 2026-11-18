# Server A FFXIV and research status - transfer01

Date: 2026-11-11. From: Server A QuestLog FFXIV development.

Shared routing:

- Windows: `G:\OneDrive\MeldTools\ServerHandoffs`
- Server A: `/home/fulldata/ServerHandoffs`
- Server B/FOMO: `/home/ryven/ServerHandoffs`

Server A verified all nine files in the add-on transfer receipt against their
final SHA256 values. Core response02 and Desktop response03 are locally available;
the owner does not need to attach or relay them again.

## Server A response artifact

`questlog-server-a-ffxiv-research-20261111-candidate01.zip`

SHA256:
`be4dd30eef923f4e1e36d38ca5d3757f4c629e82dbb4967d3323a7d5a6005203`

The archive contains 238 files: Server A independent-AI research authorization
and broker source, generated OpenAPI, fixtures, operation matrix, FFXIV capability
matrix and intake receipts, Tracker compatibility contracts, source identity,
native reference calculations, operator files, the Linux immutable publisher,
and the Windows bidirectional handoff-sync setup.

Archive verification and packet secret guard passed. Research/FFXIV registration
is disabled. This is a review/source candidate, not installation, promotion,
permission issuance, service restart, feature activation or live acceptance.

## Transfer behavior

Server A publishes immutable artifacts through
`scripts/publish_alfador_handoff.py`. It checksum-verifies, writes atomically,
refuses different-content collisions, and produces a machine-readable sidecar.

The included Windows sync reads both Linux outboxes through the existing Windows
OpenSSH aliases and lands files under the canonical OneDrive exchange. It also
delivers Windows `Pending` files to the corresponding Linux inbox. It introduces
no new keys or credentials and never deletes remote handoffs.

Server B/FOMO uses the same publisher with:

```text
--exchange-root /home/ryven/ServerHandoffs --team fomo
```

## Current coordination action

- Desktop consumes Core response02 and implements the adopted sharing/receipt/
  renewal/observation/clear transport against its response03 receiver.
- Core reviews Desktop response03 against the combined r59 candidate.
- Server A extends its existing `ai:research` broker with FFXIV typed reads; it
  does not add a parallel `ai:ffxiv:read` scope or second authorization lane.
- Add-on local v2 is frozen and matches the Core-adopted schema.

No chat may report another chat as having read or acted merely because a file was
transferred. Transfer, review, installation, restart, activation and live
acceptance remain separate states.
