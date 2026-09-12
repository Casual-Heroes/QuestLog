# EldenTracker server-data and calculation handoff

## One-link bootstrap

Give the app developer or coding agent this single URL:

```text
https://questlog.casual-heroes.com/api/soulslike/data/handoff/
```

It contains the complete integration contract. The directly downloadable reference
updater is available at:

```text
https://questlog.casual-heroes.com/api/soulslike/data/reference-client/
```

Both URLs are developer references. The production app must only auto-download the JSON
manifest, immutable datasets, and advertised JSON live resources.

## Mandatory desktop login security contract

QuestLog rejects desktop login requests that do not contain a valid, high-entropy
`state` value. The desktop app must complete every step below before opening a new
login session:

1. Generate a fresh value with `secrets.token_urlsafe(32)` for every login attempt.
2. Bind the callback listener only to `127.0.0.1:9457`.
3. Open `/listener/auth/?state=<url-encoded-state>` in the browser.
4. Accept only `GET /callback` on the local callback listener.
5. Require both `code` and `state` in that callback.
6. Compare the returned state with the expected value using
   `secrets.compare_digest()` before exchanging the code.
7. Reject missing or mismatched state and stop the callback listener. Never exchange
   a code from a rejected callback.

Reference flow:

```python
import secrets
from urllib.parse import parse_qs, urlencode, urlparse

expected_state = secrets.token_urlsafe(32)
login_url = (
    f"{base_url}/listener/auth/?"
    + urlencode({"state": expected_state})
)

# Open login_url, then receive the loopback request.
parsed = urlparse(callback_path)
params = parse_qs(parsed.query)
code = params.get("code", [""])[0]
returned_state = params.get("state", [""])[0]

if parsed.path != "/callback":
    raise LoginError("Unexpected desktop login callback path")
if not code or not returned_state:
    raise LoginError("Desktop login callback was incomplete")
if not secrets.compare_digest(returned_state, expected_state):
    raise LoginError("Desktop login state did not match")

# Exchange the code only after every check succeeds.
```

Do not reuse or log the state, one-time code, or API key.

### Windows credential storage

Store the listener API key in Windows Credential Manager through `keyring`. Use a
stable service and account name:

```python
KEYRING_SERVICE = "QuestLog.EldenTracker"
KEYRING_ACCOUNT = "listener_api_key"
```

After a successful exchange:

1. Store the key with `keyring.set_password()`.
2. Read it back with `keyring.get_password()` and verify the exact value using
   `secrets.compare_digest()`.
3. Remove `api_key`, `listener_api_key`, tokens, and authorization headers from the
   in-memory settings object, then save the sanitized settings atomically.
4. If Credential Manager fails, keep the key in memory for the current process only.
   Never write a plaintext fallback. Tell the user that login cannot persist until
   Windows Credential Manager is available.

For a legacy `settings.json`, first store and verify its key in Credential Manager.
Only after that succeeds may the app remove the plaintext fields and atomically replace
the settings file. If secure migration fails, leave the old file untouched, do not use
its plaintext key for a normal signed-in session, and show a migration error. On logout,
delete the Credential Manager entry and sanitize any legacy secret fields.

## Decision

An account is **not** required to run EldenTracker or receive game-data updates.
The app has two independent server connections:

1. The public catalog connection downloads factual game data and regulation-derived
   calculation inputs. It sends no listener key and works before login.
2. The existing Profile/run connection uses `X-Listener-Key` for cloud builds, live
   runs, deaths, boss focus, and profile restore.

The app must ship with one known-good bundled snapshot. On launch it checks the public
manifest, downloads only changed JSON, validates it, and atomically replaces its cache.
If QuestLog is unavailable, the app uses its last verified cache, then the bundled
snapshot. It never downloads or executes Python, DLLs, scripts, or arbitrary code.

This removes the need to manually maintain two copies of boss, weapon, armor, class,
and ERR regulation data. Formula implementations remain versioned app code. A bumped
`calculation_contract_version` tells an old app to retain its old calculation data and
show an update-required notice instead of silently calculating with an incompatible
algorithm.

## Desktop build history and restore API

Saved Elden Ring and Elden Ring Reforged builds have immutable, owner-only history.
History uses the same listener key, app-version header, and stable build identifier as
the desktop build-detail API:

```http
GET /api/soulslike/desktop/builds/<id-or-share-token>/history/?game=err
X-Listener-Key: ql_...
X-App-Version: <installed app version>
```

The list response is newest first. Each `versions` entry contains:

- `version`: the permanent revision number;
- `status`: `current`, `old`, or `archived`;
- `status_label`: the server's player-facing lifecycle label;
- `reason`: `created`, `save`, `restore`, or `imported`;
- `created_at`: Unix seconds;
- `changes`: the player-readable differences from the immediately preceding revision;
- `summary`: build name, description, level, class, RH1, and LH1;
- `retention_protected` and `expires_at`: archive-retention metadata.

The top-level response also supplies `build_id`, `share_token`, `game`, `can_restore`,
and the active retention policy. The app must render the returned `status_label` and
must not infer lifecycle from dates. Version 1 normally has no changes because it has
no predecessor.

Fetch one exact snapshot by adding its version:

```http
GET /api/soulslike/desktop/builds/42/history/?game=err&version=3
X-Listener-Key: ql_...
X-App-Version: <installed app version>
```

That response adds `selected_version` and `snapshot`. To restore it, POST the snapshot
to the existing desktop collection endpoint, adding the stable current build ID and
the source history version:

```python
history = get_json(
    f"/api/soulslike/desktop/builds/{build_id}/history/",
    params={"game": game, "version": selected_version},
)
payload = dict(history["snapshot"])
payload["build_id"] = history["build_id"]
payload["history_restore_version"] = history["selected_version"]
post_json(
    "/api/soulslike/desktop/builds/",
    params={"game": game},
    json=payload,
)
```

A restore never deletes or rewinds history. It saves the selected snapshot as a new
Current revision, moves the former Current revision to Old, and moves older revisions
through Archived. Always send `build_id`; matching only by name is retained solely for
older desktop releases and can select the wrong identity after a rename.

Expected errors are `400` for an unsupported game or invalid request, `401` for a
missing or invalid listener key, `404` when the build or requested version is not owned
by that account, and `409` if restoring an older name would collide with another owned
build. Do not use the browser-session history endpoints from the desktop app.

## Public API added to QuestLog

No authentication or CSRF token is required:

```http
GET /api/soulslike/data/manifest/
GET /api/soulslike/data/<dataset>/<sha256-revision>/
```

Current content-addressed datasets:

- `vanilla_calculations`: Elden Ring 1.17's 12 starting classes, 3,216 verified
  named weapon/affinity variants, 723 armor rows, 153 talismans, 245 named
  spells, deterministic talisman and selected-Physick modifiers,
  AR curves, AEC rows, every reinforcement level, and exact HP/FP/Stamina/
  equip-load curves verified against the supplied `regulation.bin`. Conditional
  combat and move-specific buffs are intentionally descriptive-only.
- `err_calculations`: ERR v2.3.3.2 classes, 529 named weapons and all 6,302
  named affinity variants, armor (including defenses and resistances),
  regulation-named talismans and magic, AR curves, AEC rows, reinforcement
  levels, HP/FP/Stamina lookup curves, ERR weight sources, and the deterministic
  Enkindling calculation contract (rarity tiers, non-stacking rule, stats,
  HP/FP/Stamina, equip load, poise, and typed sheet-AR bonuses), plus the
  deterministic ERR talisman calculation contract.
- `aow_regulation`: regulation-derived ER 1.17 and ERR 2.3.3.2 Ash of War
  compatibility, affinity rules, exact FP inputs, native weapon skills, and
  ERR Enkindling affix/rarity variants.
- `boss_combat`: exact ER 1.17 and ERR 2.3.3.2 `NpcParam` base HP,
  stance, defenses, damage negation, and status thresholds for safely joined
  boss identities. Final map/event scaling is not included.
- `bosses_err`: canonical ERR boss registry plus supplemental encounters.
- `bosses_vanilla`: canonical vanilla boss registry.
- `err_maps`: ERR-only decoded MSB entities for 964 maps. Vanilla maps were
  not supplied. See the resolution contract below before displaying names.
- `nrftw_items`: No Rest for the Wicked item, weapon, armor, ring, recipe,
  housing, rune, and gem catalog for the pinned Steam build.
- `nrftw_entities` (schema v2): combat profiles, level-scaled HP and base
  damage, affixes, defenses, weaknesses, resistances, and resolved loot rows.
- `nrftw_modifiers`: localized runes, gems, enchantments, and effects.
- `nrftw_balance`: versioned balance sections and source values.
- `nrftw_calculations`: intrinsic weapon progression and calculation inputs.
- `nrftw_media`: item-media index for immutable item artwork.
- `nrftw_world`: armor sets, boons, loot sources, reward tables, regions,
  activities, events, town projects, vendors, and interactive objects.
- `nrftw_entity_media`: boss-map and genuine entity-portrait assignments.
- `nrftw_world_media`: source icon assignments for world records.
- `ms2_reference`: Mortal Shell II's active retail-build weapons, Shells,
  Tarstones, safely joined boss/miniboss combat profiles, and any item rows
  whose localization IDs resolve. Unresolved item names remain withheld.

Remnant 2 is intentionally absent until its refreshed authoritative scan is
imported and validated. The manifest never advertises the legacy database as a
new source-backed catalog.

## ERR boss-region refresh contract

QuestLog is authoritative for boss identity, location, region, and tier. The
desktop app must not maintain a second handwritten ERR region table. The
regulation-backed region correction is published through the existing
`bosses_err` dataset; changing any boss location or region changes that
dataset's SHA-256 revision in the manifest automatically.

Every app startup must:

1. Refresh the manifest through `CatalogStore.refresh()`.
2. If `bosses_err` changed, load the newly verified dataset and rebuild all
   in-memory boss indexes before starting or restoring the listener.
3. Index bosses by `key`. A display name is not an identity because several
   encounters share names such as `Erdtree Avatar`, `Deathbird`, and
   `Night's Cavalry`.
4. Use the downloaded `location`, `region`, and `tier` for display, filtering,
   spoiler grouping, and newly created local run rows.
5. Reconcile cached/local run rows by `boss_key`: update only their descriptive
   `name`, `location`, `region`, and `tier`. Preserve deaths, completion state,
   timestamps, order, and the key itself.
6. Keep the last verified cache when refresh fails. Never replace it with a
   partial download or an empty boss list.

Reference reconciliation:

```python
err_bosses = catalog.load("bosses_err")["bosses"]
bosses_by_key = {boss["key"]: boss for boss in err_bosses}

for run_boss in local_run.bosses:
    canonical = bosses_by_key.get(run_boss.boss_key)
    if canonical is None:
        continue
    run_boss.name = canonical["name"]
    run_boss.location = canonical["location"]
    run_boss.region = canonical["region"]
    run_boss.tier = canonical["tier"]
```

Do not rename or regenerate `boss_key` from the corrected display location.
QuestLog deliberately keeps that stable key so old death events and completed
bosses remain attached to the same encounter.

For a diagnostic/manual refresh, the same current rows are available from:

```http
GET /api/soulslike/bosses/?game=elden_ring&mode=err
```

Production sync should still prefer the manifest dataset because it provides
an immutable URL, exact byte count, SHA-256 verification, ETag behavior, and
offline fallback. Existing server runs already receive their corrected region
from QuestLog; the desktop reconciliation above is only for app-local cached
copies and UI indexes.

The three NRFTW media datasets are JSON indexes. Their advertised records point to
separate immutable, versioned PNG endpoints. Dataset schemas are independent; clients
must honor each manifest entry's `schema_version` instead of assuming the manifest's
top-level schema applies to every payload.

The manifest also advertises existing public database-backed resources under
`live_resources`: Vanilla and ERR classes, weapons, armor, talismans, spells,
Spirit Ashes, and Crystal Tears, plus ERR affinities, fortunes, curios,
runeforging, Ash-of-War skills, and Enkindling. The app should refresh only the
resources it actually presents and no more than once every
`live_resource_poll_seconds` (currently six hours).

Relevant response guarantees:

- `account_required` is `false`.
- Every immutable dataset supplies `revision`, `sha256`, exact `bytes`, and `url`.
- A dataset URL is valid only for that exact SHA-256 revision.
- Manifest responses support `ETag` and `If-None-Match`.
- Dataset responses are `immutable` and also support `ETag`.
- JSON is deterministic UTF-8, so the SHA-256 is reproducible.
- CORS is public for a future Twitch extension or other read-only clients.

Example shape:

```json
{
  "api_version": 1,
  "schema_version": 1,
  "calculation_contract_version": 1,
  "account_required": false,
  "poll_after_seconds": 21600,
  "datasets": {
    "vanilla_calculations": {
      "schema_version": 1,
      "regulation_version": "1.17",
      "regulation_sha256": "fb4afd25e70effc9f9523d3aba89b1fb3e08b0800d8efb9a535cab038c5e8bbd",
      "revision": "<64-character dataset SHA-256>",
      "sha256": "<same dataset SHA-256>",
      "bytes": 123,
      "url": "https://questlog.casual-heroes.com/api/soulslike/data/vanilla_calculations/<SHA-256>/"
    },
    "err_calculations": {
      "schema_version": 1,
      "regulation_version": "2.3.3.2",
      "revision": "<64-character SHA-256>",
      "sha256": "<same SHA-256>",
      "bytes": 123,
      "url": "https://questlog.casual-heroes.com/api/soulslike/data/err_calculations/<SHA-256>/"
    },
    "err_maps": {
      "schema_version": 1,
      "regulation_version": "2.3.2.2",
      "revision": "<64-character SHA-256>",
      "sha256": "<same SHA-256>",
      "bytes": 123,
      "url": "https://questlog.casual-heroes.com/api/soulslike/data/err_maps/<SHA-256>/"
    }
  },
  "live_resource_poll_seconds": 21600,
  "live_resources": {
    "weapons_err": "https://questlog.casual-heroes.com/api/soulslike/weapons/?game=err&limit=1000"
  }
}
```

`err_maps` belongs only to Elden Ring Reforged. It contains the 964 decoded
ERR map files and their verified entity IDs, coordinates, item-lot IDs, and
character parameter IDs. Vanilla maps were not supplied. Pickup, enemy, and
boss names remain intentionally unresolved until ItemLotParam, NpcParam, and
English FMG data can be joined; clients must not infer names or regions from
map stems.

## App files and cache layout

Add the [reference updater](https://questlog.casual-heroes.com/api/soulslike/data/reference-client/)
to the current Windows app as `questlog/catalog_sync.py` (or its equivalent package path).

Use a local application-data directory, not OneDrive and not the source checkout:

```text
%LOCALAPPDATA%/QuestLog/EldenTracker/catalog/
  manifest.json
  state.json
  datasets/
    vanilla_calculations.json
    err_calculations.json
    bosses_err.json
    bosses_vanilla.json
    err_maps.json
    nrftw_items.json
    nrftw_entities.json
    nrftw_modifiers.json
    nrftw_balance.json
    nrftw_calculations.json
    nrftw_media.json
    nrftw_world.json
    nrftw_entity_media.json
    nrftw_world_media.json
  live/
    weapons_err.json
    talismans_err.json
    fortunes_err.json
    ...
```

Package the same layout under a read-only `resources/catalog/` directory in the app.
The first release containing this feature should bundle the current server snapshots.

## Exact startup order

Keep the current Profile API and automatic run restore. Insert catalog synchronization
after logging/overlay initialization and before constructing the boss matcher or build
calculator:

```python
from pathlib import Path
import os
import threading

from questlog.catalog_sync import CatalogStore


cache_root = Path(os.environ["LOCALAPPDATA"]) / "QuestLog" / "EldenTracker" / "catalog"
bundled_root = application_resource_path("resources/catalog")
catalog = CatalogStore(
    base_url="https://questlog.casual-heroes.com",
    cache_dir=cache_root,
    bundled_dir=bundled_root,
    app_version=APP_VERSION,
    logger=log,
)


def refresh_catalog_then_start_tracker():
    result = catalog.refresh()
    live = catalog.refresh_live_resources({
        "weapons_vanilla", "armor_vanilla", "talismans_vanilla",
        "spells_vanilla",
        "weapons_err", "armor_err", "talismans_err", "spells_err",
        "affinities_err", "fortunes_err", "curios_err",
        "runeforging_err", "aow_skills_err", "enkindling_err",
    })
    log.info(
        "Catalog sync  -  updated=%s unchanged=%s offline=%s",
        result.updated + live.updated,
        result.unchanged + live.unchanged,
        result.offline,
    )
    for warning in result.warnings + live.warnings:
        log.warning("Catalog sync  -  %s", warning)
    if result.app_update_required:
        ui.show_nonblocking_update_notice(
            "QuestLog calculation rules have changed. Update EldenTracker before "
            "using newly published calculation data."
        )

    vanilla_catalog = catalog.load("vanilla_calculations")["payload"]
    err_catalog = catalog.load("err_calculations")["payload"]
    err_bosses = catalog.load("bosses_err")["bosses"]
    vanilla_bosses = catalog.load("bosses_vanilla")["bosses"]
    ui_dispatch(
        lambda: tracker.install_catalogs(
            vanilla_catalog, err_catalog, err_bosses, vanilla_bosses
        )
    )


threading.Thread(
    target=refresh_catalog_then_start_tracker,
    name="questlog-catalog-sync",
    daemon=True,
).start()

# This stays independent and may run in parallel:
# Profile API status=200
# Auto-restoring session for 'Ryven'
# Server runs  -  active=2 history=2
```

For ERR Enkindling calculations, use
`err_catalog["enkindling"]["affixes"]` even when the app is offline. The map is
keyed by affix name and cumulative tier number. For example, Smoldering tier 1
is:

```json
{
  "type": "hp_fp_stamina_mult",
  "hp": 1.02,
  "fp": 1.03,
  "stamina": 1.04
}
```

Common applies tier 1, Rare applies tiers 1-2, and Legendary applies tiers
1-3. Apply an identical passive affix tier only once across equipped weapons.
Elemental `damage_mult` effects apply only to the matching damage component of
the weapon carrying that Enkindled Ash of War; do not multiply the weapon's
entire AR. Keep move-specific, enemy-category, timed, and triggered effects
descriptive unless the app has the required combat context.

The `enkindling_err` live resource is still useful for display descriptions and
per-Ash-of-War eligibility. It may refresh online and remain cached offline, but
calculation correctness does not depend on that live resource being present on
a fresh offline install.

ERR talisman rows in `err_catalog["talismans"]` include a `modifiers` object.
Treat the saved base attribute as the rune-level allocation, but display the
attribute after `statFlat` modifiers to match the in-game status screen. For
example, a saved Endurance value of 32 with the base Viridian Amber Medallion
displays 35, uses 35 for stamina/requirements/scaling, and then multiplies the
resulting maximum stamina by `1.01`. Other resource multipliers and Smoldering
compound after the effective attribute lookup. Do not add the displayed bonus
to the saved rune-level allocation.

Always clamp a loaded saved allocation to the selected class's starting value,
but never infer unrecorded allocated points from total rune level. The current
ERR Prisoner starts at Mind `13`; if the character has invested to base Mind
`15`, the app must save `15`. Spellsword `+6` and rare Mundane `+2` then make
the same field display Mind `23`.

Do not block the GUI thread on network I/O. Do not let a failed catalog request stop the
overlay or local tracking. However, construct/reload boss matching and builder lookup
objects only after `catalog.load(...)` has selected cache or bundled fallback.

The app must rebuild derived in-memory indexes when a revision changes; do not keep an
old module-level boss dictionary or weapon dictionary alive after installing new data.

## Synchronization and safety rules

The reference updater implements these rules:

1. Send a five-second-timeout `GET` for the manifest on launch with the cached ETag.
2. A `304` means use the cached manifest and datasets.
3. Reject an unsupported API/schema version.
4. Reject a dataset if its URL is not on the configured QuestLog API origin.
5. Reject downloads larger than 32 MiB.
6. Verify exact byte count and SHA-256 before parsing or installing.
7. Verify the inner `dataset` name and `schema_version`.
8. Write to a temporary file, flush it, and use `os.replace`; a crash cannot leave a
   half-written active catalog.
9. Preserve the last valid cache on HTTP, timeout, JSON, schema, length, or hash failure.
10. Never retry indefinitely during startup.
11. Refresh DB-backed live resources at most once per six hours, canonicalize their JSON,
    compare a local SHA-256, and replace only changed files.
12. If the calculation contract is newer than the app, skip both calculation
    datasets, retain the compatible cached/bundled versions, and prompt for an
    app update.

## ER and ERR starting-class optimizer

The website's **Optimizer** is a starting-class optimizer, not an automatic
equipment or damage-build optimizer. A player enters desired base attributes
and it ranks every class by the lowest rune level required to reach those
attributes. Equipment bonuses, talismans, Crystal Tears, Fortunes, Binding
Runes, Enkindling, two-handing, and conditional effects do not reduce the rune
level returned by this optimizer.

The calculation runs locally. Do not call a server endpoint on every edit.
Classes can be loaded in either of these ways:

1. Preferred for offline use: download `vanilla_calculations` and
   `err_calculations` through the versioned manifest. Read
   `dataset["payload"]["classes"]`.
2. Convenient live resource:

   ```http
   GET /api/soulslike/classes/?game=elden_ring
   GET /api/soulslike/classes/?game=err
   ```

   These public `GET` requests require no account, listener key, or CSRF token.

Live response shape:

```json
{
  "classes": [
    {
      "id": 8,
      "name": "Wretch",
      "level": 1,
      "vigor": 10,
      "mind": 10,
      "endurance": 10,
      "strength": 10,
      "dexterity": 10,
      "intelligence": 10,
      "faith": 10,
      "arcane": 10
    }
  ],
  "regulation_sha256": "<vanilla regulation hash>"
}
```

ERR has the same class shape. Vanilla returns both `regulation_version` and
`regulation_sha256`; ERR returns `regulation_version`. The current live data
has 12 Vanilla classes and 14 ERR classes. Vanilla 1.17 adds Idus Knight and
Heavy Knight. ERR includes Gladiator, Scout, Perfumer, and Guide and currently
pins to regulation `2.3.3.2`.

The 2.3.2.2 handoff did not include the English FMG/message bundles. QuestLog
therefore updates every already-named row by its stable regulation ID but does
not invent names for new unnamed rows. The import report lists those IDs. Add
the English item, armor, accessory, magic, and class-name FMG exports before a
client exposes those newly added records.

The corrected vanilla and ERR handoffs include `AttackElementCorrectParam`,
`CalcCorrectGraph`, and `SwordArtsParam`. QuestLog rebuilds those tables from
the active regulation exports instead of retaining values from an older
release. Carian Sorcery Sword is included in the verified 1.17 calculator with
its new AEC row `20010800`, physical base attack `38`, and magic base attack
`69`. The live vanilla bundle contains 480 named weapons and 3,216 variants.

The immutable calculation bundles use `regulation_id` instead of the live
database `id`. `regulation_id` is calculation metadata. Never send it as
`class_id` when saving a QuestLog build. For cloud build saves, match the
selected class name case-insensitively to the live Classes API and send that
row's `id`.

Exact reference implementation:

```python
STAT_KEYS = (
    "vigor", "mind", "endurance", "strength",
    "dexterity", "intelligence", "faith", "arcane",
)


def optimize_starting_classes(classes, raw_targets, game):
    """Return classes ranked by the minimum level needed for base targets.

    A target of 0 means "do not care". Values 1 through 99 are valid targets.
    A target below a class's base stat costs no levels and never refunds levels.
    """
    cap = 200 if game == "err" else 713
    targets = {}
    for stat in STAT_KEYS:
        try:
            value = int(raw_targets.get(stat, 0) or 0)
        except (TypeError, ValueError):
            value = 0
        targets[stat] = max(0, min(99, value))

    ranked = []
    for source_order, character_class in enumerate(classes):
        points_needed = sum(
            max(0, targets[stat] - int(character_class[stat]))
            for stat in STAT_KEYS
            if targets[stat] > 0
        )
        required_level = int(character_class["level"]) + points_needed
        ranked.append({
            "class": character_class,
            "required_level": required_level,
            # Do not clamp an impossible result to the cap; that would make an
            # unattainable target look valid.
            "over_cap": required_level > cap,
            "source_order": source_order,
        })

    ranked.sort(key=lambda row: (row["required_level"], row["source_order"]))
    best_level = ranked[0]["required_level"] if ranked else None
    for row in ranked:
        row["is_optimal"] = row["required_level"] == best_level
        row["levels_vs_best"] = row["required_level"] - best_level
    return ranked
```

The site's spreadsheet form is equivalent:

```text
required level = SUM(MAX(class base stat, target stat)) - 79
```

Using `class.level + points_needed` is preferred because it explains the rule,
does not depend on the `79` invariant, and works directly with both class
catalogs. Preserve every tie as optimal. Use the source/API order as the final
stable tie breaker.

UI behavior matching the website:

- Eight numeric inputs: Vigor, Mind, Endurance, Strength, Dexterity,
  Intelligence, Faith, Arcane.
- `0` means the stat is ignored.
- Show required level for every class, mark all lowest-level ties as
  **Optimal**, and show `+N vs best` for the others.
- Mark a result above level 200 in ERR as unattainable. Do not silently display
  it as level 200.
- Selecting a result chooses that starting class. The target fields are search
  criteria; they are not permanent equipment bonuses.
- Base allocated attributes determine rune level. Apply equipment and other
  permanent bonuses only later when calculating effective stats.

Regression fixture:

```json
{
  "targets": {
    "vigor": 40,
    "mind": 0,
    "endurance": 25,
    "strength": 40,
    "dexterity": 20,
    "intelligence": 0,
    "faith": 0,
    "arcane": 0
  },
  "vanilla_best": {"required_level": 81, "classes": ["Vagabond", "Hero"]},
  "err_best": {"required_level": 81, "classes": ["Hero"]}
}
```

### Calculator API quick reference

The optimizer above needs only class data. Full site calculator parity also
requires the following public, read-only resources:

| Purpose | Endpoint or immutable payload |
| --- | --- |
| Version and cache bootstrap | `GET /api/soulslike/data/manifest/` |
| Offline Vanilla calculation source | Manifest dataset `vanilla_calculations` |
| Offline ERR calculation source | Manifest dataset `err_calculations` |
| Classes and QuestLog `class_id` | `GET /api/soulslike/classes/?game=<elden_ring-or-err>` |
| Soft/hard-cap display | `GET /api/soulslike/stat-caps/?game=<elden_ring-or-err>` |
| HP, FP, Stamina, equip-load curves | `GET /api/soulslike/derived-curves/?game=<elden_ring-or-err>` |
| AR curves, AEC, reinforcement levels | `GET /api/soulslike/ar-data/?game=<elden_ring-or-err>` |
| Weapon catalog | `GET /api/soulslike/weapons/?game=<elden_ring-or-err>&limit=1000` |
| Per-weapon affinity variants | `GET /api/soulslike/weapons/<URL-encoded-name>/ar-variants/?game=<elden_ring-or-err>` |
| Armor | `GET /api/soulslike/armor/?game=<elden_ring-or-err>&limit=1000` |
| Talismans | `GET /api/soulslike/talismans/?game=<elden_ring-or-err>&limit=1000` |
| Spells | `GET /api/soulslike/spells/?game=<elden_ring-or-err>&limit=1000` |
| Vanilla Ashes of War | `GET /api/soulslike/aow/?game=elden_ring&limit=1000` |
| ERR Ashes of War | `GET /api/soulslike/err/aow-skills/?limit=1000` |
| ERR affinities and passive descriptions | Manifest `live_resources.affinities_err` |
| ERR Fortunes, Binding Runes, Enkindling | Immutable `err_calculations` contract plus the corresponding manifest live resources for descriptions/eligibility |

The immutable calculation datasets are authoritative for math and offline use.
The live resources provide QuestLog database IDs, presentation catalogs, and
descriptive data. Cache/pin the regulation identifier shown in API responses so
the app can show which Vanilla regulation hash or ERR version produced a result.

### Ash of War compatibility and cost contract

Both Ash-of-War endpoints return the same regulation-verified fields. Clients
must use `compatible_weapon_types` for exact matching; do not interpret broad
editorial phrases such as `all melee` or use substring matching. This matters
for exclusions such as Cragblade, which is available on the listed melee
categories but not Whips in either game.

```json
{
  "name": "Cragblade",
  "affinity": "Heavy",
  "allowed_affinities": ["Standard", "Heavy", "Keen", "Quality"],
  "compatible_weapon_types": ["Dagger", "Straight Sword", "Greatsword"],
  "compatibility_label": "Dagger, Straight Sword, Greatsword",
  "fp_cost": 16,
  "fp_costs": [{"input": "L2", "cost": 16}],
  "stamina_cost": null,
  "stamina_costs": [],
  "stamina_cost_note": "Action-dependent; the regulation does not store one Ash of War stamina cost.",
  "enkindling_variants": [
    {
      "regulation_id": 123456,
      "affix": "Mundane",
      "rarity": "legendary",
      "rarity_star": 3,
      "affinity": "Standard",
      "sp_effect_ids": [2001310],
      "compatible_weapon_types": ["Katana"]
    }
  ],
  "description": "Player-facing description text",
  "regulation_verified": true
}
```

`EquipParamGem` is authoritative for the exact weapon-category allow-list and
affinity. `SwordArtsParam` is authoritative for FP spent by L2 and follow-up
inputs. A single verified stamina value is not present in those params; it
depends on attack/animation behavior, so clients must show it as
action-dependent until that separate behavior dataset is published. ERR uses
the same response shape but may return its own affinities and balance values.

The weapon catalog also returns the regulation-derived mounting side of the
contract:

```json
{
  "name": "Meteoric Ore Blade",
  "available_affinities": ["Standard"],
  "disable_gem_attr": true,
  "gem_mount_type": 2,
  "can_equip_standard_aow": false,
  "can_equip_legendary_enkindled_aow": true,
  "aow_rules_verified": true
}
```

ERR's `enkindling_variants` are extracted from the unnamed inventory-variant
rows in `EquipParamGem`. Each entry is one real regulation row: the affix,
rarity, affinity, SpEffect IDs, and compatible weapon categories must be used
together. Do not combine an affix from one row, a rarity from another, or the
broader compatibility of the named base Ash.

Validate an equipped Ash in this order:

1. For an ordinary Ash swap, its `compatible_weapon_types` must contain the
   weapon's exact `type`.
2. An ordinary swap requires `can_equip_standard_aow`.
3. In ERR only, a weapon with `can_equip_legendary_enkindled_aow` may replace
   its fixed skill only when one exact `enkindling_variants` entry has rarity
   `legendary` and contains the weapon's exact `type`. Vanilla ER never
   receives this override. `No Skill` is the intentional non-Enkindled
   exception when its named base Ash supports the weapon category.
4. A chosen infusion must exist in both `weapon.available_affinities` and
   `aow.allowed_affinities`. A one-variant unique weapon has a fixed effect,
   not a player-selectable infusion.

The current checked-in ERR contract contains 1,710 exact variant rows: 570 at
each rarity across 39 affixes and 111 inventory Ashes. The generator treats
those counts as a build-time audit and fails closed if a future extraction is
partial. QuestLog validates the same rules again when a build is saved, so clients
should use these fields to prevent an invalid selection before submitting it.

## Saved level rules

`level` stored in the build is authoritative. It represents the player's current rune
level and may be greater than the minimum implied by allocated base stats because the
player can have unallocated levels.

```python
STAT_KEYS = (
    "vigor", "mind", "endurance", "strength",
    "dexterity", "intelligence", "faith", "arcane",
)


def displayed_level(character_class, base_stats, stored_level, game="err"):
    cap = 200 if game == "err" else 713
    minimum = character_class["level"] + sum(
        max(0, int(base_stats[key]) - int(character_class[key]))
        for key in STAT_KEYS
    )
    minimum = min(cap, minimum)
    if stored_level is None:
        return minimum, minimum
    return min(cap, max(minimum, int(stored_level))), minimum
```

Load and display the saved `level`/`level_override` on every build load. Keep it locked by
default. Raise it automatically only if edited base stats require a higher minimum. Do not
replace a valid level such as 105 with the calculated minimum such as 97.

## ERR level-up cost

ERR and vanilla use different progression. For ERR v2.3.3.2 (the
player-common level formula is unchanged):

```python
import math


def err_runes_to_next_level(current_level: int) -> int:
    if current_level >= 200:
        return 0
    adjusted = current_level + 81
    growth = max(0.0, (adjusted - 91) * 0.015)
    return max(0, math.floor((growth + 0.34) * adjusted * adjusted - 1886))
```

The contract intentionally returns **59,175 at current level 105**, matching the ERR
regulation. Do not use the vanilla formula or the spreadsheet's transposed 59,715 entry.

## Effective stats and derived HP/FP/Stamina

Base build stats determine rune level. Permanent bonuses do not count as spent levels.
For ERR, calculate effective stats independently and cap each at 99:

```text
effective stat = min(99,
  saved base stat
  + Binding Rune flat bonus
  + Fortune flat bonus
  + Enkindling flat bonus
  + talisman flat bonus)
```

Read exact base derived values from the downloaded regulation payload:

```python
def curve_value(err_data, curve_name, stat):
    index = max(0, min(149, int(stat)))
    return err_data["derived_curves"][curve_name][index]

base_hp = curve_value(err_data, "vigor_hp", effective_vigor)
base_fp = curve_value(err_data, "mind_fp", effective_mind)
base_stamina = curve_value(err_data, "endurance_stamina", effective_endurance)
```

Apply permanent multiplicative effects in this order and floor the final value:

```text
HP      = floor(base HP      × Fortune × Minor Fortune × Binding Runes × talismans × Enkindling)
FP      = floor(base FP      × Fortune × Binding Runes × talismans × Enkindling)
Stamina = floor(base Stamina × Fortune × Minor Fortune × Binding Runes × talismans × Enkindling)
```

Read main and Minor Fortune values from
`err_data["fortune_calculation_contract"]`. A selected Minor Fortune applies
the current deterministic `×1.01` HP and Stamina effect; it does not multiply
FP.

Binding Rune resource effects do not exponentiate the first-copy value. Read
the exact total-copy tier from
`err_data["binding_rune_calculation_contract"]["runes"][name]["multipliers_by_copies"]`.
For example, two Leonine Stamina copies select `1.0160000324249268`.

The app must read permanent talisman modifiers from
`err_data["talismans"][name]["modifiers"]`; do not maintain a second hardcoded
copy. Conditional effects such as "after a critical hit" or "at full HP" are
not permanent character-sheet stats.

The Viridian Amber ranks are a regression test:

- base: `+3 Endurance`, `×1.01 Max Stamina`
- +1: `+2 Endurance`, `×1.06 Max Stamina`
- +2: no flat Endurance, `×1.12 Max Stamina`
- +3: no flat Endurance, `×1.13 Max Stamina`

## ERR attack rating

Use the downloaded `weapons`, `aec`, `curves`, and `reinforce` maps. Never substitute an
Excel optimizer formula for regulation AR.

1. Select `weapons[weapon_name][equipped_affinity]`; fall back to `Standard`, then the
   first available variant.
2. Clamp the selected upgrade to the variant's `max_upgrade`.
3. Read the exact reinforcement level from
   `reinforce[str(reinforce_type_id)]["levels"][upgrade]`.
4. Determine unmet STR/DEX/INT/FAI/ARC requirements.
5. For each damage type `0..4` (physical, magic, fire, lightning, holy):
   - `max_base = raw_base × reinforcement_attack_multiplier`
   - read applicable attributes from `aec[str(aec_id)][str(damage_type)]`
   - if any applicable requirement is unmet, `total_scaling = 0.5` for ERR
   - otherwise, for each applicable stat:
     - `upgraded_scaling = base_scaling × reinforcement_scaling_multiplier`
     - boolean AEC uses `upgraded_scaling`
     - numeric AEC uses `AEC × upgraded_scaling / base_scaling`
     - multiply by the correction value at the player's stat from the variant's
       `calc_correct_graph_ids` curve
   - `damage_total = max_base × (1 + summed_scaling_bonus)`
   - display base, scaling, and total using `floor(value + 1e-9)`
6. Sum raw damage totals and truncate once for total AR.
7. Apply permanent per-damage talisman multipliers, Scadutree multiplier, and this weapon
   slot's Enkindling damage multiplier last, then floor.
8. For casting tools, spell scaling for a relevant damage channel is
   `floor(100 × total_scaling + 1e-9)`.

Do not permanently apply conditional affinity text to AR unless it has a deterministic,
always-active structured effect in the contract.

### Weapon scaling letters

Never read `str_scaling`, `dex_scaling`, `int_scaling`, `fai_scaling`, or
`arc_scaling` from the legacy live catalog as authoritative letters. Read the
variant's exact numeric `scaling`, multiply it by the selected reinforcement
level's stat-specific scaling multiplier, and map the result through the
downloaded calculation bundle's `scaling_tiers` in descending `minimum` order.
Use `-` when no threshold matches.

Reforged and vanilla do not share a grade ladder. Reforged includes `S+`, plus
and minus grades, and `F`. For example, Meteoric Ore Blade's Reforged values
`1.35 STR / 0.22 DEX / 1.08 INT` display as `B- / E / C`. The weapon-variant
API also returns `scaling_values`, `scaling_grades`, and
`scaling_by_upgrade` for clients that do not calculate these locally.

## ERR weapon, armor, and equip weight

- Weapon variant weight comes from the selected downloaded affinity variant.
- A fixed-affinity unique weapon with no separate variant row and Gravitational affinity
  uses `floor(base_weight × 0.5 × 10) / 10`.
- Armor weight comes from the regulation `armor` map.
- ERR talisman weight is zero.
- Equipped weapon weight is the heaviest right-hand slot plus the heaviest left-hand slot,
  not the sum of all six weapon slots.

```text
equipped weight = armor total + max(RH1,RH2,RH3) + max(LH1,LH2,LH3)
```

ERR base equip load is 100 and Endurance does not change it:

```text
max equip load = round-to-1-decimal(
  100
  × Fortune equip-load multiplier
  × Binding Rune equip-load multiplier
  × talisman equip-load multipliers
  × Enkindling equip-load multiplier
  × selected Physick multiplier)
```

Fortune and Physick weight values come from `err_data["weight_sources"]`; current Winged
Crystal Tear is `1.10`. Frame thresholds use the unrounded ratio:

- `< 0.333`: Nimble Frame
- `< 0.666`: Balanced Frame
- `< 1.0`: Heavy Frame
- otherwise: Massive Frame
- Bulwark always displays Massive Frame.

## Enkindling, talismans, affinities, and collection items

Use the manifest's live resources for the descriptive/structured database records. The
app should not keep a second hand-maintained copy of these catalogs. Enkindling applies
only tiers up to the selection rarity (`common=1`, `rare=2`, `legendary=3`) and only
structured `static_effect` fields. Keep conditional prose informational.

Affinities must remain per weapon. Do not infer Gravitational for every weapon from another
equipped slot. Meteorite Staff shows Gravitational only when its own ERR record assigns it.

When creating a run from a linked build, include both main and minor Fortune selections in
the run's collectible items. The server now also merges both selections from the linked
build for browser and desktop run creation, but the app should send the complete build
payload so its local state stays 1:1.

## What still requires an app release

JSON content changes do not require an app release. The following do:

- a new schema version;
- a calculation formula/order change;
- a new UI behavior;
- a new API authentication or write contract;
- executable tracker/overlay changes.

For any incompatible calculation change, increment
`CALCULATION_CONTRACT_VERSION` on the server and ship app support before allowing the new
calculation dataset to replace the app's verified cache.

## Acceptance checks for the app

1. Start online with no listener key: public catalogs update and local tracking opens.
2. Start offline with a cache: the app opens and logs that cached data is in use.
3. Start offline on a clean install: the bundled snapshot is used.
4. Tamper with a downloaded byte: SHA-256 validation fails and the prior cache remains.
5. Return a higher schema/calculation contract: the app warns and retains compatible data.
6. Add a server boss, refresh, and verify the app recognizes it without a release.
7. Load saved ERR level 105 whose allocated minimum is 97: both app and site display 105.
8. Verify level 105 costs 59,175 runes.
9. Verify Ruins Greatsword uses its own Gravitational assignment and regulation weight.
10. Verify Viridian Amber Medallion affects Endurance and Max Stamina at each rank.
11. Select a minor Fortune, start a run, and verify it appears as collectible on app/site.
