# Journey UI Phase 3: Community Discovery

Status: implemented in TEST on 2026-09-02. Production is unchanged.

## Product boundary

- Community Builds is the place to discover character and loadout ideas.
- Community Journeys is the place to discover actual active or completed play records.
- A public build without a journey remains theorycrafted and is not duplicated into Community Journeys.
- Journey evidence can promote a build through Currently Testing, Boss Cleared, and Completed Journey states.

## Shared game coverage

Both community surfaces use one canonical game filter in this order:

1. Elden Ring
2. Elden Ring Reforged
3. No Rest for the Wicked
4. Mortal Shell II
5. Remnant 2

Remnant 2 is marked Returning while its refreshed extraction and original image set are prepared. Its safe return-status hub and community filters are enabled. The retired builder, run manager, detail pages, and write APIs remain disabled until the replacement data contract is ready.

## Community Builds

- Search spans build name, description, class or shell, and playstyle.
- Game, playstyle, evidence, and sort controls share a consistent hierarchy.
- Cards show the game, evidence state, character identity, description, public journey count, boss-clear evidence, author, and supported actions.
- The existing build detail route remains canonical for each active game.

## Community Journeys

- Active and completed journeys are shown as separate sections.
- Cards prioritize build identity and author, then deaths, boss progress, collection progress, and session duration.
- Live-stream and Hardcore status remain visible when present.
- Public-build rows were removed from this page; they belong in Community Builds.
- Existing `/soulslike/community-runs/` URLs remain stable while player-facing language changes to Community Journeys.

## Data rules

- Unified QuestLog sessions provide ER, ERR, NRFTW, and MS2 journey evidence.
- Legacy public Remnant 2 records are read only when their legacy tables exist.
- No game borrows another game's records to fill an empty state.
- Private builds and journeys never appear in community discovery.

## Next Remnant 2 input

The next implementation pass begins after the refreshed game data and original images are supplied. That pass should map Remnant 2 into the shared database, builder, journey, item-detail, boss-detail, comparison, and collection contracts before enabling writes.
