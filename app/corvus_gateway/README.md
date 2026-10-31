# QuestLog Corvus read gateway

The Corvus gateway is an owner-bound, read-only API for QuestLog game data.
It does not expose arbitrary SQL, filesystem access, admin records, moderation
records, credentials, or another member's private resources.

## Authentication

Every request requires a dedicated token:

```http
Authorization: Bearer qlp_...
```

The token must have `corvus:read:self`. A calculation-enabled token may also
carry `corvus:calculate:self`; wildcard, write, act-as, and unrelated scopes
are rejected. `X-QuestLog-Actor-User` is always rejected. Read routes accept
only `GET`/`HEAD`; non-persistent calculation routes accept only `POST` with
JSON.

## Discovery and public game data

```text
GET /api/v1/corvus/manifest/
GET /api/v1/corvus/games/
GET /api/v1/corvus/knowledge/?q=Godfrey+Icon&games=elden_ring,err&category=talismans
GET /api/v1/corvus/games/{game}/categories/
GET /api/v1/corvus/games/{game}/records/?category=&limit=100&offset=0&q=
GET /api/v1/corvus/games/{game}/records/{record_id}/
GET /api/v1/corvus/games/{game}/search/?category=&q=term&limit=20
```

The active game registry currently includes Elden Ring, Elden Ring Reforged,
Mortal Shell II, No Rest for the Wicked, Remnant II, Dragon's Dogma 2,
Enshrouded, Final Fantasy XIV, Crimson Desert, and Helldivers 2. Catalogs use
their existing QuestLog release adapters; the gateway does not read arbitrary
handoff or regulation files.

Every result has a stable gateway `record_id`, normalized game and category,
player-facing name and summary, bounded JSON-safe source data, and a canonical
QuestLog URL. Category discovery provides counts and links back to both the API
and the matching QuestLog database view.

`location_evidence` normalizes acquisition summaries, acquisition records,
named locations, encounter placements, and evidence-backed map deep links from
every game adapter. Its `status` is either `available` or
`not_exposed_by_active_release`; clients must never infer a location when the
active release does not supply one. ER and ERR weapons use the same acquisition
resolver as their public detail pages. ER and ERR armor/talismans use their
checksum-pinned acquisition releases. MS2 weapons expose verified weapon-map
merchant records and prices while explicitly distinguishing a purchased map
from unknown world coordinates.

Search includes bounded nested player-facing fields, so areas, acquisition
hints, rewards, effects, and other structured catalog data can be queried even
when a game stores them below a payload object. Source records remain available
under `data`; normalization adds a common contract without discarding the
game-specific fields.

The knowledge endpoint federates the same evidence-backed adapters across one
or more games. Exact-name variants include a bounded field-level difference
set, allowing Corvus to compare ER and ERR without inventing missing effects.
MS2 weapon records include their complete compatible Tarstone records, exact
level effects, impact classifications, and acquisition evidence.

Examples used by the Corvus controller:

```text
# Location, effect, and ER-versus-ERR comparison in one response
GET /api/v1/corvus/knowledge/?q=Godfrey%20Icon&games=elden_ring,err&category=talismans

# Axatana acquisition, progression, and every compatible Tarstone
GET /api/v1/corvus/knowledge/?q=Axatana&games=mortal_shell_2&category=weapons
```

For MS2, `relationships.compatible_tarstones` carries each compatible stone's
description, slot, levels, effects, exact extracted metrics, and evidence
flags. `relationships.tarstones_by_impact` groups those choices by damage,
critical, sustain, Resolve, infusion, and other extracted impacts. Corvus may
recommend among compatible choices for a stated player objective; it must not
claim one universally best option when the data only establishes different
playstyle tradeoffs.

## Opening records on Windows

QuestLog does not launch programs on the Corvus computer. A public record may
include this declarative action:

```json
{
  "action": "open_default_browser",
  "url": "https://questlog.casual-heroes.com/...",
  "allowed_host": "questlog.casual-heroes.com",
  "requires_user_action": true
}
```

The Corvus controller must accept this action only from an authenticated
QuestLog response, require an explicit player action, parse the URL, require
HTTPS, and verify the exact `questlog.casual-heroes.com` host before launching
it. It must never open a URL copied from model text or user-supplied record
fields.

For a .NET Windows controller, the final launch step is:

```csharp
Process.Start(new ProcessStartInfo(validatedUrl) { UseShellExecute = true });
```

For a Python Windows controller, use `webbrowser.open(validated_url)` only
after the same scheme and host validation. The operating system then opens the
player's configured default browser.

## Elden Ring Reforged deep-data API

The ERR deep-data manifest exposes every field present in QuestLog's active,
decoded builder release through explicit bounded domains. It does not expose
arbitrary database tables, regulation files, SQL, or filesystem paths:

```text
GET /api/v1/corvus/err/manifest/
GET /api/v1/corvus/err/weapons/?q=Frenzied&limit=25&offset=0
GET /api/v1/corvus/err/armor/
GET /api/v1/corvus/err/talismans/
GET /api/v1/corvus/err/spells/
GET /api/v1/corvus/err/curios/
GET /api/v1/corvus/err/fortunes/
GET /api/v1/corvus/err/runeforging/
GET /api/v1/corvus/err/enkindling/
GET /api/v1/corvus/err/affinities/
GET /api/v1/corvus/err/bosses/
GET /api/v1/corvus/err/scaling-curves/
GET /api/v1/corvus/err/reinforcement/
GET /api/v1/corvus/err/enkindling-calculations/
GET /api/v1/corvus/err/runeforging-calculations/
GET /api/v1/corvus/err/fortune-calculations/
GET /api/v1/corvus/err/talisman-calculations/
```

The manifest is authoritative for the complete domain list and exact pinned
release. Collection domains are paged to keep model context and response size
bounded. Unknown or unresolved values remain explicit instead of being filled
from vanilla assumptions or model memory.

## Build-constrained weapon rankings

The non-persistent weapon-ranking endpoint evaluates the active ERR regulation
against one authenticated owner's saved build or one validated snapshot:

```text
POST /api/v1/corvus/weapon-rankings/
```

```json
{
  "game": "err",
  "saved_build_id": 11,
  "affinity": "Frenzied",
  "wield_mode": "dual_wield",
  "weapon_scope": "melee",
  "objective": "madness",
  "limit": 25,
  "offset": 0
}
```

Supported objective lanes are `sheet_ar`, `madness`, `status`, `lightweight`,
`casting`, and move-specific `stance`. Dual-wield compatibility is established by matching the pinned
`EquipParamWeapon` weapon-type ID. The result includes a shared weapon index,
paged pair rows, AR and damage channels, scaling, status buildup, requirements,
weight, stance/move evidence, skills where the stance release resolves them,
database links, and release evidence. It deliberately returns no universal
overall winner: a ranking is valid only for its requested objective.

For an explicit side-by-side table matching the site's comparison workflow,
submit one to four named weapon/affinity/upgrade configurations:

```text
POST /api/v1/corvus/weapon-compare/
```

```json
{
  "game": "err",
  "build": {"saved_build_id": 11},
  "weapons": [
    {"name": "Duelist Greataxe", "affinity": "Frenzied"},
    {"name": "Duelist Greataxe", "affinity": "Cold"}
  ],
  "objectives": ["sheet_ar", "madness", "lightweight"]
}
```

This returns separate objective rankings, exact damage channels, buildup,
requirements, weight, catalyst scaling, and decoded stance evidence. It never
turns the sheet-AR leader into an overall build winner.

Spell comparison follows the same one-to-four contract and decodes the pinned
`Magic -> Bullet -> AtkParam_Pc` references instead of asking the model to
invent motion values:

```text
POST /api/v1/corvus/spell-compare/
```

The response includes FP/stamina/slot costs, requirements, school categories,
direct projectile and attack rows, direct motion and stance values, catalyst
scaling, and applicable held-catalyst school bonuses. Objective lanes include
`relative_power`, `power_per_fp`, `power_per_slot`, `stance`, and
`stance_per_fp`. The legacy objective names `damage_per_fp` and
`damage_per_slot` remain accepted aliases for existing clients. The
relative index is explicitly not final enemy damage: recursive child bullets,
charge state, target defense/negation, and unverified hit counts remain named
boundaries rather than hidden assumptions.

Catalysts are ranked independently of the melee affinity filter so a Frenzied
weapon audit can still evaluate Standard-affinity seals and staves:

```text
POST /api/v1/corvus/catalyst-rankings/
```

Every regulation-valid catalyst affinity is evaluated against the selected
build's effective stats. School-specific held bonuses remain attached evidence
and are applied only when a spell comparison supplies a matching category.

## Deterministic ERR build audits

Complete build planning uses one server-orchestrated request rather than
depending on optional model tool selection:

```text
POST /api/v1/corvus/build-audit/
```

```json
{
  "game": "err",
  "saved_build_id": 11,
  "objectives": [
    "madness", "sheet_ar", "stance", "survivability", "lightweight"
  ],
  "affinity": "Frenzied",
  "wield_mode": "dual_wield",
  "sections": [
    "stats", "weapons", "skills", "armor", "talismans", "runes",
    "crystal_tears", "enkindlings", "fortunes", "curios", "spells",
    "catalysts"
  ],
  "constraints": {
    "preserve_rune_level": true,
    "owned_items_only": false,
    "requirements_met": true,
    "roll_type": "medium",
    "physick_active": false
  }
}
```

The endpoint loads the exact owner-bound build, runs the existing weapon
optimizer for each relevant objective, evaluates armor combinations against
the requested roll threshold, evaluates all four-item combinations from the
calculation-ready talisman contract, evaluates deterministic Crystal Tear
pairs, and loads the versioned skill, rune, Enkindling, Fortune, Curio, spell,
and catalyst contracts. `physick_active` distinguishes a prepared flask recipe
from effects that are active for the requested calculation.
It returns objective-specific packages and deliberately sets
`overall_winner` to `null`.

`owned_items_only: true` is rejected until QuestLog has a complete owner-item
inventory for ERR. The server will not silently broaden that constraint to the
entire catalog.

Every requested section is returned with exactly one status: `complete`,
`unsupported`, `insufficient_data`, or `not_applicable`.
`all_requested_sections_resolved` is true only when every requested section is
present with one of those statuses. This distinction prevents a controller or
model from treating an uncalled tool as evidence that no record exists.
An unresolved or duplicated saved spell is isolated under
`sections.spells.rejected_spells` with its original error code and message;
other valid spells and every non-spell section continue to calculate.
Non-projectile spells such as ERR's Frenzyflame Armament resolve through the
same decoded conditional-combat contract used by the builder and boss matchup,
including coating duration, seal coefficient, Fire rate, Madness, and stance
events; they are not rejected for lacking a Magic-to-Bullet chain.
The resolver joins the complete player-facing ERR Goods spell catalog to raw
Magic rows by regulation ID, so DLC and Reforged spells with blank or differing
internal Magic names retain their localized site name and decoded calculations.
It decodes projectile spells through Magic to Bullet to AtkParam, contact spells
through direct Magic to AtkParam references, and utility/buff spells through a
bounded Magic to SpEffect chain. Every public ERR spell must satisfy one of
those paths or an explicit conditional-combat contract in the regression suite.
Calculation-ready evidence is ranked. Conditional Curio and Minor Fortune
values retain their trigger instead of being discarded or folded into permanent
sheet totals. Selected Binding Rune copy tiers expose their exact multiplier or
stat delta. Descriptive-only Crystal Tears are retained as excluded evidence
without making the deterministic Tear lane incomplete. The audit is read-only,
emits a deterministic result digest, and keeps canonical rune level separate
from modifier-adjusted effective stats.

Talisman families are validated with the pinned
`EquipParamAccessory.accessoryGroup`; mutually exclusive variants such as the
two Marika seals cannot appear together. Until every selected talisman effect
and condition is calculation-ready, valid combinations are returned under
`candidates`, not `recommendations`. Skills follow the same rule when only
compatibility and costs are verified. A compact `model_summary` contains the
top evidence and section statuses for an AI turn while the full response keeps
the complete site report.

Two complete saved-or-snapshot audits can be compared with the same objectives
and constraints:

```text
POST /api/v1/corvus/build-audit-compare/
```

The response preserves both audit documents, reports each section's status on
both sides, and leaves `overall_winner` null so the caller must explain the
objective-specific tradeoffs.

## Owner resources

```text
GET /api/v1/corvus/me/
GET /api/v1/corvus/me/builds/
GET /api/v1/corvus/me/journeys/
GET /api/v1/corvus/me/live-sessions/
GET /api/v1/corvus/me/characters/
GET /api/v1/corvus/me/collections/
GET /api/v1/corvus/me/objectives/
GET /api/v1/corvus/me/inventories/
GET /api/v1/corvus/me/realms/
GET /api/v1/corvus/me/ffxiv/
```

## Authoritative ER/ERR build calculations

QuestLog performs build math. Corvus receives versioned calculated results and
must not recreate regulation formulas in a prompt or controller:

```text
GET  /api/v1/corvus/me/builds/{game}/{build_id}/analysis/
POST /api/v1/corvus/build-analysis/
POST /api/v1/corvus/build-compare/
POST /api/v1/corvus/boss-matchup/
POST /api/v1/corvus/boss-compare/
POST /api/v1/corvus/weapon-rankings/
POST /api/v1/corvus/weapon-compare/
POST /api/v1/corvus/catalyst-rankings/
POST /api/v1/corvus/spell-compare/
POST /api/v1/corvus/build-audit/
POST /api/v1/corvus/build-audit-compare/
```

The saved-build route requires `corvus:read:self` and includes the owner in the
build query. Missing and foreign-owned IDs produce the same `build_not_found`
response. Snapshot analysis and comparison require
`corvus:calculate:self`. They validate bounded JSON in memory and never insert,
update, delete, publish, or save a build.

`hydrated_equipment` resolves saved weapon, armor, talisman, and spell IDs
through the same release-pinned player catalogs used by the website. Equipped
records include their display name, effects and stats exposed by that catalog,
acquisition evidence, direct database URL, and browser action. A saved ID that
cannot be resolved is retained with `status: unresolved` and a specific entry
in `resolution_errors`; it is never silently dropped or presented as a bare ID.

Snapshot analysis accepts the existing ER/ERR builder fields:

```json
{
  "game": "err",
  "build_snapshot": {
    "name": "Local plan",
    "vigor": 40,
    "strength": 55,
    "rh1_weapon_name": "Greatsword",
    "rh1_affinity": "Heavy",
    "weapon_upgrade_levels": {"rh1": 25}
  }
}
```

Comparison sides select exactly one owner build or one validated snapshot:

```json
{
  "game": "err",
  "left": {"saved_build_id": 11},
  "right": {"build_snapshot": {"name": "Alternative", "vigor": 45}},
  "metrics": ["weapon_ar", "spell_scaling", "status_buildup", "survivability"]
}
```

Responses use `questlog.build-analysis.v1` or `questlog.build-compare.v1` and
include the exact game release, regulation digest, calculator version, input
digest, result digest, hydrated equipment, calculations, limitations, and
allowlisted source evidence. Conditional or move-specific values remain
explicitly unavailable rather than being guessed. The manifest advertises the
routes, schemas, supported games, limits, scopes, and whether the current token
has calculation authority.

Boss matchup requests select one owner build or validated in-memory snapshot:

```json
{
  "game": "err",
  "boss": {
    "key": "Starscourge Radahn",
    "journey_cycle": 0,
    "phase": ""
  },
  "build": {"saved_build_id": 11},
  "options": {
    "weapon_scope": "all",
    "limit": 25,
    "physick_active": false
  }
}
```

The `questlog.boss-matchup.v1` response uses the same version-pinned engine as
the website. It returns the selected encounter profile and phase, damage and
status defenses, exact equipped-weapon results, equal-investment alternatives,
stance context, available and active conditional-effect controls, explicit
calculation boundaries, direct boss/weapon/map links, release digest, and
deterministic result digest. It never treats an
incomplete combat profile or an inactive conditional effect as verified.

For the exact "indexed local plan versus saved QuestLog build against one
boss" workflow, use the dedicated comparison operation. Each side can carry
its own Physick and conditional-effect state:

```json
{
  "game": "err",
  "boss": {"key": "Elden Beast (Elden Throne)", "journey_cycle": 0},
  "left": {
    "label": "Haima Spellsword",
    "build": {"build_snapshot": {"vigor": 37, "rh1_weapon_name": "Greatsword"}},
    "options": {"physick_active": false, "active_effect_ids": []}
  },
  "right": {
    "build": {"saved_build_id": 11},
    "options": {"physick_active": true, "active_effect_ids": []}
  }
}
```

The `questlog.boss-matchup-compare.v2` response contains both complete build
analyses and both boss-matchup documents. It returns a holistic scorecard for
weapon output, sorcery/incantation scaling, status, stance, health, FP,
stamina, defenses, poise, equip load, and conditional effects. It does not
declare one universal winner without a player objective and constraints. A
separate damage lane identifies the evidence-backed leader for normalized
100-motion damage and explicitly labels that result as per-hit rather than
DPS. Boss
search records expose the exact `agent_actions.boss_matchup.boss_key`; clients
must pass that key instead of guessing from the shorter display name.

Private queries derive the owner from the token and include that owner in each
database query. Tables, columns, joins, and ordering are explicit allowlists.
Missing optional game tables are reported under `unavailable_sources` rather
than discovered dynamically.

Pagination is bounded to 250 records per source per request. Responses are
`no-store` and use the `questlog.corvus.v1` schema identifier.

## Token creation

An administrator creates the credential into a new file outside the repository:

```bash
python manage.py manage_corvus_token create \
  --owner-user-id USER_ID \
  --expires-days 90 \
  --include-calculations \
  --output-env /secure/path/corvus.env
```

The command never prints the token. It writes a mode `0600` file containing
`QUESTLOG_BASE_URL` and `QUESTLOG_API_TOKEN`; QuestLog stores only the token
hash. An existing read-only token can be granted only the non-persistent
calculation capability without rotating its secret:

```bash
python manage.py manage_corvus_token enable-calculations CLIENT_KEY
```

Use `manage_corvus_token revoke CLIENT_KEY` to revoke either token type.
