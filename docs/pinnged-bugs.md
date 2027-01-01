# QuestLog pinned bugs and regressions

Keep the observed failure, fix status, exact regression check and release
evidence for every confirmed bug. Open issues stay open until their
owning device and acceptance evidence are verified. Carry these checks
forward on every update under [AGENTS.md](../AGENTS.md).

| Bug or regression | Status and pin |
| --- | --- |
| Creator Studio theme controls could load the cached light-only stylesheet for seven days | The old and new CSS shared one cache key. The Studio link now includes a SHA-256 prefix. Run [the Studio browser regression](../scripts/test_creator_studio_theme.py) and verify the versioned response on origin and public endpoints before acceptance. Live verification pending. |
| Creator Studio blocked saves for existing local avatar and banner paths | Fixed in the UI candidate. Browser URL fields rejected valid /media/ paths before submission. Pin test_studio_accepts_local_creator_media in [Studio tests](../app/communities_social/tests/test_creator_studio.py) and confirm both paths survive a browser save. Server A live verification pending. |
| ERR 2.3.11.3 historical goods remained in current website listings | Corrected in the isolated candidate. Keep [historical routing acceptance](../scripts/check_err_23113_historical_routing.py). All 123 old exact URLs must resolve while current goods listings, wiki search, and research exclude retired IDs. Check that ordinary Elden Ring remains unaffected and unknown detail URLs still return 404. Production cutover and live verification remain pending. |
| Tracker review returns Refresh required repeatedly in Chromium | ER and ERR enrollment and ERR recovery forms preserve the same-origin browser POST. The secure-form regressions in `app.alfador_tracker.test_enrollment` and `app.alfador_tracker.test_recovery` require valid origin and token, explicit approval, and separate Desktop consumption. |
| FFXIV browser snapshots can fail while scanning retained Recent Moments receipts | The indexed candidate retains the latest 30 eligible moments. Run the [MariaDB regression](../deploy/ffxiv-journeys/moments-index/rehearse.sh) with 100,000 routine receipts, all six event kinds, sparse history, order, Journey isolation, new writes, authorized reads before and after the migration, and rollback. Live acceptance is pending. |
| FFXIV QuestLog rejects the next valid context update after an unrelated Journey revision | The staged fix accepts the exact next context from the same active generation. The [Tracker regression](../questlog_ffxiv_journeys/tests.py) covers revision drift, receipt reconciliation, replay, expiry and Pause. Live verification is pending. |
| FFXIV browser waits for a second request despite verified gear in the main snapshot | The staged fix renders verified slots immediately and labels briefly retained gear Last synced. The [browser regression](../questlog_ffxiv_journeys/test_workspace_refresh.cjs) withholds the second response and checks expiry, recovery and access loss. Live verification is pending. |
| FFXIV Journey snapshot outlives its tracking lease during repeated Watchlist history reads | Open for activation and Mythic acceptance. The [multi-goal regression](../questlog_ffxiv_journeys/test_watchlist_retention.py) must resolve all selected counters in one history pass and preserve membership boundaries. Run the [MariaDB rehearsal](../deploy/ffxiv-journeys/watch-commit-index/rehearse.sh) with the Moments index installed. |
| Adding the Watchlist index marker makes the previous Tracker schema validator reject the receipt table | Reproduced before activation. The [schema rehearsal](../deploy/ffxiv-journeys/watch-commit-index/rehearse.py) requires readiness at each forward and reverse step and rejection of an ordinary column or an unexpected expression. Activate compatible workers before adding the marker and remove it before reverting workers. |
| FFXIV Watchlist commit conflict prevents the next eligible capture for five minutes | A context update advanced revision after a chunk. The failed commit left an uncommittable snapshot staging. Pin [the deadline and Pause regressions](../questlog_ffxiv_journeys/tests.py) for unchanged revision fences, fresh overlap denial, expiry at ten seconds, replay, late writes and retained progress. Server A and Mythic live acceptance pending. |
| FFXIV producers compete with discovery and each other | Watchlist and private collection requests could each return 429 after 15 attempts apiece. Separate fixed IP counters are pinned in `questlog_ffxiv_journeys/test_producer_limits.py`. Verify independent limits, rejected-request charges and per-signer limits after deployment. |
| Producer traffic blocks Tracker token renewal | 16 Watchlist, 13 collection and one discovery request could exhaust the shared budget. Pin `TrackerTests.test_ffxiv_producer_pressure_preserves_token_rotation` in `app/alfador_tracker/tests.py`. Require successful renewal and replacement authentication. Live acceptance pending. |
| FFXIV context delivery gaps before renewal | Open on Mythic and Server A. Ten of thirteen gaps started 519–525 seconds after rotation. Verify actual frame readiness, dispatch, admission and refresh scheduling over two token lifetimes. The producer limit repair alone does not prove continuity. |

### FFXIV Journey owner refresh on December 16

The previous browser scheduled its next read at 4680 ms after a 680 ms
response. Watchlist history delayed state reads and the page could show
Updating during continuous tracking. A second equipment request could
also replace verified cards with plain names and lose empty slots.
The candidate separates goal history, schedules from request start and
returns matching gear. Live acceptance remains open on Server A and Mythic.

Run `node questlog_ffxiv_journeys/test_workspace_refresh.cjs` for the
4000 ms deadline, delayed goals, icons, genuine expiry and Retry-After.
Run `questlog_ffxiv_journeys.test_owner_refresh` and
`WorkspaceTests.test_owner_refresh_isolates_history_and_checks_ownership`
with the Journey suite. Verify job swap, zone load, reconnect, renewal,
Pause and a watched counter in QuestLog and Desktop before closure.
Earlier producer gaps remain open.

### December 16 · Journey collection website regressions

The website candidate covers these failures in
`questlog_ffxiv_journeys.test_collection_web.CollectionWebTests`.
Deployment and owner acceptance remain pending.

| Failure | Regression |
| --- | --- |
| Verified rows lacked artwork | Match category, ID and label. Reject unexpected URLs and retain text on failure. |
| Heading and navigation contained question marks | Check the heading, accessible links, escaped names and private rows on both saved pages. |
| The Orchestrion catalog used one URL that redirected to HTML | Require a unique unlock item and a valid asset reference. Check all 886 mappings and decode samples. |
| Catalog entries omitted saved registrations | Label authorized positives only, preserve Lodestone completions and check the roll allowlist. |
| Browsing one list reset the other page and duplicated the visible list | Preserve bounded page numbers and keep the full catalog expandable. |
| The owner Bestiary lacked its catalog and art | Check all 50 entries, reject unknown IDs or mismatched labels and require separate ownership evidence. |

Recheck shared access across all 13 tabs. Field Records remains catalog-only.

### December 16 · Master's Bestiary entries have art but no destination

Open on PR 211. Both Journey lists use verified_tiles. Its Bestiary
branch adds the icon without a URL, so the template emits plain content.
The collection reference view also rejects this category. The installed
read-only check in runtime_data/reviews/20261216-ffxiv-collection-links01/check.py
found 50 missing links. Preserve names and exact IDs, check both lists,
the destination and its category return link, invalid IDs and no private
ownership disclosure. The other 11 public catalogs and the relic item
references resolved in the local catalog audit.

Isolated candidate on December 16. BestiaryTests covers all 50 reference
destinations, local artwork, abilities, location filters, search, navigation
and invalid IDs. CollectionWebTests checks all 50 links on both lists,
exact identity and owner isolation. Tracker continuity passed 281 tests
and the focused suite passed 15. Live owner acceptance remains pending.

### December 19 · Watchlist history timed out despite the commit index

Open in production. Server A reproduced MariaDB error 2013 after 3.011 seconds
with 8,441 committed snapshots and six unresolved rows. An unbounded JSON key
forced a block nested loop in the synthetic replay. The isolated candidate
matches the snapshot key width and binary collation while rejecting oversized
keys. It preserves the single history read, current membership, owner scoping,
ambiguity rejection and the three-second timeout.

Run `bash deploy/bin/questlog-stage -- bash deploy/ffxiv-journeys/watch-commit-index/rehearse.sh`
on the candidate with the QuestLog virtual environment. Require the 10,000
snapshot case, selected goals, membership gap, duplicate revision, malformed
and foreign keys, and schema rollback. Retain test_watchlist_retention.py.
After release, verify fresh owner and Desktop reads of the same progress,
including a newly advanced achievement. The separate context 409s stay open.

### December 20 · Fluxer branding substitutes on QuestLog

The owner reported the wrong-looking icon beside Discord in public profile
Links. Source review also found platform labels using generic symbols or the
Discord glyph in LFG, connected accounts, game links, dashboards and Admin.
Use the existing circular Fluxer artwork and retain accessible names. Pin
[test_public_links_render_the_fluxer_brand_alongside_discord](../app/communities_social/tests/test_profile_mobile_layout.py).
Local correction. Verify the public profile and the collected static image
on Server A after release.

### December 20 · Signup notice provider attribution

The owner reported a staff notice showing Discord SSO for an expected Fluxer
signup. The existing callbacks select distinct registration events, but the
notification renderer accepted a conflicting free-text signup method.
The original notice's actual sign-in provider is unverified. The local fix
derives the SSO label from the callback event for both staff broadcasts and
the Admin bell. Pin
[test_each_account_event_queues_private_notices_with_context](../app/test_signup_security_notifications.py)
with conflicting Fluxer input and separate Discord and restricted Discord
checks. Live signup acceptance remains open.

### December 20 · Community menu omits the public Journeys and Runs directory

The public directory had a working route, but it was absent from the shared
Community navigation. Add Journeys and Runs between Player Hubs and Creators
and keep Community expanded and the link selected on the directory page.
Pin [test_public_journeys_and_runs_are_in_the_community_menu](../app/test_primary_navigation.py)
for guest and signed-in rendering. Local correction; Server A activation pending.

Follow-up. The combined menu entry took players to public play records but
left shared builds without a Community link. Use separate Journeys and Builds
links between Player Hubs and Creators. The same regression now checks both
directories and their selected state for guests and signed-in players.

### December 20 · Public FFXIV Journeys are absent from Community

Community Journeys excluded FFXIV even after owners published their Journeys.
The correction adds a Final Fantasy XIV filter and public Journey cards with
the existing canonical share URL, recorded playtime, and deaths. Private,
invite-only, archived, and disabled or banned owners' Journeys stay out.
Pin [test_community_directory_lists_only_published_ffxiv_journeys](../app/test_ffxiv_community_directory.py)
for guest and signed-in access, the direct link, and removal on unpublishing.
Local correction; live directory acceptance pending.

### December 20 · Dragon's Dogma 2 Builds filter returns Elden Ring builds

The Community Builds page selected Dragon's Dogma 2, but the browse API did
not accept its game key and fell back to All games. The correction lists only
published DD2 builds when selected and includes them in All games. Links
reuse the DD2 builder's existing public share route. Unsupported explicit
filters return an empty list. Pin
[test_dragons_dogma_builds_are_public_game_scoped_and_link_to_the_right_builder](../app/test_soulslike_build_browse_filters.py)
for game isolation, public visibility, journey evidence and the share URL.
Local correction; live acceptance pending.

### December 20 · DD2 Journeys filter shows Elden Ring records

The DD2 filter was visible but lacked a matching game predicate, and DD2
and Crimson Desert cards fell back to an Elden Ring label. The correction
scopes the DD2 directory query and uses the actual game for both card labels.
Pin [test_dd2_and_crimson_desert_public_journeys_use_the_selected_game](../app/test_soulslike_run_sections.py)
for exact game isolation, private-row exclusion, and correct public links.
Local correction; live acceptance pending.

### December 20 · FFXIV gathering zone labels are incomplete

The installed timer displayed numeric placeholders for 200 nodes and wrong
named zones for 12 more. All 219 node IDs were checked against the English
GatheringPointBase to TerritoryType to PlaceName reference from
`ffxiv-world-20261114-reference01`. Only zone labels changed in the catalog.
Pin [GatheringZoneNamesTests](../app/test_ffxiv_gathering_zone_names.py)
for placeholder detection and verified territories. Live acceptance pending.

### FFXIV Ocean Fishing registration choices

Open on Server A. The December 20 review found alternating Indigo and Ruby
options in consecutive registration windows 22712 through 22715. Recheck
both options for eligible players in each window against current game
evidence. Compare the website, public schedule, Discord timer board and
Core responses. Preserve window IDs, group membership and existing RSVPs.
The route proposal remains pending owner review.

### FFXIV Hunt Board territory and occurrence checks

Open on Server A. The December 20 review flagged Cassie, Ovni and Pazuzu.
Compare the current client territory rows with the board's Anemos, Pyros
and North Shroud labels. The reported alternatives were Pagos, Hydatos
and Anemos respectively. Verify instance isolation and preserve historical
report keys before any correction.

The offline replay also showed a late terminal report closing a newer
occurrence. Keep `test_late_hunt_terminal_closes_only_its_bound_occurrence`
and `test_late_fate_end_preserves_new_game_start_epoch` in the Server A
replay. Require the matching Server B replay and owner acceptance. End and
defeat remain distinct outcomes.

### FFXIV saved collection visibility after grant replacement

A replacement Tracker grant hid previously saved records. Keep
[the grant replacement regressions](../questlog_ffxiv_journeys/test_collection_grant_replacement.py)
for cards, Orchestrion rolls and historical relics. Verify that another
character cannot inherit the records. A successful read does not establish
that automatic collection uploads are enabled.

### December 21 · A rejected Player Hub icon aborts the banner save

Open in production, fixed locally. The owner previewed both images and found their saved
values unchanged after reopening. Seven production icon requests returned
HTTP 400 with a response length matching the 2 MB size rejection. The UI
exits before sending the banner request. The
[pinned handler and upload regressions](../app/communities_social/tests/test_community_artwork.py)
cover both partial failures, retry without a duplicate upload, a profile-only
save, persisted artwork after reopening the fixture database, and non-owner
denial. The handler check fails on the original template. Production
acceptance requires reopening the existing hub after replacing both images.

### December 21 · Hunt Board places Pkuucha in the wrong territory

Open on Server A. The a_pkuucha entry in app/ffxiv/views_ffxiv_hunts.py
labels Urqopacha (1187). The reviewed hunt mapping for NotoriousMonster
245 and Name 13443 specifies territory 1188, Kozama'uka. Supersede the
zone in the December 20 synthetic example. Acceptance requires checking
the catalog and rendered mark against territory 1188. Native Base 17792
and live delivery still require independent evidence.

Isolated Server A fix on December 21. Pin the territory and exact public
report fields in app.ffxiv.tests.test_pkuucha and the rendered card,
expired replies, filter changes and offline behavior in
app/ffxiv/tests/pkuucha_browser.py. Halicarnassus sightings and pulls
previously used the kill timer. Require the separate recent report label
and suppress that timer for this pair. Production verification remains open.

### December 21 · FFXIV regression fixtures lagged behind main

The route inventory omitted nine existing Tracker paths. The quest
directory denial assertion passed no database to the registry lookup.
Reproduced both on 3b42e62b66c0. Keep the strict route comparison in
test_route_contract and exercise the unchanged denial assertion with
an empty release table in test_quest_directory. Isolated tests only.

### December 21 · Temporary owner acceptance of Pillow CVE-2026-137940

The owner accepted the worker-crash risk from GHSA-rr9w-vmjp-9cg9 on
Pillow 13.0.0 for PR 222 and subsequent changes pending a fixed release.
Pillow rates this Low and GitHub Reviewed rates it Moderate. The dependency
is still affected. Keep the complete pip-audit output and a visible warning.
Run scripts/security/test_pillow_risk.py. Only the exact sole finding in
both scans qualifies. Block on other findings, incomplete data, higher
severity, any newer PyPI release, an available fix or January 3, 2027 UTC.
Upgrade Pillow, rerun the full audit and remove this decision once fixed.
No other release or deployment is approved by this decision.

### December 22 · Community recurrence fills Posts and silently expires

Reproduced as eleven recurrence dates and one linked discussion on the
Casual Heroes wall. It rendered the schedule in Posts. Recurrence also
created dates only through 90 days after creation. The editor silently
propagated selected changes. The approved fix is implemented locally.
Pin [the event series regressions](../app/communities_social/tests/test_event_series.py)
for one wall discussion, tab placement and deep links, bounded recurring
generation, cancellation, scoped edits, authorization, RSVP conflicts,
month ends and daylight-saving time. Production acceptance pending.

PR 223 review follow-up. Legacy weekly children could each create another
native Discord recurring event on a series edit. A started series also
missed updates when its root had fallen out of QuestLog's upcoming dates.
Pin the root-only Discord update, distinct monthly bindings, and the
metadata-only PATCH for an elapsed root. CodeQL alerts 412 and 413 flagged
exception rendering in create and series edit. Pin both paths to the
explicit public validation message, including a diagnostic-bearing
fixture exception and malformed time-zone inputs.

### December 22 · IGDB pilot can interrupt legacy game-info discovery and activation

The candidate initially changed the operation list and OpenAPI document that
Core r229 compares exactly. It also changed the legacy document hash used by
the Server A activation tool, which would stop at contract_changed. The
corrected candidate keeps the served and checked-in legacy contracts intact
and loads the semantic schema separately. Preserve the
[legacy manifest, schema digest and activation-pin regressions](../questlog_public_game_info/tests.py)
with the pilot enabled, plus the exact broker origin check after cutover.
Production activation is pending.

### December 25 · Profile live poll overlaps the stream label and playing status

A public profile displayed two instances of Live on Twitch after polling.
The poll wrote the live label into the decorative dot, which is only eight
pixels wide. Its overflow covered the adjacent Playing row. The offline
placeholder also lacked the markup needed for a later live update.

The profile now uses separate dot, label, and title elements in both states.
Keep the profile live-label regression in
app/communities_social/tests/test_profile_mobile_layout.py. Exercise a live
profile with a long stream title and a playing status at desktop and mobile
widths, then verify unchanged polling and offline-to-live transitions.
Production verification is pending.

### December 25 · Journey shows legacy gameplay controls while Tracker owns the run

Confirmed on Full Vanilla 100%. The independent Tracker is still armed
after its heartbeat expired. The browser offers legacy gameplay actions
and shows independent_tracker_controls_this_journey when the server
rejects the write. Keep the server's ownership guard. Pin the browser
for owner, visitor, stale heartbeat, disarmed state and the race where
ownership changes after a poll. Regression checks are in app/alfador_tracker/test_gameplay.py and
scripts/test_journey_tracker_controls.cjs. Production installation is pending.

### December 27 · NWS02 · Weather location and dashboard zones

Matching the point zone name against the dashboard preference blocked
the saved area before hourly retrieval. Use the validated location zone
and check the local offset at both ends of each hour. The NWS03 owner
check passed 24 hours. Pin app.alfador_ai.test_weather_alerts including
alias, separate dashboard zone, incorrect offsets and DST transitions.
Keep the reader disabled for this release. Core replay and live activation
remain separate.

NWS04 validated all four PR 228 live research pairs. Core r245 reported
47 matching examples. The reader now requires the exact service flag,
current owner grant and both consents. The inactive notice follows the
service gate. Keep test_reader_requires_explicit_service_flag and the
release-lock, revocation and offset regressions. A successful live Core
read and playback still require separate verification.

### December 27 · NWS05 · Spoken forecast blocked by the automatic cooldown

NWS04 offered Core only the alert reader. A successful request was followed
17 seconds later by HTTP 429. The automatic rate entry was still active.
Core routing confirmation is pending. Isolated candidate only. Pin
Feeds.test_spoken_after_poll and its companion tests in test_weather_alerts.py.
Require a ready direct forecast even during cooldown, refusal of a premature
poll, independent 12/minute quota, and unchanged denial and retry behavior.
Server B must verify explicit routing, playback guards and live acceptance.

### December 27 · CORE-190 · NWS05 pairing and marine coverage

Server B confirmed r245 sends direct questions through the automatic
operation. The isolated successor d4f396a5 passed all 60 examples per
the Core report. Activation and independent release review are pending.
Feeds.test_coastal_rounding records why Core must never claim land
coverage from a rounded point. An inland synthetic location rounds across
a mock coastline. The alert retains SR.W and Storm Warning, with no
explicit coverage field. Keep the marine wording issue open for Core.

## Handoff notifications linked to a retired dashboard route

The local notification linked to /alfador/handoffs/ after the move to Elric.
The prior Git version also included file details for informational arrivals.
Use the registered owner review route and omit artifact metadata. Check
`questlog_handoff_reviews.tests.ReviewTests` for HTTPS route resolution,
privacy, duplicate suppression, policy and revision checks. Run
`app.alfador_ai.test_dashboard_handoffs` for owner access and bound decisions.
Delivery is tested with local fixtures. Live acceptance remains pending.

## FFXIV identifiers mistaken for probe paths · 2026-12-29

A valid Tracker review link containing pMa returned 404 before the login
redirect. Journey state returned HTML instead of its signed-out JSON refusal.
Reproduced on the prior and PR 232 middleware. Limit the pma exception to
the generated identifier on those two exact routes and the Journey page
and private invite routes. Both also reproduced on the first PR 233 head. Keep all other probe,
traversal and authorization checks. Pin app.test_ffxiv_probe_paths and
the unmodified Tracker gate. Live acceptance pending.

### Elric and Mustang remain still after explicit Play motion

With reduced motion enabled, the dashboard's global animation reset kept
the new portrait still after Play motion. Reproduced on eb74eef4. The
portrait now restores its own animation layer only on explicit opt-in.
Pin scripts/test_alfador_dashboard_motion.cjs on narrow and wide displays.
Check the actual character transforms, initial reduced motion, pause,
resume and tab visibility. Live acceptance pending.

### Elric forecast stops during tomorrow · December 29

The active weather question operation only returns 24 hours. A request for
the day after tomorrow cannot be answered. Keep that contract intact and
pin the separate seven-day operation in app.alfador_ai.test_weather_week.
Server A isolated candidate only. Core date routing, live acceptance and
deployment pending. A missing day must never be presented as a full week.

### NWS latest station report without a temperature · December 29

The public NWS example returned a fresh report with no temperature, while
three of the last twelve reports had usable temperatures. A latest-only
request hid current conditions. Use one bounded station history response
and keep one complete recent reading. Pin DashboardDayTests in
app.alfador_ai.test_dashboard_day for missing, stale, future and reordered
reports. Server A candidate pending activation and owner verification.

### December 29 · Your Day precipitation percentage

The seven-day dashboard displayed “Peak hourly chance” above “Precip —”,
making the percentage appear missing. The candidate labels precipitation
probability separately from accumulation, including unavailable amounts.
Run node scripts/test_weather_cards.cjs against the dashboard asset and
Weekly.test_six_hour_totals_across_midnight for day boundaries. Owner verification pending.

### December 29 · Bleach dependency gate on PR 236

The dependency audit rejected Bleach 6.4.0 for GHSA-g75f-g53v-794x even with
ESO archived. Creator bios also used Bleach. No email linking was found.
The candidate uses nh3 with explicit allowlists. Run app.test_html_cleaning,
app.test_scraping_protection.ArchivedEsoVisibilityTests and the full dependency
audit. Keep ESO archived. Live verification remains with the owner.

### December 29 · Elric dashboard still used the former name in URLs

The overview and its linked browser endpoints used the former dashboard
prefix. Move them together to /elric/ without redirecting old bookmarks.
Keep registered Google callbacks and service APIs stable. Pin this in
app.alfador_ai.test_dashboard_preview.ElricRouteTests and verify the
owner overview and retired address after the owner activates the release.

## Reforged weapon search test reached the player database · 2026-12-30

The Greatsword regression depended on the configured database through
the public builds lookup. With an unreachable test database the adapter
reported research_adapter_unavailable. The test now supplies an empty
public build collection and uses the real game catalog for search and
record reads. Run questlog_public_research.tests under an explicit test
environment with no external database and local game catalog copies.

## Public research release check missing from Git

The deployment instructions referenced a local-only checker. Missing evidence,
changed pins or stale Core receipts must block the cutover. Run
`python -m unittest scripts.security.test_lookup_continuity` in the test
environment. Synthetic evidence verifies the checker only. Server A still
requires the reviewed four-game registry and fresh Core receipts for the
exact activation. Keep the last verified release and registry together.

## Shared icon and the older Admin route registry · 2026-12-30

Admin could fail to render when a worker still had the old URL registry.
The template now hides the icon link until its named route is available.
The isolated candidate also restores the icon module needed by five
Tracker tests that raised AttributeError on main. Keep the existing
Tracker hashes and run the full Server A gate with the game catalogs.

Run app.admin_operations.tests.test_site_icon and
app.admin_operations.tests.test_app_ownership with the Server A admin
assets. Cover both URL registries, dual admin authorization, CSRF,
upload rejection, normalization and restore. Live owner acceptance
remains separate.

## Selected icon broke shared pages on older workers · 2026-12-30

With a custom icon selected, workers missing both icon routes raised
NoReverseMatch while rendering the shared favicon and navigation. The
candidate uses the standard logo for that render and keeps the saved
selection. The regression failed before the fix. Run
`app.admin_operations.tests.test_site_icon.SiteIconTests.test_admin_navigation_survives_worker_without_new_url`
to check both logo locations, the hidden Admin link and recovery of the
custom URL when the current registry returns.

### Reminder access and delivery checks missing from CI

An outdated setup prevented the callback, disconnect, delivery, search and
timing checks from reaching their assertions. The offline reminder workflow
runs `python -IB scripts/reminder_ci/run.py` on the checkout. Require all
five named tests, no skips and no socket attempts. Use Elric settings and
management paths while preserving the registered Gmail callback.

This CI check is independent of the historical reminder release. Keep that
release blocked pending reconciliation of its 13 source checksum mismatches,
verification of both overlays and archives, and Core and provider acceptance.

### Offline research checker reached the player database

The guarded Greatsword searches for Elden Ring and Reforged also consult
public builds. The checker isolated the Tracker session but left that
second database session connected to the configured application database.
Keep both sessions inside the worker's synthetic SQLite transaction. Run
`scripts.security.test_lookup_continuity.WorkerIsolationTests` and the
four-game guarded search and record checks. This fixture supplies no
player data. The live service still checks current publication and bans.

### Creator directory blank artwork · December 30

An expired banner or an empty banner left a blank panel even with a working
public avatar. The directory now prefers the banner and uses the public
avatar when needed. Pending deployment. Pin in
`CreatorDiscoveryFrontendTests.test_directory_artwork_uses_only_the_public_avatar_as_fallback`.
Check working, missing and failed banners and a failed avatar in Chromium.

### December 31 · FFXIV world manifest fails after Server A source reconciliation

Open. The 9c49d10c reconciliation replaced the diagnostic introspection
module while the separate world registry still required its previous hash.
Public research passed, but world discovery returned HTTP 400 and blocked
Core r253. Evidence in runtime_data/reviews/20261231-world-manifest01.
Before cutover verify the registered world descriptor against the exact
candidate in addition to the four public research checks. Require the six
operations, both enabled flags, and the reviewed release digest. Reject a
single changed source hash. After activation require authenticated HTTP 200
on Server B and four fresh public receipt pairs. No live recovery verified.
Pinned by LookupGateTests.test_world_guard_refuses_introspection_drift and
the extracted-tree check in deploy/bin/check-alfador-lookup-continuity.py.
Include both world data directories and the reviewed world-release.json
in offline validation. Restore matching code and registry together.

### January 1, 2027 UTC · Redesign blocked public research across all games

**Open in production.** The registry still described PR #256. Redesign
changes starting with #259 modified 39 pinned Python files and added eight
through #270. All four public starts returned `native_dependency_changed`.
FFXIV disappeared from public discovery even though its separate world
manifest still passed. No pinned game data differed.

**Required on every site update, including layout work.** Keep development
branches out of the serving checkout. Compare the exact release with the
reviewed Git tree before updating inventories. Review changed, added and
removed Python paths, including tests. Check all four full inventories and
both lookup inventories against the four matching registry documents.
Never regenerate pins from an unreviewed working tree. Preserve the deployed
design and application logic when correcting stale inventories.

Run `LookupGateTests.test_shared_site_change_blocks_all_four_games` in
`scripts/security/test_lookup_continuity.py` and the public research
deployment gate in AGENTS.md. Check installed files again after activation.
Require FFXIV search and record in public discovery, the separate six-operation
world manifest, and fresh Core search-to-record receipts for all four games.
The isolated before/after replay in
`runtime_data/reviews/20270101-redesign-research02/start.log` confirmed
that matching inventories restore admission on the same redesigned tree.
The Public research continuity CI job exercises the synthetic regression.
Server A must still check the full release with the installed inventories.

### January 1, 2027 UTC · Tracker checksums lag the Journey redesign

**Owner-approved checksum correction pending activation.** The PR #270 tree fails
`bash deploy/bin/check-ffxiv-tracker-continuity` for
`app/ffxiv/static/ffxiv_journeys/workspace.20261113-1.css` and
`app/ffxiv/templates/questlog_web/ffxiv_journeys.html`. Styling changed
and the Journey page includes shared FFXIV navigation. The served CSS
matches the redesigned source. The owner approved the exact CSS and
template pins for the unchanged PR #270 tree. Verify both Tracker gates
on each release. This is separate from public research admission.

### January 1, 2027 UTC · Payment removal and public research

PR #273 changed 13 Python files and removed six. All six public research
inventories still described #272. The four-game gate reproduced
`native_dependency_changed` while the FFXIV world reference passed.
Use the shared-site regression in `scripts.security.test_lookup_continuity`
and check the exact extracted release, including changed tests and removed
modules. Require all four fresh Core pairs after activation. Recovery pending.

`PrivacyPolicyRegressionTests.test_policy_covers_current_questlog_data_flows`
still expected the October 4 effective date after the policy had switched to
an updated date. Check the exact January 1 label and the no-payments text
in `app.test_privacy_policy` together. Update this assertion on each policy
revision and include the suite in the release preflight.

### January 1, 2027 UTC · FFXIV overview interrupted every public lookup

Open on Server A. PR #275 changed views_ffxiv.py and views_landing.py.
All six #274 dependency inventories pinned both. All four public lookups
failed with native_dependency_changed and FFXIV disappeared from discovery.
The world reference gate and the database registry were unchanged.

For the isolated candidate run deploy/elric-research/rehearse.sh through
questlog-stage. Require a changed isolated source to block all four games.
Run replay.sh against the exact sealed archive under the same wrapper.
Require all four public starts and same-game lookups after changes to the
disposable website, including a new API and game. The site and service
must see distinct source trees. No automatic trust of changed files.
Keep the existing shared-source negative test. Require reviewed production
mounts, authenticated manifests and four fresh Core pairs before closure.

PR #276 proposed a release under /srv, whose owner can replace a child
directory. Reject that path in deploy/elric-research/verify-units.sh and
check the root-owned parent chain on Server A before installation.

### January 1, 2027 UTC · Base Elden Ring public map evidence

Open. The 1.17.3 weapon 4000000 record carries reference:i1074 and an
out-of-bounds second pin for lot 1047400920. Its generic summary omits
Caelid and Caelem Ruins. The atlas resolves both. The public catalog has
247 out-of-range projected overworld placements and eight off-map primary
weapon links. See runtime_data/reviews/20270101-er-map-read01/audit.py.
Require a single consistent Greatsword destination and verified wording,
valid in-layer coordinates for every published pin and deep link, and no
fabricated routes or borrowed mod evidence. Recheck the website and the
separately compiled public lookup before acceptance with Core.

Candidate checks in scripts/security/test_er_base_map.py cover 328 original
placements (including those past the public list cap), eight broken primary
links and the single Greatsword destination. Build with
scripts/security/build_er_map_lookup.py using the original reviewed 1.17.3
pair as input. Keep the new pair and all inventories together. Production
and Server B acceptance remain pending.

### January 1 · Reforged equipment and shared atlas tests used retired fixtures

Twelve failures reproduced before and after the base map change. The matched
2.3.11.3 release uses a new equipment archive and a complete atlas. The old
fixture read the first category (413 graces) as four weapon entrances.
Check all four IDs, coordinates, visibility and count by kind. Pin the 603
weapon records including Fire Knight's Longsword, updated projection totals,
archive and versions. Check the guarded home-layer assignment and real image
binding. Run app.test_er_err_weapon_catalog, app.test_er_err_armor_catalog,
app.test_er_err_talisman_catalog and app.test_er_err_site_release together
with equipment locations and scripts.security.test_er_base_map. Isolated
candidate only. Preserve these tests in the research source inventories.

### Convergence Greatsword guide missing from map search

The weapon guide had a wagon location but the map indexed only native
markers and features. Its native object begins disabled. Keep the guide
searchable and visible at its documented position without recording an
active pickup. Isolated candidate. Pin with GreatswordGuideTests in
app.elden_ring_convergence.tests before release.

### January 1, 2027 · Community links lost the selected post in chat

Open in production. A fragment such as #post-393 is absent from HTTP
requests. Chat showed the generic homepage card and older posts could
fall outside the first wall page. Keep posts and events on distinct
server paths with public-only metadata and legacy fragment navigation.
Pin with app.communities_social.tests.test_share_paths, the community
feed permalink tests and community_event_tabs.cjs. Verify a fresh
public post and event in Discord after deployment.

### Community regression fixtures lagged behind the live site

Five checks failed on unchanged #280. Pin the actual new_post destination
type, both new social partials and the two-argument FFXIV job picker in
the broadcast, ownership and community regression tests. Pair the positive
route inventory with app.game_servers.tests.test_retired_palworld_page
to keep the retired route absent. Isolated correction pending release.

### January 1 · Share preview script check missed uppercase tags

PR #281 CodeQL flagged the lowercase-only script expression in the test.
Use the HTML parser and pin mixed-case tags, comments and quoted attributes
with SharePathTests.test_mixed_case_script_elements. The page test still
requires both scripts and checks their syntax. No runtime filter changed.

### January 1 · Linked event and older discussion share paths

PR #281 review found two potential 404s. Pin the actual platform row for
an event and its RSVP calls with test_linked_event_uses_source_for_preview_and_rsvp.
Keep a public wall discussion reachable after its event leaves the schedule
with test_discussion_outlives_event_but_respects_cancellation. Preserve
cancellation, group boundaries, author visibility and blocking. Pending release.

### January 1, 2027 · Consent endpoint and Journey gear URLs

CodeQL #414. The reminder test accepted lookalike Google hosts because
the domain separators were wildcards. Require exactly one matching action
and parse its HTTPS endpoint. Pin ReminderGmailTests.test_exact_google_consent_endpoint
in scripts/reminder_ci/run.py.

CodeQL #410 and #411. Journey assigned guarded detail and icon strings
from DOM data to URL properties. The guards could also coerce arrays.
Construct both local paths from validated numeric IDs. Pin valid links
and text-only fallback in questlog_ffxiv_journeys/test_workspace_refresh.cjs.
Both corrections await main-branch CodeQL verification and deployment.

### Personal feature links showed the QuestLog homepage in Discord

The shared HTML head emitted the homepage title and URL for Start a Journey
and My Builds. Isolated correction in app.templatetags.page_previews.
Pin app.test_page_previews with real guest and owner templates, distinct
catalog pages, private URL exclusions, and app.communities_social.tests.test_share_paths.
Fresh public and Discord previews remain pending deployment.

### Brand test inspected the retired library alias

The notification wording assertion read a module alias after the library
moved into discovery_library. Keep both assertions against the active source
in app.test_questlog_brand_identity. Isolated correction pending release.
