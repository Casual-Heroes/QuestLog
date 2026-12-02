# EldenTracker death, timer, and Fury integration handoff

This document describes the current QuestLog server contract and the client changes required
after the EldenTracker 1.0.2c repeated-hotkey issue. It preserves the existing boss-focus,
death-attribution, timer, session, and Tarnished Fury behavior.

## Mandatory desktop login security contract

The website now rejects desktop login requests that do not include a valid
high-entropy `state` value. Desktop releases must implement the complete flow
below before this server change is deployed.

1. Generate a new value for every login attempt with `secrets.token_urlsafe(32)`.
2. Bind the callback server only to `127.0.0.1:9457`.
3. Open `/listener/auth/?state=<url-encoded-state>` in the browser.
4. Accept only `GET /callback` on the local callback server.
5. Require both `code` and `state` in the callback.
6. Compare the returned state to the generated state with
   `secrets.compare_digest()` before exchanging the code.
7. Reject missing or mismatched state, stop the callback server, and show a
   fresh-login message. Never exchange a code from a rejected callback.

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

# Exchange code only after every check succeeds.
```

Do not reuse a state value between attempts. Do not log the state, one-time
code, or API key.

### Windows credential storage

The listener API key is a secret. Store it in Windows Credential Manager with
the `keyring` package. `settings.json` may retain the username and non-secret
preferences, but it must never contain `api_key`, `listener_api_key`, tokens,
or authorization headers.

Use a stable service and account name:

```python
KEYRING_SERVICE = "QuestLog.EldenTracker"
KEYRING_ACCOUNT = "listener_api_key"
```

After a successful code exchange:

1. Call `keyring.set_password(KEYRING_SERVICE, KEYRING_ACCOUNT, api_key)`.
2. Read it back with `keyring.get_password()` and verify the exact value using
   `secrets.compare_digest()`.
3. Remove any legacy secret fields from the in-memory settings object and save
   the sanitized settings atomically.
4. If Credential Manager fails, keep the key in memory for the current process
   only. Do not write a plaintext fallback. Tell the user that the login will
   not persist until Windows Credential Manager is available.

On startup, migrate an older plaintext key once. Write and verify the key in
Credential Manager first, then remove every secret field from `settings.json`
and atomically replace the file. If the secure write fails, leave the existing
file untouched, do not load the plaintext key into a normal signed-in session,
and show a migration error. This prevents a failed migration from destroying
the user's only credential while also preventing continued silent plaintext
use.

On logout, call `keyring.delete_password()` and sanitize legacy secret fields
from settings. Never include key values in logs or error messages.

## Desktop build API

Every desktop build request uses the API-key endpoint and headers:

```http
X-Listener-Key: ql_...
X-App-Version: 1.0.2c
Content-Type: application/json
```

List builds or save/update a build:

```http
GET  /api/soulslike/desktop/builds/?game=err
POST /api/soulslike/desktop/builds/?game=err
```

The collection `POST` handles both create and update; it upserts an owned build by
name. `save_build()` must not post to `/api/soulslike/builds/`, which is the browser
session endpoint and correctly requires a CSRF token. Do not use item `PATCH` for an
update because that method is not part of the desktop contract.

```python
response = requests.post(
    f"{base_url}/api/soulslike/desktop/builds/",
    params={"game": game},
    headers={
        "X-Listener-Key": api_key,
        "X-App-Version": app_version,
        "User-Agent": f"QuestLog-EldenTracker/{app_version}",
    },
    json=build_payload,
    timeout=30,
)
```

Fetch one owned build using either identifier returned by the list endpoint:

```http
GET /api/soulslike/desktop/builds/<numeric-id>/?game=err
GET /api/soulslike/desktop/builds/<share-token>/?game=err
```

Delete an owned build:

```http
POST /api/soulslike/desktop/builds/<numeric-id>/delete/?game=err
```

### Build history, comparison, and restore

List the signed-in owner's immutable revisions using either identifier returned by the
desktop build list:

```http
GET /api/soulslike/desktop/builds/<id-or-share-token>/history/?game=err
X-Listener-Key: ql_...
X-App-Version: <installed app version>
```

`versions` is newest first. Render the server-provided `status_label`; the corresponding
machine values are `current`, `old`, and `archived`. A version's `changes` array compares
that version with the immediately preceding revision and contains `category`, `label`,
`before`, and `after`. The `summary` object contains `name`, `description`, `level`,
`class_name`, `rh1_name`, and `lh1_name` for a compact history card.

Request one complete saved payload when the user opens or restores a revision:

```http
GET /api/soulslike/desktop/builds/42/history/?game=err&version=3
```

The response adds `selected_version` and `snapshot`. Restoration uses the normal desktop
save endpoint, but must include both identity fields below:

```python
snapshot = dict(history_response["snapshot"])
snapshot["build_id"] = history_response["build_id"]
snapshot["history_restore_version"] = history_response["selected_version"]

requests.post(
    f"{base_url}/api/soulslike/desktop/builds/",
    params={"game": game},
    headers=desktop_headers,
    json=snapshot,
    timeout=30,
)
```

Restoring creates a new Current revision. It does not overwrite or delete the selected
revision or the former Current revision. Always update by `build_id`; the name fallback
exists only for compatibility with older app versions. The server returns `409` if the
historical name now belongs to another build.

## Run deletion and two-way synchronization

Run deletion uses the same owner-only endpoint from the QuestLog website and
the desktop app:

```http
DELETE /api/soulslike/session/<session-token>/delete/
X-Listener-Key: ql_...
Content-Type: application/json
```

```json
{
  "remove_from_leaderboard": true
}
```

Set `remove_from_leaderboard` to `false` only when the user wants the deleted
public run's final values retained as a completed leaderboard record. Private
runs never create community leaderboard records.

The server keeps a deletion tombstone so an older client cannot recreate the
run during a later synchronization. Every startup and periodic run sync must
read both arrays returned by:

```http
GET /api/soulslike/runs/active/
X-Listener-Key: ql_...
```

```json
{
  "runs": [],
  "deleted_runs": [
    {"token": "deleted-session-token", "deleted_at": 1785500000}
  ]
}
```

For every token in `deleted_runs`, remove the matching local run and do not
upload it again. When deletion begins in the desktop app, call the delete
endpoint first and remove the local copy after a successful response. If the
app is offline, queue the delete request and keep the run marked as pending
deletion until the server confirms it. This makes website-to-app and
app-to-website deletion converge without treating absence from `runs` as a
delete signal.

SoulsLike leaderboard pages and APIs require a QuestLog account. Desktop
leaderboard requests authenticate with `X-Listener-Key`; browser requests use
the signed-in QuestLog session.

ERR Enkindling reference data uses:

```http
GET /api/soulslike/err/enkindling/
GET /api/soulslike/err/enkindling/eligible/?aow=<name>
```

The eligible response is regulation-exact. `variants` contains the unnamed
`EquipParamGem` rows for that Ash, and every item includes `affix`, `rarity`,
`regulation_id`, `sp_effect_ids`, `affinity`, and
`compatible_weapon_types`. `affixes[].allowed_rarities` is a grouped display
view of those same rows; it is not permission to mix values across variants.
The old database eligibility seed and its broad Mundane fallback are not used
to authorize a selection.

For every equipped ERR weapon, persist the selected Enkindling in the desktop
build `POST` using the flat slot fields below. Send the weapon's built-in skill
as `*_aow_name` when no replaceable Ash of War is equipped; Enkindling is
validated against that skill.

```json
{
  "rh1_aow_name": "Flame of the Redmanes",
  "rh1_enkindle_affix": "Mundane",
  "rh1_enkindle_rarity": "rare"
}
```

The same pattern applies to `rh2`, `rh3`, `lh1`, `lh2`, and `lh3`. Rarity is
`common`, `rare`, or `legendary`. To clear a slot, explicitly send both
Enkindling fields as `null`. If an older client omits them, the server preserves
the saved values instead of erasing them.

The desktop build-detail and startup profile responses return these fields
inside each build's `weapons` object, for example
`weapons.rh1_enkindle_affix` and `weapons.rh1_enkindle_rarity`. Restore those
values after loading the weapon and Ash of War eligibility list. The server
also accepts the nested app form
`enkindling.rh1 = {"affix":"Mundane","rarity":"rare"}` on save.

ERR weapon records returned by:

```http
GET /api/soulslike/weapons/?game=err&limit=1000
```

include `affinity` and `affinities` for unique/locked weapon affinity effects.
The factual mapping comes from the ERR weapon-change data, with
`sl_err_aow_skills.affinity` used as a fallback. `affinity` is the primary value
for simple clients; `affinities` is the complete list for weapons that have more
than one. An empty list/`null` means no affinity is assigned and must not be
displayed as `Standard`.
This is separate from a saved build slot's selected infusion, which continues
to use `rh1_affinity`, `rh2_affinity`, etc. in the build-detail response.

The same weapon records expose the exact regulation mounting rules:
`available_affinities`, `max_upgrade`, `is_somber`, `disable_gem_attr`, `gem_mount_type`,
`can_equip_standard_aow`, `can_equip_legendary_enkindled_aow`, and
`aow_rules_verified`. They also expose `default_skill`, `native_skill`,
`native_skill_regulation_verified`, and `aow_weapon_types`. `native_skill`
contains the exact `EquipParamWeapon.swordArtsParamId`, linked FP inputs, and
the resolved display name. Prefer it over an older cached or saved default.
`aow_weapon_types` normally contains the displayed weapon type; ERR Dual
Catalysts contain both `Glintstone Staff` and `Sacred Seal` because both exact
regulation categories must be checked. Ash-of-War catalog records expose
`compatible_weapon_types` and `allowed_affinities`.

Do not infer compatibility from a descriptive label or from
`disable_gem_attr`: that flag locks the ordinary skill but does not identify
the reinforcement path. Match the weapon's exact type, intersect the two
affinity lists, and use the mounting booleans. ERR's Legendary exception
requires all four of:

- `is_somber=true` and `max_upgrade=10` on the weapon;
- `can_equip_legendary_enkindled_aow=true` on the weapon;
- a selected exact `enkindling_variants` row with rarity `legendary`; and
- that same variant row's `compatible_weapon_types` intersecting the weapon's
  `aow_weapon_types`.

Only show Ashes that have such an exact Legendary row for a Somber weapon, then
only show the Legendary affixes represented by those matching rows. Do not show
the Common or Rare rarity controls in that flow. `No Skill` is an ordinary Ash
selection in this contract: replacing a fixed Somber skill with it still
requires an exact compatible Legendary Enkindled variant.

Builds are drafts and may be saved incomplete. A missing class, equipment slot,
Ash, affinity, or Enkindling selection must not block a web or desktop save.
Validate exact compatibility when a value is supplied, but do not require the
player to finish the loadout. In particular, a Somber replacement may be saved
without its Legendary affix; if an affix is supplied, it must match an exact
compatible Legendary regulation row.

For example, the ERR regulation permits a Legendary-Enkindled compatible Ash
on Meteoric Ore Blade, while the Vanilla regulation keeps its skill fixed.
Demi-Human Queen's Staff is a locked-skill `+25` weapon, not Somber; its native
`No Skill` remains fixed and the client must not show or require Enkindling.
QuestLog enforces this contract server-side on build saves.

### Additive linked-run collection synchronization

Updating an existing saved build synchronizes all its collectibles into every
active run linked to that build: weapons, Ashes of War, armor, talismans,
spells, Spirit Ashes, Crystal Tears, Fortunes, Curios, and Binding Runes.

The checklist is cumulative journey history. Newly selected items are added
uncollected, existing collection status is preserved, and removing or replacing
an item in the current build never deletes or uncollects its historical run
entry. Selecting the old item again reuses the existing entry rather than
creating a duplicate.

Curios are the stateful exception: sealed/unsealed is build configuration, not
collection ownership. Unsealing a Curio can add it to the run checklist, but
sealing it later never removes or uncollects the Curio. The run continues to
record that it was acquired while the build separately records which Curio is
currently unsealed.

The desktop app may send the current complete list explicitly:

```json
{
  "collection_items": [
    {"item_type":"weapon", "item_id":42, "item_name":"Claymore"},
    {"item_type":"crystal_tear", "item_id":null, "item_name":"Lightning-Shrouding Cracked Tear"},
    {"item_type":"binding_rune", "item_id":null, "item_name":"Grafted Vigor"}
  ]
}
```

If omitted, the server derives the checklist from the normal build fields.

If EldenTracker has authoritative live inventory data, include the optional list:

```json
{
  "talisman_1_id": 1020,
  "talisman_2_id": 1042,
  "talisman_3_id": null,
  "talisman_4_id": null,
  "collected_talisman_ids": [1020]
}
```

When `collected_talisman_ids` is present, IDs in that list are marked collected.
IDs absent from it retain their existing state; collection history is never
reversed by a build save. When it is omitted, existing status is preserved and
new entries default to uncollected. The build-save response includes:

```json
{"item_sync":{"runs":1,"added":3,"removed":0,"updated":2,"preserved":1}}
```

`talisman_sync` remains as a compatibility alias for released clients.

## Required client input behavior

All death inputs (F9, the Log Death button, OCR/template detection) must enter one shared
`request_death()` function. Do not increment a local death counter before the API confirms
the write.

1. Register each global hotkey once. Save every handle returned by `keyboard.on_press_key()`
   and `keyboard.on_release_key()`, and call `keyboard.unhook(handle)` before registering a
   replacement set when switching runs or restarting the listener.
2. Use an F9 key-down/key-up latch. Windows key-repeat produces multiple press events while
   F9 remains down; only the first press may call `request_death()`. Clear the latch on key-up.
3. Use one death-request lock shared by F9, the button, and automatic detection. Ignore input
   while a death POST is in flight.
4. Use an eight-second monotonic cooldown shared by manual and automatic death detection.
   This prevents F9 plus OCR from reporting the same on-screen death twice.
5. On success, replace local counters and Fury state with the values returned by the server.
   Never use `local_deaths += 1` as the authoritative result.
6. On timeout or non-2xx response, do not change local counters. Fetch `status/` and resync.
7. Do not automatically retry a timed-out death POST. Resync first; the original request may
   have committed even if its response was lost.

Suggested state:

```python
self._hotkey_handles = []
self._f9_is_down = False
self._death_request_lock = threading.Lock()
self._last_death_request = 0.0
```

The Log Death button calls `request_death()` directly. The F9 press handler only calls it
after acquiring the key latch; the F9 release handler clears the latch.

## Log death

```http
POST /api/soulslike/session/<session_token>/death/
Content-Type: application/json

{
  "boss": "Margit, the Fell Omen",
  "boss_key": "Margit, the Fell Omen (Stormveil Castle Gate)",
  "source": "listener"
}
```

`boss` and `boss_key` may be empty. With `source: "listener"`, the server falls back to the
run's currently focused boss. When the app knows the focused boss, send both values. Always
use `boss_key` as identity because several encounters share the same display name.

Normal success:

```json
{
  "ok": true,
  "duplicate": false,
  "deaths": 406,
  "total_deaths": 406,
  "session_deaths": 2,
  "boss": "Margit, the Fell Omen",
  "boss_key": "Margit, the Fell Omen (Stormveil Castle Gate)",
  "rage_pct": 50,
  "rage_name": "Frenzied",
  "is_hollow": false,
  "hollow_streak": 0,
  "just_went_hollow": false,
  "life_duration": 45,
  "total_survival": 1234,
  "longest_life": 3300,
  "current_life_sec": 0
}
```

The server has an eight-second same-run/same-boss safety window. A repeat returns HTTP 200
with `ok: true`, `duplicate: true`, and the already-authoritative death, session, and Fury
values. Treat that as a successful synchronization, not as another local increment.
Set the app's local current-streak timer from `current_life_sec` for both normal and
duplicate responses.

If the emergency request ceiling is reached, the server returns HTTP 429 JSON and a
`Retry-After` header. Release F9, wait for that duration, then fetch `status/`. Do not treat a
403/429 or any other non-2xx response as a logged death.

## Undo death

```http
POST /api/soulslike/session/<session_token>/subtract-death/
Content-Type: application/json

{}
```

F10 and the Undo button must share one in-flight lock. The server selects and deletes the
exact latest death event, then returns one authoritative recalculated snapshot:

```json
{
  "ok": true,
  "deaths": 967,
  "total_deaths": 967,
  "session_deaths": 3,
  "undone_event_id": 1787,
  "undone_boss": "Godskin Apostle",
  "undone_boss_key": "Godskin Apostle (Dominula, Windmill Village)",
  "undone_boss_deaths": 3,
  "current_boss": "Godskin Apostle",
  "current_boss_key": "Godskin Apostle (Dominula, Windmill Village)",
  "current_boss_deaths": 3,
  "boss_deaths_total": 460,
  "non_boss_deaths_total": 507,
  "true_death_rate": 20.0,
  "death_rate_ready": true,
  "session_deaths_per_hour": 20.3,
  "run_deaths_per_hour": 9.4,
  "last_death": "Godskin Apostle",
  "rage_pct": 100,
  "rage_name": "HOLLOW",
  "is_hollow": true,
  "hollow_streak": 131
}
```

Replace every matching local value from this response. In particular, set the per-boss
map entry identified by `undone_boss_key` to `undone_boss_deaths`; do not merely subtract
the Total and This Session cards. This keeps Total Deaths, This Session, Current Boss,
Boss Deaths, Everything Else, Deaths/Boss, both Deaths/Hour values, Last Death, and
Fury/Hollow synchronized in one operation. Fetch `status/` after applying the response
as a verification pass, not as the source of a client-side guess.

The Fury recovery consumes one excess Hollow stack first; only after the stack count
reaches zero can it lower the visible Fury bar below 100.

## Authoritative death math and F9 behavior

`boss_deaths_total` and `non_boss_deaths_total` are mutually exclusive, run-wide
buckets. They always reconcile to the run total:

```text
boss_deaths_total + non_boss_deaths_total == total_deaths
```

`session_deaths` is already contained within `total_deaths`. Never add it to
`boss_deaths_total`, `non_boss_deaths_total`, or `total_deaths`. For example, a
snapshot of 1,084 total deaths, 570 boss deaths, 514 non-boss deaths, and 46
session deaths must display 570 + 514 = 1,084, not 616 + 514.

Every successful `death/` response, including an idempotent duplicate response,
now returns:

```json
{
  "deaths": 1084,
  "total_deaths": 1084,
  "session_deaths": 46,
  "boss_deaths_total": 570,
  "non_boss_deaths_total": 514,
  "current_boss_deaths": 146,
  "death_breakdown_total": 1084,
  "death_breakdown_valid": true
}
```

The desktop app must replace its displayed values with these values. It must not
optimistically increment a second local copy when F9 is pressed. F9 and the Log
Death button should share one in-flight lock: send one POST, show a pending state,
then replace the cards from the response. A later `status/` poll is only a
verification snapshot and must also replace values directly rather than apply a
delta. This removes the brief +2 followed by -1 flicker.

## Correct the exact run Total Deaths

This corrects the displayed run total and does not use the normal death
button/F9 cooldown:

```http
POST /api/soulslike/session/<session_token>/set-total-deaths/
X-Listener-Key: ql_...
Content-Type: application/json

{"total_deaths": 901}
```

`total_deaths` is the exact desired run total and may be higher or lower than
the current value. The correction does not create death events, alter boss or
Everything Else attribution, change This Session, or reset Current Streak.
Boss Deaths remains the count of explicitly boss-attributed events. Everything
Else is derived as `max(0, Total Deaths - Boss Deaths)`, so the two breakdown
cards always add up to the authoritative total, including imported history.

Replace the app's total with the response and fetch `status/`. Do not alter
local boss attribution, session deaths, Fury, or Current Streak.

Compatibility note: if `cleaned_adjustments` is greater than zero, the server
removed synthetic rows created by the retired additive editor. In that one-time
repair response, also accept the returned `session_deaths`, `rage_pct`,
`rage_name`, and `hollow_streak`; Current Streak still remains untouched.

## Correct exact This Session deaths

This is deliberately separate from correcting Total Deaths:

```http
POST /api/soulslike/session/<session_token>/set-session-deaths/
X-Listener-Key: ql_...
Content-Type: application/json

{"session_deaths": 2}
```

It changes only This Session and its Deaths/Hour rate. Total Deaths, event/boss
attribution, Fury/Hollow, and Current Streak remain unchanged. This Session may
not exceed Total Deaths; if both need correction, set Total Deaths first. Replace
the app values with `deaths`, `session_deaths`, `session_deaths_per_hour`, and
`run_deaths_per_hour` from the response.

The status response is the shared rendering contract for the site, desktop app,
and every OBS/browser overlay. It is explicitly `no-store`. All death mutation
events (`death`, `undo`, `total_death_adjustment`, and
`session_death_adjustment`) cause the combined overlay to fetch a complete new
status snapshot, so future overlay metrics must also be sourced there rather
than maintained as independent counters.

## Status and Deaths/Hour

```http
GET /api/soulslike/session/<session_token>/status/
```

For a private Journey, Desktop sends its existing `X-Listener-Key` header.
A web owner can use their signed-in QuestLog session. Public viewers can use
the public Journey reference while the owner keeps the Journey public.
Owners can create or replace read-only OBS and Meld links in Streaming
Overlays on the Journey page. The overlay credential has its own lifetime
and revocation control.

Relevant fields:

```json
{
  "deaths": 405,
  "session_deaths": 1,
  "last_attempted_boss": "Margit, the Fell Omen",
  "last_attempted_boss_key": "Margit, the Fell Omen (Stormveil Castle Gate)",
  "listener_session_sec": 14,
  "current_life_sec": 14,
  "lifetime_playtime_sec": 310200,
  "session_deaths_per_hour": 257.1,
  "run_deaths_per_hour": 4.7,
  "rage_pct": 100,
  "rage_name": "HOLLOW",
  "is_hollow": true,
  "hollow_streak": 128
}
```

Display the two returned rate fields; do not divide by wall-clock time in the app.

- Session rate = `session_deaths * 3600 / listener_session_sec`.
- Run rate = `deaths * 3600 / lifetime_playtime_sec`.
- The API returns `null` only when the matching played-time clock is zero.
- A short session can initially show a high rate; it naturally settles as played time grows.

## Heartbeat and timer ownership

Send every five seconds:

```http
POST /api/soulslike/session/<session_token>/heartbeat/
Content-Type: application/json

{
  "game_running": true
}
```

Do not send timer values as authority. Replace the app's local timer display
with `timer_rebase` from every successful response, then advance that display
locally until the next response. The site counts only intervals bracketed by
recent running heartbeats and owns session boundaries, death resets, and
longest-life values.

The heartbeat's run clock is also authoritative and never resets between play
sessions inside one Journey:

```json
{
  "timer_command": "run",
  "session_sec": 94,
  "streak_sec": 94,
  "longest_sec": 94,
  "run_duration_sec": 146,
  "lifetime_playtime_sec": 146,
  "timer_rebase": {
    "session_sec": 94,
    "streak_sec": 94,
    "longest_sec": 94,
    "run_duration_sec": 146,
    "lifetime_playtime_sec": 146
  }
}
```

`run_duration_sec` and `lifetime_playtime_sec` are intentionally identical;
the former is the desktop-facing name and the latter preserves the public
status API name. Prefer `run_duration_sec`, with `lifetime_playtime_sec` as an
additive compatibility fallback. Render it as `HH:MM:SS` so an active clock is
visibly advancing rather than appearing frozen for an entire minute.

## Local encounter overlay theme

EldenTracker owns and renders live telemetry locally. QuestLog supplies only a
versioned visual package for the selected Journey:

```http
GET /api/soulslike/session/<session_token>/overlay-theme/
X-Listener-Key: ql_...
```

The `questlog.encounter-overlay-theme.v1` response contains Journey identity,
display configuration, signed damage semantics, and a `stylesheet` object with
`url`, `sha256`, `bytes`, and `media_type`. Download the stylesheet in the app,
verify both its byte count and lowercase SHA-256 digest, and promote it to the
last-known-good cache only after both checks pass. Serve the cached CSS from the
app's loopback overlay server; never put the listener key in an OBS URL.

Use this minimum DOM contract so the downloaded stylesheet remains independent
from EldenTracker releases:

```html
<main class="ql-encounter-overlay" data-state="active" data-motion="full">
  <section class="ql-stage">
    <header class="ql-header">...</header>
    <section class="ql-player">
      <div class="ql-meter" data-meter="player-hp">
        <div class="ql-meter-fill" style="--ql-value: 100%"></div>
      </div>
    </section>
    <section class="ql-targets">
      <article class="ql-target" data-primary="true" data-type="boss"
               data-layout="expanded">
        <div class="ql-target-heading">...</div>
        <div class="ql-meter" data-meter="hp">...</div>
        <div class="ql-target-body">
          <section class="ql-section">
            <div class="ql-damage-grid">
              <div class="ql-modifier" data-polarity="weakness">...</div>
            </div>
          </section>
          <section class="ql-section">
            <div class="ql-status-grid">
              <div class="ql-status">...</div>
            </div>
          </section>
        </div>
      </article>
    </section>
  </section>
</main>
```

Set meter percentages through `--ql-value`. Set status colors through
`--ql-status-color`. Positive damage-taken values use
`data-polarity="weakness"`; negative values use
`data-polarity="resistance"`. Use `null`, not zero, for unavailable telemetry.
Order the primary target first, cap rendered targets at `maximum_targets`, and
give non-primary targets `data-layout="compact"` unless the local user expands
them. Set `data-state="idle"` or `disconnected` after the configured timeout.
Apply only the allowlisted custom properties returned in
`config.css_variables` to the overlay root; ignore unknown properties instead
of treating the manifest as arbitrary HTML or JavaScript.

The app should revalidate the manifest when a Journey connects and then at its
`cache.revalidate_after_sec` interval. Network, checksum, or parsing failures
must retain the last-known-good package. Bundle this same CSS release as the
first-run fallback.

## Boss focus and attribution

```http
POST /api/soulslike/session/<session_token>/set-focus/
X-Listener-Key: ql_...
Content-Type: application/json

{"boss_name": "Margit, the Fell Omen", "boss_key": "Margit, the Fell Omen (Stormveil Castle Gate)"}
```

Send empty values to clear focus. Preserve the current UX: if a boss is focused, F9 logs
immediately against it; only ask the player to choose a boss when nothing is focused.
The success response returns `focused_boss`, `focused_boss_key`, and `fighting`.
Apply those returned values immediately. Also replace local focus from the same
fields on every heartbeat so a clear made on the website cannot be restored by
stale desktop state.

When the app confirms a registry encounter was defeated, use the same endpoint as
the web tracker:

```http
POST /api/soulslike/session/<session_token>/boss/mark/
X-Listener-Key: ql_...
Content-Type: application/json

{"boss_key":"Margit, the Fell Omen (Stormveil Castle Gate)"}
```

The success response includes `boss_newly_defeated`, `already_defeated`, `tier`,
`recovery_units`, `rage_pct`, `rage_name`, `is_hollow`, and `hollow_streak`.
Replace the app's entire Fury/Hollow state with the four authoritative Fury fields
for every `200` response, including an already-defeated replay, and then allow the
normal status poll to verify it. Do not call the app's local `record_kill()` after
applying this response. A newly defeated boss returns
`boss_newly_defeated=true`; a startup/reconnect replay returns
`already_defeated=true`, `boss_newly_defeated=false`, and `recovery_units=0`.
The `enemy` recovery tier means a
registry encounter categorized as Enemy/field boss; ordinary untracked world mobs
do not have a server event and therefore cannot change the shared site state.

The heartbeat response also includes the same authoritative `rage_pct`,
`rage_name`, `is_hollow`, and `hollow_streak` fields. Apply them on every
successful heartbeat. This repairs the desktop display automatically if a
boss-mark response was interrupted after the server committed the kill.

## Pause and resume contract

QuestLog owns pause state for both the website and desktop app:

```http
POST /api/soulslike/session/<session_token>/pause/
X-Listener-Key: ql_...
```

```http
POST /api/soulslike/session/<session_token>/resume/
X-Listener-Key: ql_...
```

Both endpoints are idempotent. Pause preserves session deaths, current sitting
time, current streak, longest life, run playtime, bosses, items, and the run
itself. It is different from `stop-session`, which ends the current sitting and
resets its sitting-scoped counters.

While paused, continue sending a lightweight heartbeat if the app is open. The
server responds with `session_state="paused"`, `is_paused=true`, and
`timer_command="hold"`; it ignores the heartbeat's game/timer values and does
not increase playtime. Disable death and boss hotkeys while this state is active.

Resume returns a `timer_rebase` object. Replace the desktop app's absolute
`session_sec` and `streak_sec` with those values **before its next heartbeat**.
This prevents paused wall-clock time from appearing as played time:

```json
{
  "session_state": "waiting_for_app",
  "is_paused": false,
  "timer_command": "resume",
  "timer_rebase": {
    "session_sec": 914,
    "streak_sec": 122,
    "run_duration_sec": 310200,
    "lifetime_playtime_sec": 310200
  }
}
```

The active-runs and status endpoints also return `is_paused`, `paused_at`, and
`session_state`, allowing the app to restore the correct controls after restart.
Apply the additive, idempotent schema update before deploying:

```bash
./chwebsiteprj/bin/python manage.py ensure_soulslike_session_pause
```

## Durable play-session history

QuestLog now treats one game sitting as durable Intelligence evidence inside a
longer run. EldenTracker does not need a second timer or a separate comparison
upload. Keep using the existing heartbeat, manual session, pause/resume, and
stop contracts:

- the first running heartbeat opens the play session idempotently;
- heartbeats after a short process interruption remain in the same sitting;
- a stop that exceeds the existing grace period closes the sitting;
- Pause keeps the sitting open and Resume continues it;
- `stop-session` closes the sitting immediately;
- ending the run freezes any open sitting.

### Timer authority

QuestLog is the sole authority for listener session time, current streak,
longest life, survival time, and the five-minute sitting boundary. A heartbeat
reports only whether the game process is running. Legacy `session_sec`,
`streak_sec`, `longest_sec`, and `survival_sec` request fields are ignored.

Every successful heartbeat returns the canonical `session_sec`, `streak_sec`,
`longest_sec`, `survival_sec`, and `run_duration_sec`, plus the timer values in
`timer_rebase`. `lifetime_playtime_sec` is the identical compatibility name for
the run clock.
EldenTracker must replace its displayed/local values with this snapshot after
every heartbeat. It must never send a local timer back as an authoritative
value. When heartbeats stop, QuestLog goes idle. Reconnection within five
minutes resumes the sitting without counting the disconnected interval;
reconnection after more than five minutes starts a new sitting at zero.

Between successful responses, advance session, streak, and run duration from a
monotonic local clock only while `timer_command="run"`. On `hold`, freeze all
three immediately. On a rebase for the same timer epoch, never move the visible
run duration backward; use `max(displayed, authoritative)`. A changed session
or life epoch may reset only its corresponding session/streak clock. Run
duration has no reset epoch and remains cumulative until the Journey ends.

Heartbeat and status snapshots also return `session_timer_epoch` and
`life_timer_epoch`. These are reset identities, not alternate clocks. Render
smoothly from the latest QuestLog anchor. For the same nonzero epoch, do not
step a displayed timer backward merely because a response landed across a
whole-second boundary. A changed session epoch authorizes a session reset; a
changed life epoch authorizes a streak reset. Stop, pause, and idle commands
still apply immediately.

The same heartbeat response returns canonical `focused_boss` and
`focused_boss_key` values. Boss selection is a command, not app-owned state:
POST the exact encounter to `set-focus/`, or send both fields as empty strings
to unfocus it, then replace the app's local focus with the response. Every later
heartbeat must also replace local focus from its canonical response. Never
restore a locally cached boss after QuestLog returns an empty focus.

Successful heartbeat, manual-start, and stop-session responses now include
`play_session_id` when a durable record was opened or closed. The app may retain
this ID for diagnostics but must not invent or rotate it locally. QuestLog is
the authority for the boundary.

Owner-only read contracts are available for a future native comparison screen:

```http
GET /api/v1/intelligence/soulslike/play-sessions/?run=<run_token>
GET /api/v1/intelligence/soulslike/play-sessions/compare/?left=<id>&right=<id>
```

The second response uses `soulslike.play-session-comparison.v1`. Existing app
builds remain compatible because capture is attached server-side to the routes
they already call.

## Tarnished Fury and Hollow rules to preserve

- Treat Fury as debt in 25-point units. Each accepted death adds one unit.
- The first four units display as 0, 25, 50, 75, and then 100 Fury. Additional
  units remain at 100 Fury and add one `hollow_streak` stack each.
- 0 = Maiden's Grace, 25 = Staggered, 50 = Frenzied, 75 = Cursed, 100 = HOLLOW.
- Duplicate death responses do not add Fury.
- Undo removes one unit, consuming an excess Hollow stack before lowering visible Fury.
- Defeats recover server-authoritative units by tier: Enemy 1, Great Enemy 2,
  Legend 4, Demigod 5, and God clears all Fury and Hollow stacks. Recovery
  consumes excess Hollow stacks before lowering the visible Fury bar.
- `hollow_streak` is no longer capped at 127. The web display renders an excess
  value of `127` as `x128` because the first HOLLOW state is included in the label.
- Death, undo, boss-mark, duplicate-death, and status responses all return the
  authoritative `rage_pct`, `rage_name`, `is_hollow`, and `hollow_streak` fields.
  The app must replace all four local values from every successful response and
  must never increment or decrement Hollow independently.

Before deploying the corresponding server code, preserve and widen the existing
counter columns, then rebuild active-run counters from their retained event history:

```bash
./chwebsiteprj/bin/python manage.py upgrade_soulslike_hollow_counters
```

The command is idempotent. It changes `hollow_streak` and `hollow_boss_kills` to
`BIGINT UNSIGNED`, replays existing death/boss events to repair the complete Fury/Hollow
state for active sessions, and does not delete session, death, boss, or collection rows.
