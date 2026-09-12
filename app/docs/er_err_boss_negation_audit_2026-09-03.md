# ER / ERR boss damage-response audit  -  2026-09-03

## Result

QuestLog's published boss damage-response values were compared directly with
the `NpcParam.param` rows in the two supplied regulation archives. Every
published value matched its source row.

| Game | Regulation | Published profiles | Unique NpcParam rows | Compared fields | Mismatches |
| --- | --- | ---: | ---: | ---: | ---: |
| Elden Ring | 1.17 | 188 | 138 | 1,504 | 0 |
| Elden Ring Reforged | 2.3.3.2 | 158 | 122 | 1,264 | 0 |

The eight checked fields were Standard physical, slash, strike, pierce, magic,
fire, lightning, and holy. The source archive hashes also match the hashes
pinned in QuestLog's generated boss dataset.

## Conversion

NpcParam stores a damage multiplier, despite the internal field names ending
in `DamageCutRate`. QuestLog converts that rate for display as:

`absorption percent = (1 - source multiplier) × 100`

Consequently:

- `0.80` means 20% absorbed and a `0.80×` damage multiplier.
- `1.00` means neutral and a `1.00×` damage multiplier.
- `1.15` means a 15% weakness and a `1.15×` damage multiplier.

Negative absorption is therefore valid source data, but wording such as
“−15% negated” is unnecessarily difficult to interpret. The boss page now
uses weakness, neutral, absorption, and multiplier language instead.

## ERR Standard-physical finding

The unusual number of zero values is present in the supplied ERR regulation,
not introduced by QuestLog's conversion: 121 of the 122 unique published ERR
NpcParam rows use a `1.00` Standard-physical multiplier. This field applies
only to the Standard physical subtype. Slash, strike, and pierce are distinct
NpcParam fields and frequently differ.

For example, ERR Royal Revenant row `40200920` contains:

- Standard physical `1.00` (neutral)
- Slash `1.10` (10% weakness)
- Strike `1.00` (neutral)
- Pierce `0.95` (5% absorbed)
- Magic `1.05` (5% weakness)
- Fire `1.00` (neutral)
- Lightning `1.15` (15% weakness)
- Holy `1.00` (neutral)

The public UI intentionally does not expose the raw row identifier; it is
recorded here only to make the source audit reproducible.

## Scope boundary

This audit covers every boss combat profile QuestLog currently publishes as a
verified profile. Registry entries that do not yet have a safe, unambiguous
NpcParam identity join remain unpublished rather than inheriting values from a
similar enemy or another regulation version.
