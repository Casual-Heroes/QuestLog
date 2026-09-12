# ER/ERR weapon matchup regulation audit  -  2026-09-02

## Authoritative inputs

- ERR 2.3.3.2: `regulation-bin-ERR-2.3.3.2.zip`
  - SHA-256: `23e04fbde9abaf085422c5bb7208381ad6a37e1d4e15fc34f7b2e93098b65b4e`
- Elden Ring 1.17: `regulation-bin-ER-1.17.zip`
  - SHA-256: `553f7a6bf4b046b26d69ffd58d4d1e92e348190fcab1b79cc38314088007e1cd`

The September 2 binary `.param` files are authoritative. Older generated XML
found under `/tmp` was rejected after its timestamps and file sizes did not
match the supplied archives.

## Calculator refresh

The generated calculator bundles were rebuilt directly from the binary tables:

- ERR: 529 named weapons and 6,302 affinity variants.
- Elden Ring: 480 named weapons and 3,216 affinity variants.
- Weapon base damage, requirements, scaling, element-correction references,
  scaling curves, reinforcement profiles, maximum upgrade levels, weights,
  weapon category/type IDs, and role flags came from the current binaries.
- Armor, talisman, class, HP, FP, stamina, and equip-load source values were
  refreshed through the same version-pinned build step.
- Display names remain joined by stable regulation row ID; player-facing names
  are not inferred from numeric values.

## Hand Ballista finding

ERR 2.3.3.2 row `44000000` defines the Hand Ballista as:

- ranged/bolt weapon;
- 162 base physical attack;
- 32 Strength and 14 Dexterity required;
- reinforcement profile `13100`, with a contiguous +0 through +25 path;
- 5.0 physical attack multiplier at +25;
- no physical attribute correction through its element-correction profile.

Its verified weapon-only maximum is therefore `162 × 5.0 = 810` sheet AR.
That is not a DPS result and does not include ammunition damage/effects, reload
time, fire rate, range, motion values, or target flat defense.

The numerical value was valid; placing it in the default melee recommendation
was not. Boss matchups now default to melee and expose separate Melee, Ranged,
Casting tools, Shields, and All roles. The All view explicitly warns that the
roles are not directly comparable.

## Role coverage

ERR affinity variants:

- Melee: 4,634
- Ranged: 32
- Casting tools: 50
- Shields: 1,586

Elden Ring affinity variants:

- Melee: 2,297
- Ranged: 31
- Casting tools: 33
- Shields: 855

## Regression contract

Automated checks pin the Hand Ballista to 162 base physical attack, +25,
ranged classification, and 810 maximum weapon-only AR. Separate regression
coverage ensures ranged weapons do not appear in melee boss-matchup results and
that the matchup API honors an explicit role scope.
