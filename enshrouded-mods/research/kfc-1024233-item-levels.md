# KFC item-level findings — dedicated revision 1024233

Source: offline EML `v0.1.2` export of the live server's unmodified
`enshrouded_server.kfc` and `enshrouded_server.kfc_resources`.

## Vanilla balancing values

- `playerLevelMax = 100` — marked by the KFC schema as being used in multiple
  balancing formulas.
- `playerLevelCap = 45` — the actual reachable player-level ceiling.
- `itemLevelCap = 50` — the global reachable item-level ceiling.
- `skillPointsPerLevel = 2`.
- `altarsPerFlameLevel = 1, 2, 4, 6, 7, 8, 9, 10`, then 10 for the remaining
  represented levels.

## Fixed item bands

The KFC contains 3,609 `keen::ItemInfo` records. Relevant fixed-level clusters:

| Content band | Armor/equipment | Crafted weapons | Spells/ammunition/material tail |
| --- | ---: | ---: | ---: |
| T3 | 15 | 16 | 17–18 |
| T4 | 20 | 21 | 22–25 |
| T5 | 30 | 26 | 27–35 |
| T6 | 40 | 36 | 38–44 |

There is no vanilla rule that a level-17 player has a level-22 item ceiling.
Many randomly generated weapon definitions instead expose a `1–50` range; the
game chooses their realized level from encounter/world context and applies the
global item ceiling.

## ShroudQuest interpretation

The weekly global item ceilings are aligned with the main tier endpoints:

- Week 1: player 17, items 18 (complete T3 band)
- Week 2: player 28, items 30 (includes T5 armor)
- Week 3: player 39, items 40 (includes T6 armor/material band)
- Week 4: player 50, items 50 (final global ceiling)

These caps do not remove recipes or prevent players from entering later zones.
Existing items already above a newly lowered cap may also survive unchanged,
which is why caps should only move upward after the campaign begins.
