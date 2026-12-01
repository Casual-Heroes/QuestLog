# Integrated FFXIV Journey workspace

Date: 2026-11-13. Recipients: Server A/operator, Desktop, Core, FFXIV add-on.

## Product delivered

This is the actual QuestLog website, not an isolated preview or mock screen.
Open **FFXIV → Tools → Journeys**, `/ffxiv/tools/journeys/`.
The shared Journey selector also includes Final Fantasy XIV for permitted users.
Every record is a canonical `sl_collection_sessions` Journey with game `ffxiv`,
mode `online`; objectives, queue and private notes use the existing
`web_journey_states` foundation. ER/ERR builds, bosses and competition systems
are not copied into FFXIV. No name-based joining or replacement Journey store.

The FFXIV-specific workspace includes current session, personal deaths,
character/job/level/area, duty time/deaths/wipes, saved objectives and notes,
queued objectives, recent gameplay moments, full imported achievement picker,
0–3 selected achievement cards, unlink, and End/Reopen. Manual session timing
works without Desktop or AI. Observed facts only appear from the separate
authorized observation source; unavailable facts are not fabricated.

## Development access

Update 2026-11-14: when the Journey tool is Public, anonymous visitors use the
existing device-local Journey planner and shared `questlog.device-journey-vault.v1`
store, including FFXIV create/edit/pause, reload persistence and backup/restore.
There is no separate FFXIV storage format or automatic account upload. Account
records, snapshots and Tracker actions still require authentication. The explicit
development restriction below still applies independently; it was not changed
by enabling guest planning.

Admin → Game Hub Access → **FFXIV → Journeys** now controls the workspace.
Its new default is **Restricted (VIP/staff)**, matching the site's existing access
model, not public. Tools home and unrelated FFXIV tools retain their policies.
Each Journey is still owner-private: being VIP/mod/admin does not confer access
to someone else's Journey through this workspace.

The gate covers browser pages, their private snapshot endpoint, game-selected
shared creation, and stored-game classification on shared token URLs. Hiding a
card is not the authorization boundary. No policy/grant is silently elevated.

## Installation: operator on Server A

Canonical Journey and planning tables were confirmed present. No production
FFXIV observation-extension tables were installed. The website deliberately
works without them; no fake game data is inserted to populate the UI.

The two versioned CSS/JS assets have already been collected and byte-verified
through Django's collection command, without publishing other pending assets.
Reproduce only if needed:

```bash
cd /srv/ch-webserver
chwebsiteprj/bin/python -B scripts/collect_ffxiv_journey_assets.py
```

Before reloading website code, preserve ER/ERR research's app-wide source pins.
The following reviewed command backs up the previous registry documents and
refreshes only the exact approved website hashes. It rejects any unrelated
dependency drift, retains game-data bytes/version, and changes no permissions.
The dormant FFXIV inventory also receives the earlier exact Tracker pin repair.

```bash
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/prepare_ffxiv_journey_workspace.py --apply
sudo systemctl restart casualheroes
```

Run the restart only after the first command succeeds. The agent has not run
either production command. There is no nginx/systemd configuration change.
Old research sessions must obtain fresh release context after this source-pin
change; no new consent or scope is required by this website work.

Then sign in as an allowed owner, open FFXIV Tools → Journeys, create one,
save objectives/notes, start/pause its manual session, and End/Reopen it.
Confirm the same record appears under All Journeys and returns to this workspace.
Check the admin restriction with a regular test account and a direct URL.

## Desktop / add-on / Core: exact remaining work

Desktop/add-on ingestion is still a separate candidate; the native
`questlog_ffxiv_journeys.urls` URLconf is **not mounted or activated** by this
website change. The eight additive source tables remain an explicit installer
step, not a view-time migration. Do not send credentials to unadvertised routes.

The optional `web_ffxiv_journeys.source_id` now refers to the canonical Journey's
numeric ID, uniquely. Native browser approval creates that canonical record or
links an exact existing source; it never finds one by character/Journey name.
Canonical totals/timing are updated atomically with accepted native observations.
Existing totals are retained as a baseline. Website End disarms the generation;
the old source cannot resume a completed Journey. Unlink works when ingestion
is disabled and retains history. Lock order is canonical record, then source.

Before native activation, Desktop must consume the matching candidate source
and publish a compatibility receipt for the canonical mapping. Register scopes
only through the reviewed independent Tracker workflow. Add-on watchlist
progress must use its agreed versioned producer contract; do not expand the old
local-observation envelope by guessing fields. No AI credential fallback.

Verified public labels are copied unchanged from Core's pinned English catalog
(SHA-256 `a3e1b366f6af40472973c60eae13d1bdaae148abde3515d2560c959408ba8cd8`).
Missing names stay unknown. Quest journal/NPC feeds and achievement reward/target
metadata not supplied by the matched producer remain unavailable. No complete
addon → Desktop → live owner Journey acceptance is claimed by UI fixture tests.
FFXIV AI research registration is not changed.

## Evidence and repeatable checks

- 187 focused FFXIV, access, canonical planning and existing Journey tests passed.
- Eight existing ER/ERR builder/Journey-start regressions passed.
- Four deployment pin-refresh tests passed (exact hash, unrelated drift, race).
- Chromium: real application views/templates, disposable database only. Save,
  timer start/pause, external death and goal updates without navigation/reload,
  draft preservation, three cards/fourth blocked, private responses, desktop
  and 390px mobile layout passed; zero browser exceptions.
- Real InnoDB: canonical lock/projection, simultaneous revision winner/conflict,
  replay, unlink and revoked authority passed. All disposable tables removed;
  no player records changed.

Browser regression (use an existing reviewed Playwright installation):

```bash
PLAYWRIGHT_MODULE=/tmp/highlight-hunter-browser/node_modules/playwright \
LD_LIBRARY_PATH=/tmp/highlight-hunter-browser/libs/extracted/usr/lib/x86_64-linux-gnu \
chwebsiteprj/bin/python -B scripts/test_ffxiv_journey_browser.py
```

These paths identify the local test dependencies, not application runtime
requirements. Do not install Windows software or run the fixture as production.

## Rollback and exact state

Keep the admin Journeys restriction in place. To back out source, restore the
exact previous deployment snapshot for the changed website files, not a blanket
Git reset; preserve concurrent work. Restore the matching backed-up source-pin
registry documents in one operator-reviewed transaction only after verifying
their old source hashes again. Do not delete Journey rows or drop canonical
tables. Immutable added assets can remain unused. Restart is owner-operated.

Source-tested and assets-collected, **not production-reloaded/live-verified**.
No commit/push, player record mutation, scope registration or grant elevation.
No new producer or Core install is necessary to test the website manually.
