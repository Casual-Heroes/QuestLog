# Dragon's Dogma 2 V7 implementation receipt

Receipt status: source implementation validated; production publication not
performed

## Authority

- Game ID: `dragons_dogma_2`
- Steam build: `25290080`
- Release ID: `dd2-25290080-site-v7-enemy-wiki-corrected`
- Revision: 5
- Archive SHA-256:
  `5237352506acac377ce4273fe03e2d72068bb8db1bad47c9ac4e439a3d55efc0`
- Manifest SHA-256:
  `8bb753b0cfaaafa7267d72063a1912074600b8af07c486777866dd870a1fe4bf`
- Manifest coverage: 1,200 payload files plus the manifest; all paths, sizes,
  hashes and archive names verified before planning the import
- Release readiness blockers in authority: none

## Implemented architecture

- Generic release, entity, relation, asset, build and build-version storage is
  created by the idempotent `ensure_game_wiki` management command.
- `game_wiki.py` provides the reusable adapter registry, active release,
  pagination, detail relations, search, opaque routes and spoiler projection.
- `dd2_import.py` verifies the complete authority before producing normalized
  public and internal rows. Publication requires explicit activation.
- `dd2_wiki.py` supplies DD2 entities, slots, builder normalization and theme
  tokens without cloning the shared page primitives.
- R4 adds authority-backed quest, reward, NPC, layered schedule, affinity,
  Pawn badge and merchant surfaces. Relation-level spoiler flags protect NPC
  relationships, quest rewards, schedule overrides and gated merchant stock.
- R5 replaces the withdrawn variant-first enemy surface. Public enemy routes,
  cards and search rows now come from 70 publishable family records. All 239
  exact variants remain private joined records for the variant selector,
  matchup calculations, status thresholds, locations and drops.
- The canonical builder remains
  `/soulslike/builder/?game=dragons_dogma_2`.
- Existing authentication, verified-user sessions, CSRF and Journey ownership
  remain the account and lifecycle boundary.
- `sl_wiki_player_records` connects a wiki record to an optional owned Journey,
  purpose, private note, progress state, checklist, Current Objective, Up Next
  and owned build without introducing a second bookmark or account system.
- The returning-player hub resumes the newest active DD2 Journey and restores
  saved records, recent records and builds. Build state distinguishes Arisen,
  Main Pawn and party planning.
- Deleting a Journey removes its attached DD2 record context. The approved
  irreversible full-account deletion routine purges DD2 player records, build
  versions and builds before removing the account, while tolerating an absent
  or partially installed additive wiki schema.

## Player-facing routes and APIs

- Database home: `/soulslike/database/dragons-dogma-2/`
- Global search: `/soulslike/database/dragons-dogma-2/search/`
- Equipment comparison: `/soulslike/database/dragons-dogma-2/compare/`
- Shared entity indexes/details below the game database route
- Enemy and boss matchups below the game database route
- Search: `/api/soulslike/wiki/dragons_dogma_2/search/`
- Manifest asset delivery below `/api/soulslike/wiki/<game_id>/assets/`
- DD2 catalog, matchup and saved-build mutations below the existing
  `/api/soulslike/dragons-dogma-2/` namespace

The landing page exposes direct player paths for global search, equipment
comparison, acquisition sources, locations/map markers and build planning.

## Dry-run import receipt

| Entity | Count |
| --- | ---: |
| Public items | 609 |
| Weapons | 462 |
| Armor | 539 |
| Rings | 90 |
| Vocations | 10 |
| Skills | 363 |
| Augments | 53 |
| Enhancements | 466 |
| Enemy families | 96 (70 public) |
| Exact enemy variants | 239 (joined, non-page records) |
| Boss profiles | 86 |
| Internal items | 445 |
| Enemy status | 239 |
| Status profiles | 200 |
| Status targets | 253 |
| Level increments | 998 |
| Acquisition sources | 2,845 |
| Areas | 24 |
| Locations | 300 |
| Map markers | 832 |
| Placements | 1,659 |
| Formula records | 4 |
| Quests | 164 (123 public) |
| Quest rewards | 223 (184 page records) |
| NPCs | 1,706 (1,058 public) |
| NPC schedules | 5,010 |
| Affinity actions | 44 |
| Pawn badges | 59 (19 public) |
| Merchants | 51 |
| Merchant stock entries | 1,134 |
| Internal shop tables | 45 (non-page evidence) |
| Assets | 1,137 |
| Deduplicated stable-ID relations | 72,950 |

The public item/equipment total is exactly 1,700. Enhancement source keys
`1014` and `2008` remain only in excluded provenance. They do not create items,
profiles, search rows, builder choices or routes.

Spoiler-policy assertions found 47 concealed enemy families, 143 concealed
enemy variants, 47 concealed bosses,
94 concealed item/equipment records and 5,010 relationship-concealed schedule
records. Unknown policy states fail import. Nested merchant stock and related
search queries apply the same reveal boundary before serialization.

## Calculation receipt

- Fixed-point level growth, cap behavior and unscaled vocation correction are
  implemented from the supplied documents.
- The level 4 Mage golden observation produces Attack 37.2, Defence 42.2,
  MagicAttack 72.6 and MagicDefence 71.2.
- The ordinary magick golden observation produces raw damage
  `16.703998650074026...` within supplied tolerance.
- Unsupported minimum, guard, perfect guard, fixed-damage and full-simulation
  branches return unavailable and no numeric estimate.

## Verification completed

- 79 focused DD2 R5 authority, family/variant projection, matchup, retention,
  and account-deletion tests passed for this correction.
- 59 builder, boss-catalog, Game Hub, data-sync and write-security regression
  tests also passed without changing ER/ERR behavior.
- 138 focused DD2, catalog-sync, Game Hub, Journey, play-session, run-section,
  privacy and saved-build-history tests passed after the approved
  account-deletion expansion.
- 362 SoulsLike regression tests covering ER, ERR and shared hub behavior
  passed. The suite's expected unavailable-MySQL fallback log is not evidence
  of a production database connection.
- `manage.py check` passed with only the pre-existing `admin_tools.W001`
  configuration warning.
- Python compile checks and `git diff --check` passed.
- The R5 authority dry-run reproduced the same hashes, counts, exclusions,
  1,137 assets and 72,950 relations without a database write. It verified 239
  variants with HP, physical defense, magick defense and elemental masks, and
  70 public families passing the HP, defense, element, audited-status,
  location and audited-drop publication gate.
- The Skeleton acceptance fixture resolves to one public family, 18 exact
  variants, a 1,000–4,200 HP range, Light weakness, 10 named locations and
  variant-attributed status/drop records.
- Codex Security scan `5dc1aa29-e556-447f-b365-5f798f1dab5c` completed with
  zero reportable findings. Its immutable snapshot warning and post-scan
  validation are documented in the security evidence.
- A deterministic CycloneDX 1.5 SBOM contains 190 Python and npm components.

## Rollback and publication state

Source validation is complete. No production database write, schema apply,
asset staging, release activation, process reload, public deployment, backup,
restore, or rollback exercise was performed. Therefore this receipt does not
claim that the feature is live.

The importer keeps a staged release non-public until explicit `--activate`.
Activation retires the prior active row only inside the database transaction.
The maintenance run must still prove backup and restore, import idempotency on
the real database, failed-import invisibility, activation, rollback to the
previous release, security headers, monitoring and staging accessibility.

## Remaining release blockers

1. Review and commit the source change set.
2. Run the repository CI security, dependency, secret, license and integration
   gates on the final commit.
3. Perform the staging accessibility and responsive audit.
4. Use an approved maintenance window for backup, schema apply, staged import,
   second import/idempotency comparison, rollback exercise and activation.
5. Reload the intended services and verify the deployed endpoint, headers,
   logs, alerts and cross-game smoke tests.
