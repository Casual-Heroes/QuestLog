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
only `GET`/`HEAD`; the two non-persistent calculation routes accept only
`POST` with JSON.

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
```

The saved-build route requires `corvus:read:self` and includes the owner in the
build query. Missing and foreign-owned IDs produce the same `build_not_found`
response. Snapshot analysis and comparison require
`corvus:calculate:self`. They validate bounded JSON in memory and never insert,
update, delete, publish, or save a build.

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
