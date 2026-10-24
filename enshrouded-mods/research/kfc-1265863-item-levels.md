# KFC item-level findings — dedicated revision 1265863

Source: isolated export of the live server's unmodified 1.0
`enshrouded_server.kfc` and `enshrouded_server.kfc_resources`. The stock EML
v0.1.2 parser was changed from the KFC3 magic value to KFC4 only inside a
disposable test directory. No test files were installed on the server.

## Compatibility result

- The 1.0 container identifies itself as `KFC4`.
- Official EML v0.1.2 rejects it with `Invalid magic number: 3443464B` before
  loading Ember.
- With only that format check adjusted in isolation, the parser read all
  43,938 resources and Ember patched the expected balancing fields.
- This proves the Lua/data paths remain compatible in the test parser. It does
  not establish that an experimental Windows proxy DLL is safe for production.

## Vanilla balancing values

- `playerLevelMax = 100` — formula ceiling.
- `playerLevelCap = 50` — reachable player-level ceiling.
- `itemLevelCap = 55` — reachable item-level ceiling.
- `skillPointsPerLevel = 2`.
- `altarsPerFlameLevel = 1, 2, 4, 6, 8, 10, 11, 12, 13, 14, 15, 16`, then
  16 for the remaining represented levels.

## Fixed item bands

The KFC contains 4,262 `keen::ItemInfo` records. Relevant fixed-level clusters:

| Content band | Armor/equipment | Crafted weapons | Spells/ammunition/material tail |
| --- | ---: | ---: | ---: |
| T3 | 15 | 16 | 17–18 |
| T4 | 20 | 21 | 22–25 |
| T5 | 30 | 26 | 27–35 |
| T6 | 40 | 36 | 38–44 |
| T7 | 45 | 46 | 47–50 |

Some dynamic weapon/item definitions expose ranges reaching level 55. The
global item cap governs the final ceiling rather than assigning every item the
cap's level.

## ShroudQuest progression profiles

- Week 1: player 17, items 18 (complete T3 band)
- Week 2: player 28, items 30 (includes T5 armor)
- Week 3: player 39, items 40 (includes T6 armor/material band)
- Week 4: player 50, items 55 (full 1.0 ceiling)

The player and item cap fields still patched correctly in the isolated KFC4
test. These caps do not remove recipes, block later zones, or retroactively
delete items. They should only move upward after the campaign begins.

## Flame altar profile

Vanilla 1.0 now reaches 16 altars, so the old `3.0` multiplier would grant 18
by Flame level 4 and hit the configured cap of 21 at level 5. The revised
`1.3125` multiplier uses Ember's round-to-nearest behavior and yields:

`1, 3, 5, 8, 11, 13, 14, 16, 17, 18, 20, 21`, then 21.

That reaches the requested total of 21 at the end of Flame progression without
front-loading nearly the full allowance.
