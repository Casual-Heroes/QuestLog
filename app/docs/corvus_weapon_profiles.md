# Alfador: ER/ERR casting and target-free weapon status profiles

Candidate implementation; activate with the owner-run QuestLog service restart.

## Shared native-status filters

Weapon catalog and calculation rows expose `innate_statuses`,
`native_status_verified` and `native_affinity`. Classification uses the native
Standard variant (or sole fixed variant), never selected affinities/buffs/Enkindling.
Unknown native data fails closed when filtering.

Public weapon rankings and boss-matchup routes accept `innate_status`: empty
(all), `any`, `none`, `bleed`, `frost`, `poison`, `scarlet_rot`, `sleep`,
`madness`, `death_blight`. Corvus weapon-rankings accepts the same top-level field;
Corvus boss-matchup accepts it under `options`. Existing supported-game and
authorization boundaries remain unchanged. Filtering precedes result limits.

Weapon database, builder picker and boss page share a Filters panel with native
status, requirements, affinity compatibility, upgrade path and weight. Removable
chips and Clear filters preserve game/build URL bindings. No saved build changes.
This document does not claim that Server B has registered the updated tool.

## Lookup versus calculation

Ordinary ER/ERR gateway search and record-detail responses also include the
bounded `reference_profile` and an `agent_actions.weapon_compare` descriptor.
They no longer require Alfador to infer casting power from raw graph IDs.

`GET /api/v1/corvus/err/weapons/?q=Academy%20Glintstone%20Staff` keeps its
decoded domain data and adds a `reference_profile` with explicitly identified
reference stats (10 in each attribute, maximum upgrade, Standard if available).
It also returns `comparison_endpoint`. These reference values are not the
player's build and may fail equipment requirements. Do not describe them as
the tool's maximum possible casting power.

Use `POST /api/v1/corvus/weapon-compare/` for meaningful stat-aware comparisons.
It now supports both `err` and `elden_ring`, with isolated regulation/calculators.
It accepts one to four configurations. Existing saved-build/snapshot selectors
remain supported. These authenticated calls require `corvus:calculate:self`
and do not save, restore or change a build. Domain reads require
`corvus:read:self`. No credential rotation or automatic permission upgrade.

## Without a saved build

```json
{
  "game": "err",
  "reference_stats": {"strength": 12, "dexterity": 12, "intelligence": 60},
  "weapons": [
    {"name": "Academy Glintstone Staff", "affinity": "Standard", "upgrade_level": 25},
    {"name": "Astrologer's Staff", "affinity": "Standard", "upgrade_level": 25}
  ],
  "objectives": ["sorcery_scaling", "sheet_ar"]
}
```

Unspecified reference attributes default to 10 and the response returns all
eight stats. Omitted upgrade means that weapon path's maximum. Explicit upgrade
must be an integer within that path's limits. Attribute names/values are strictly
validated. Reference stats cannot override a selected saved build or snapshot.
The reference response has `build.source: reference_stats`; it invents neither
a saved build nor a rune level. No private build lookup occurs in this mode.

## With a saved build

Use the same request with an authorized `saved_build_id` in place of
`reference_stats`. Ownership is derived from the authenticated credential.
The selected build must match the requested game. Changing private IDs does not
change authority. Existing grant revocation/authentication boundaries apply.

## Returned weapon fields

- `ar`, `damage_breakdown`: weapon sheet AR/channels, not spell damage or DPS.
- `scaling`: upgrade-adjusted STR/DEX/INT/FAI/ARC grades.
- `attribute_damage_contributions`: upgraded base and attribute contributions
  by damage channel, with a requirement-penalty flag. These precede conditional
  damage multipliers and displayed totals may round.
- `sorcery_scaling`, `incantation_scaling`: separate casting values; null means
  that the weapon does not support that casting type.
- `spell_scaling`, `casting_attribute_contributions`: damage-channel-specific
  casting values/contributions. Do not treat scaling as damage per cast.
- `status_buildup`: upgrade/stat-adjusted weapon buildup for each status.
- `status_application`: decoded weapon-status component per connected attack
  row, with attack-param ID, multiplier, family and per-status application.
- Requirements, unmet attributes, weight, release evidence and database URL.

`status_application.status` is `available`, `insufficient_data` or
`not_applicable`. Missing modifiers are unknown, never assumed 100%. An explicit
zero remains zero. Formula: rounded sheet buildup × decoded status modifier.
Hypothetically, 100 Bleed × 0.65 yields 65 buildup for that connected attack row.

The active release exposes representative light, heavy, charged and jumping
rows—not every animation, dual-wield contact or multi-hit sequence. Never sum
these rows into an invented combo. Attack-specific flat effects, projectiles,
skills and unselected buffs are outside this component. Source release/hash
remain attached; missing sequences must stay unverified.

No target is needed for these application values. A target is needed for
immunity/resistance, repeated proc thresholds, decay and hits-to-proc analysis.
Without verified contact timing, per-hit buildup also cannot establish buildup
per second or prove which weapon procs sooner in elapsed time.

Status modifiers are read from the current game's decoded
`AtkParam_Pc.statusAilmentAtkPowerCorrectRate_byPoint`, not inferred from damage,
stance or the similarly named generic SpEffect correction. Responses distinguish
the current attack-param release from the representative move-mapping release.

## Controller behavior

Discover the updated manifest. For "which staff casts harder", call comparison
with the requested/common stats and `sorcery_scaling`; do not rank by staff melee
AR or conclude scaling is absent because a raw lookup was used. For seals use
`incantation_scaling`. For a boss-specific question use the existing boss tools
and preserve their assumptions. Explain requirements and tradeoffs, not a
universal winner. Existing generic `casting` objective remains supported.

## Site and activation

Both quick/detailed weapon tables display casting and status separately from
weapon AR. Contact values and attribute breakdowns expand on demand. The same
calculator/profile helper supplies affinity comparisons and the API.

Python/template changes only: no static bundle was changed and collectstatic is
not needed. The owner restarts `casualheroes`, then reloads the database page.
Source tests do not establish a live authenticated Server B tool invocation.

## Database loading performance

The version-pinned ER/ERR calculation bundles are loaded once per worker.
Only public game facts are cached: owned builds, effective player stats,
authorization decisions and calculated player results are not put in that cache.
Release activation still requires a worker restart, as with the existing catalog
loaders. Hash/version validation runs on a cold load; failures are not cached.

The website requests `compact=1` on its public weapons catalog, omitting only
`ar_preview_variant` (the local builder retains its unchanged default response).
Display stats, acquisition/map evidence and identity fields remain present.
The catalog renders independently of build/calculation completion; a calculation
failure leaves browsing available and reports the failure explicitly.

`GET /api/soulslike/weapons/rankings/` accepts optional repeated `weapon` names
(one to four, each at most160 characters) to calculate a narrow subset. Omitting
the filter preserves the full-ranking behavior. Baselines use one weapon; the
comparison panel uses its selected weapons rather than fetching another entire
catalog per affinity. This public, non-persistent route does not accept private
build identifiers or change Corvus scope enforcement.

In-page comparison requests are coalesced with a bounded cache keyed by game,
attributes, affinity and selected names. New main calculation requests cancel
older fetches and reject stale results; old comparison successes/errors cannot
replace a newer selection. Browser memory is page-local; no private build
documents or credentials are persisted by this optimization.

Local read-only measurements (not an end-to-end browser SLA): warm ERR rankings
fell from about0.76s to0.10s; the catalog response shrank from1.46MB to1.10MB;
a one-weapon baseline was about2.9KB instead of a1.08MB ranking response.
Cold workers still pay the initial verified catalog/map loading cost.
