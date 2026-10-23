# Elden Ring app

This package owns the vanilla Elden Ring integration. Elden Ring Reforged is
intentionally outside this boundary and will receive its own app pass.

## Owned here

- `urls.py`: the existing vanilla landing, database, catalog-detail, and map
  route definitions. Their public paths and Django route names are preserved.
- `views.py`: vanilla landing copy and feature configuration.
- `templates/elden_ring/home.html`: the vanilla template entry point. It
  extends the shared Soulslike game-home template without changing the design.
- `data/catalogs/`: vanilla goods, locations, NPC, and quest catalogs.
- `management/commands/`: vanilla 1.17 catalog/class synchronization commands.
- `tests/`: ownership, path, command-discovery, and routing safeguards.

## Deliberately shared

The build planner, run tracker, community features, database renderer, map
renderer, and common game-home layout remain shared Soulslike infrastructure.
They are imported by this app rather than copied. Existing MySQL tables and
saved records are unchanged; this refactor moves code ownership, not data.

## Magic acquisition data

`data/magic_acquisitions.json` is a generated, reviewable acquisition catalog
for vanilla sorceries and incantations. Its embedded provenance identifies the
public source repository and exact source commit. Generate it with
`scripts/build_elden_ring_magic_acquisitions.py`; exact QuestLog map evidence
takes priority at runtime when both sources cover the same spell.

## Storage ownership

Vanilla builds currently use `sl_er_builds` and related history tables. The
shared journey tables use `game='elden_ring'` with a non-ERR game mode. Those
contracts must remain stable when shared Soulslike storage is reorganized.
