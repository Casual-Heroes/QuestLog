# Source reconciliation — November 18, 2026

This repository retains current source alongside dated, immutable review and
bootstrap procedures. A Git commit, successful test, or historical receipt does
not authorize running an installer, replaying a task, changing a registration,
or restarting a service. Runtime evidence and distributed ZIPs remain outside Git.

## Current Admin entry points

The Admin handoff partial references:

- `handoff-reviews.20261116-workflow01.css`
- `handoff-reviews.20261116-simple03.js`
- `questlog-dispatcher.20261117-visible01.js`

Other versioned Admin assets are retained for historical packaging and regression
reproduction. Their presence does not make them the current browser entry point.
Dated candidate05/08/11/12 scripts likewise retain their exact baseline and proof
checks. They are not a general-purpose instruction to reactivate an old worker.

## Public research contract

`deploy/game-data-api/server-a-ffxiv-research-arguments.v1.json` now matches the
13 typed operations in `app/alfador_ai/ffxiv_research.py`, including public
character search, character snapshots, game search, and game records. The four
public operations do not grant access to private selected resources. Existing
provider fixtures still cover the original operations; their results do not
establish live acceptance for the newer public provider routes.

The dated `server-a-ffxiv-extension-artifacts.v1.json` and
`research-pilot-verification-20261111.json` retain historical candidate hashes
and outcomes. They are not manifests for the current source tree, current runtime
proof, or reusable activation authority. Generate and review fresh, exact release
manifests through the existing release procedure before any future deployment.

## Data and activation boundaries

Game release data under `app/runtime_data/` is installed separately and remains
checksum-validated by its loaders. Source-only checkouts require the corresponding
pinned public release data to run data-dependent catalog regressions. Player data,
worker journals, private configuration, grant values, extracted candidates,
backups, and installation receipts do not belong in source commits.

Disabled deployment configuration templates contain no credentials. Their
inclusion does not approve installation or activation. Continue using the
approved environment/configuration boundary for real credentials.
