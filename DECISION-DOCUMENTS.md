# QuestLog and Alfador Decisions

## 2026-12-30 — Approved handoff notification reconciliation

Main can send file metadata and an Admin link for recent pending reviews.
The Server A copy filters to actionable owner decisions but links to the
retired /alfador/handoffs/ route. Its tests assert the obsolete link.

Approved for the QuestLog review worker, Elric, Discord and Fluxer:
retain configured destinations, opt-in delivery and existing access controls.
Require an enabled dispatcher and authorized owner, a current actionable
review and the matching revision. Send a generic approval notice and a link
built from alfador_web_handoff_review on the fixed QuestLog HTTPS origin.
Exclude paths, hashes, commands, descriptions and mentions. The owner still
reviews in QuestLog. No approval or execution occurs through a notification.

Verify the link through Django resolution, denied access, disabled delivery,
stale revisions, informational items, deduplication and payload privacy using
SQLite and mocked transports. Preserve delivery receipts on rollback.
No external test messages or activation are part of this change.

## 2026-12-06 — FFXIV Discord timer relay and live boards

The approved Discord relay keeps saved webhook credentials on QuestLog and
accepts authenticated requests from Fluxer over the local Gunicorn socket.
Per-node gathering messages produced 23 separate notices in the reported
sample. Gathering and Daily / Weekly Resets now default to one editable
message each. Admin → Broadcasts controls Discord delivery independently
using the existing guild-owned configuration. Live board, grouped digest,
and Off are available for each. Gathering supports section and expansion,
job, type and exact-item filters. Reset sections and cadences are independent
of the Fluxer reset toggles. Ocean Fishing uses its existing registration
alert. Lodestone maintenance is outside this relay.

QuestLog builds both boards from server-side data and stores the confirmed
message ID and content fingerprint per destination. Pin each initial
message once in Discord. An explicit unknown-message response permits
recreation. An unconfirmed initial post stops automatic creation to prevent
duplicates. Verify the channel and reconcile that board's bookkeeping before
reattempting an unconfirmed creation. Filtered node links use the existing
Gathering Timers page with a validated numeric node ID.

Verify both board creates and edits, repeat polling, rotation and restart,
scope rejection, digest deduplication, reset timestamps, the gathering link,
and independent Fluxer alerts before enabling in production. Rollback is
the paired prior source release and removal of the dedicated relay secret
from the runtime environments. Discord pins can be managed in the channel.

Use a dedicated `FFXIV_TIMER_RELAY_SECRET` in both service environments.
Install the QuestLog endpoint before updating Fluxer. No schema change is
required. Roll back the Fluxer client before withdrawing the endpoint.

## 2026-12-06 — Fluxer LFG updates and FFXIV maintenance notices

The Dungeon Crawlers roster changed in QuestLog, but Fluxer rejected the
message edit. Its original card used an absolute artwork URL while the
roster edit sent a relative path. Use the existing artwork URL validator for
edits and include the canonical start epoch so Fluxer displays the scheduled
time in each viewer's timezone. Preserve the UTC fallback for other consumers.

Add an initially disabled FFXIV Maintenance entry in Admin Broadcasts that
uses the existing site admin and Fluxer guild/channel authorization. The
requested destination is Casual Heroes FFXIV News (1503384995466491646).
Poll the official North American Lodestone maintenance index every 15 minutes
when enabled. Post upcoming game server and Lodestone outages. Keep separate
regional windows in one card and edit by official notice identity. Match
separate follow-ups only when the service and dated title identify a single
original. Hold unrecognized date formats for source verification. Transient
Fluxer edit failures are retried without posting a duplicate.

Verify the original card edits in place with a join/leave, confirm the clock
using a Fluxer client in another timezone, and confirm an initial notice and
a changed notice share the same message ID. Disable the config to stop
polling without removing past notices. No database schema migration is needed.

## 2026-12-30 — Approved four-game release checker reconciliation

Server A has a local deployment checker. Git references it but lacks the file.
The installed Python database driver has no transaction access-mode option.
Preserve the fixed START TRANSACTION READ ONLY control solely at the start
of the deployment checker's registry and receipt reads. This is the approved
exception to the direct SQL rule. No user input or data is part of this
statement. Use SQLAlchemy selects for all data access. Do not relax the
transaction to read-write. This does not change site or Core permissions.

Test all four games with synthetic registries and receipts including mismatched
versions, stale calls and wrong identities. Keep the live registry and receipts
outside Git. Real pre-cutover and post-activation checks remain mandatory.
An unavailable checker blocks deployment. Retain the last verified release.

## 2026-12-02 — Validation and provider messages

**Status.** Owner approved these fallback messages.

Preserve deliberate validation text, response codes, and authorization.
Unexpected failures use “Invalid request details.” for discovery and LFG,
“Invalid Staff Board settings.”, “Invalid Route Studio request.”,
“Invalid Stream Arena settings.”, “Invalid Journey request.”, “Invalid
JSON.” for Access Governance, and “Invalid image source” for build comments.
The remaining approved messages are “Invalid Highlight Hunter request.”,
“Invalid Highlight Hunter limit or cursor.”, “Invalid LearningOS request.”,
“Invalid CreatorOS request.”, and “Twitch sync is temporarily unavailable.
Try again.” These messages exclude native parser and provider diagnostics.

## 2026-12-02 — Game API input error responses

**Status.** Owner approved these fallback messages.

The DD2 map and progress routes use “Invalid map coordinates.” and
“Invalid progress request.” when a raw parser or conversion error occurs.
DD2, Enshrouded, Mortal Shell II, Remnant II, and Crimson Desert build
routes use “Invalid build request.” No Rest for the Wicked uses
“Invalid build payload.” Deliberate validation messages and status codes
retain their current behavior, including Enshrouded's missing-build and
build-limit responses.

## 2026-12-02 — CreatorOS media and Discord role provider errors

**Status.** Owner approved these response messages.

Keep the Twitch reconnect instruction for missing or expired account links.
Other playback failures use “Twitch clip playback is temporarily unavailable.”
YouTube provider failures use “YouTube sync is temporarily unavailable. Try
again.” Unexpected Discord role creation failures use “Discord request failed.
Try again.” inside the existing flair partial-success message. Success
payloads, the saved flair, permissions, and status codes retain their
existing behavior.

## 2026-12-02 — Quest Control provider failures

**Status.** Owner approved these response messages.

AMP action failures use the existing operation message without the provider's
diagnostics. Failed BloodyBoss AMP calls use the existing operation-specific
fallback for the BepInEx log, encounter catalog, workspace, encounter
deployment, or BloodyBoss.cfg deployment. Failed ScarletRCON command
responses use “The ql command failed.” QuestLog validation and conflict
messages, reload counts, status codes, permissions, and success payloads
retain their existing behavior.

Verification covers synthetic provider errors, validation and conflict
responses, and partial reload reporting.

## December 2026 — Dashboard and collection decisions carried forward

### Browser routes and calendar selection

The dashboard and its browser actions moved to `/elric/`. Old dashboard
paths must return 404. Preserve the registered Google callback paths,
including `/alfador/gmail/callback/`, and the existing AI and Tracker
protocol names. Check `ElricRouteTests` in
[the dashboard tests](app/alfador_ai/test_dashboard_preview.py).

Keep Agenda calendar selection inline in Settings. A callback or legacy
chooser link returns to the Calendar card. Only an owner with a current
read grant can save a choice through the CSRF-protected form. If the grant
changes during lookup, discard the choices. Show readable names and use
Primary calendar for an unnamed primary calendar. Check
[the Agenda tests](app/alfador_ai/test_inline_agenda.py).

### Retired Spotify account integration

Keep live Spotify connection, callback and management routes unregistered.
Preserve historical grants and preferences without refreshing them. Sample
content in the private preview does not authorize provider access. Check
`RetiredSpotifyTests` in [the market tests](app/alfador_ai/test_spotify_market.py).

### FFXIV collection recovery

Replacing a Tracker grant must preserve QuestLog's saved observations for
the same owner and character. Verify the owner and character scope before
showing prior records. Historical relic evidence must remain distinguishable
from current seasonal progress. A saved read grants no upload permission.
Use [the grant replacement tests](questlog_ffxiv_journeys/test_collection_grant_replacement.py)
and [the saved access tests](questlog_ffxiv_journeys/test_saved_collection_access.py).
Keep direct add-on uploads separate from Desktop reads.

## 2026-12-01 — Custom link previews for FFXIV pages

**Status** — Live crawler audit verified. Owner approved the exact
metadata change below.

**Current behavior.** Of 20 FFXIV entry URLs checked with a Discord user
agent, 17 serve the generic QuestLog preview, two redirect to the sign-in
preview, and the Free Company landing has a custom title but shares the
QuestLog logo. The generic Open Graph URL points at the QuestLog homepage.

**Proposed behavior.** Give every public FFXIV page its own Open Graph and
Twitter card title, description and canonical page URL. Use matching FFXIV
artwork for each tool and use the public record's art when available for
item, quest, guide, collection, job and character pages. Publish image alt
text and absolute, anonymously fetchable URLs. Canonical URLs ignore
tracking parameters and retain route identities such as item and guide IDs.
Public Journeys may use a generic Journey illustration and their published
title. On routes that require sign-in the sign-in preview can name the tool
by its public label. It must never contain a private Journey title, invite
token, progress, account data or notes. Private and invite-only route
access, redirects, permissions, and unrelated previews retain their current
behavior.

**Verification.** Audit every FFXIV tool and public page family, plus
different records of each parameterized route. Check rendered titles,
descriptions, URLs, asset status and content type as an anonymous preview
crawler. Verify that auth redirects and private and invite-only routes
expose no private metadata. Package one owner-run Server A update and
verify fresh preview fetches after activation.

## 2026-11-30 — FFXIV Triple Triad registration in QuestLog

**Status** — Live read-only diagnosis verified. Owner approval for the
exact behavior below was granted.

**Current behavior.** The owner Journey shows the add-on's verified
registrations and a separate account checklist. The standalone Triple Triad
tracker reads only that manual checklist. Evercold Prep has 83 registered
cards and zero manual marks against the 475-card catalog.

**Proposed behavior.** Use the existing authorized Journey registrations
in both signed-in views. The Journey shows one Triple Triad section with
Collected and Missing, and the tracker highlights the same collected cards.
Use the Journey's linked character. On the standalone tracker, honor an
authorized Journey link, use the sole eligible linked character if there is
one, and offer a character choice if several qualify. Count the union of
verified registrations and the account's existing manual marks once per
catalog card, distinguish where each mark came from, and keep manual editing
limited to the manual marks. Missing means the card is absent from both sources.
Existing public or guest visibility, leaderboard inputs, decks and Tracker
permissions retain their current behavior. Server A reads stored records
without a new add-on, Core change, schema change or registration backfill.

**Acceptance.** Verify 83 Collected and 392 Missing in both views using
the 475-card catalog. Test duplicates, manual clear and toggle, approved
character selection, changed or revoked Tracker grants, guest and wrong-owner
access, no native records, and normal deck and leaderboard behavior. Exercise
the Journey's collection fragment and standalone card filters in the browser.
Package one owner-run Server A rollout with preflight, verification and rollback.

## 2026-11-30 — FFXIV Relics and legacy diagnostics cleanup

**Status** — Owner requested removal of the zero-stage Zodiac card and
legacy manual-sync diagnostics alongside the approved browser fix.

The owner Journey hides the zero-stage Zodiac placeholder from the Tracked
relics count. The saved row, earned Zodiac steps and Zodiac catalog remain.
Earned steps use one evidence line and individual linked items. The
catalog has one Browse relic catalog disclosure and names the selected
series. Settings removes the historical manual-sync status cards and
milestone duplicate. Unlink and End retain their existing owner-confirmed
actions under Journey management. The rollout is scoped to display and
performs no database writes.

## 2026-11-30 — FFXIV gear continuity during a same-job refresh

**Status** — Owner approved packaging the verified browser fix. Production activation pending.

**Current behavior.** Each new valid same-job gear timestamp changes
the browser request key. The current renderer clears the list while its
item detail read is pending. A detail response from one refresh ahead
can also be discarded. Separately, a rejected Desktop refresh can cause
a genuine evidence gap beyond the existing ten-second lease.

**Proposed behavior.** Retain the last verified browser loadout during a
same-job, same-epoch detail request only through its original deadline
and while the current overview still verifies that context. Accept a
newer matching verified detail response and replace the loadout only if
its content changes. Discard pending results and prior gear on job,
binding, authority, or freshness loss. The lease, commits, producer
pins, forms, journal and clock retain their existing rules. Affected
files are the owner workspace JavaScript and its template's asset
fingerprint, plus the collected JavaScript on QuestLog. Mythic owns the
separate Desktop source fix.

**Acceptance.** Run the actual JavaScript in Chromium on baseline and
proposed source. Exercise delayed unchanged and changed gear, details
ahead of overview, expiry, swap and swap back, a delayed prior result,
binding change and the continuing clock and journal. Any owner-run
deploy verifies the exact public asset and keeps a rollback copy.

## 2026-11-30 — FFXIV Journey Settings and Progress cleanup

**Status** — Owner approved the Journey Settings and Progress cleanup on November 30.

**Current behavior.** The owner Journey puts AI collection access and
legacy checks beside the collection results. Automatic collection tracking,
character sharing and visibility are spread across the page. The AI form
lists eligible grants because the server stores AI and Tracker authorizations
against distinct identifiers. A dated grant is not proof of which Desktop
connection is using the linked Journey. No grants have been changed.

**Live CSS finding.** The deployed owner workspace requests the
`workspace.20261113-1.css?v=5` asset. Cloudflare returned the older
`9fd319b99b145b3382666a05803c03b52ea9678c17c504aed292b98286fbf072`
content without the Progress grid rules. A fresh, content-versioned URL
returned the installed stylesheet
`b8a42d3145297f16a402d3245afec24b2e077bf3e3713bd94b9dbf3cb716658f`
with those rules. The current presentation JS and sampled item and card
image URLs responded successfully. The installed presentation route and
0.3.27 pins passed the owner verify script.

**Proposed behavior.** Add an owner-only Settings tab grouping Tracking,
Alfador access, Character and sharing, and Advanced diagnostics. Move
Automatic collection tracking, character/profile selection, visibility and
objective-sharing controls there, retaining each form's intended submit
action. Keep live progress, clock and journal on the Journey and keep the
existing public view. Progress uses the existing collection grid and
separate activity cards. Jobs & Gear and item-backed rows render the
verified item icon and linked name, including weapons and each relic part.
When an image is unavailable, the verified link remains usable. Preserve
manual and earned evidence and existing tabs. Version the stylesheet URL
with its content and verify the actual public response before sign-off.

**Alfador access.** Replace the connection chooser with one collection
access control for this Journey. Turning it on requires explicit owner
consent and one verified current eligible Desktop AI connection paired
with the existing Tracker connection. Validate both authorities, the
same owner, and the existing Journey binding at confirmation. When the
pair is unavailable or ambiguous, show that state and open the connection
flow in Desktop. Never guess from dates, reuse approval on a new grant,
or silently enable access on all historical connections. Turning it off
withdraws collection access for this Journey across the owner's previously
allowed AI grants. Existing grants and Tracker permissions stay intact.
Before enabling automatic selection, verify a supported Desktop pairing
proof. Until that proof exists, Setup may offer the Desktop connection
flow, and revoke remains available. Existing approved access continues
until the owner withdraws it or the established grant checks reject it.

**Acceptance.** Verify desktop and Android layouts against the live asset
hash, every affected form and old v1 client, icon and item links with
missing-art fallback, unchanged gear epochs and expiry, CSRF rejection,
and current/revoked/unmatched AI cases. Verify that no setting changes
as a result of opening Progress or Settings. Preserve the Evercold Prep
link, journal, clock, records and existing release. Production owner
activation is separate.

## 2026-11-30 — FFXIV Companion Collections and Jobs & Gear presentation

**Status** — Owner approved implementation and testing on November 30. Review scope and fixtures
are in `runtime_data/reviews/20261130-ffxiv-companion-presentation01`.

**Current behavior.** QuestLog’s Companion browser snapshot returns names
without catalog IDs for registered cards, rolls and gear. It displays a
second collection block beside the existing grid. The AI controls show one
row per eligible grant. Both forms currently use the shared CSRF failure
page. Gear expires after ten seconds. A read-only sample found 108 of 108
same-job and same-generation gaps longer than ten seconds, reaching 34 seconds.

**Proposed behavior.** Add one owner-and-Tracker-grant scoped, read-only,
versioned presentation model for the existing Journey Collections grid and
Desktop Companion. Include verified registered cards/rolls and earned
relic steps, real reviewed asset references and pagination. Preserve manual
and possession evidence independently. Show verified current loadout with
all ordered slots and dated Lodestone data only when matched to the linked
character. Keep the live job lease, journal, clock, current flows and v1
payloads. Move the legacy collection controls under Advanced. Show one
optional AI-access control for the verified eligible connection, with
explicit choice if more than one is eligible. Leave saved consent and
visibility in place. On a stale form, retain CSRF rejection and link back
to the same Journey with a fresh form. Companion data and game claims stay
private. No Core changes are required.

**Gear freshness follow-up.** Mythic should trace capture and send timing
for the verified loadout, and keep valid full samples arriving before the
existing deadline without consuming the context or journal budget. The
lease stays ten seconds. Record the exact producer adjustment for owner
review if timing changes are required.

**Acceptance.** Verify ID-based art and unknown fallbacks, stable pagination,
both rings and verified empty off-hand, matched profile timestamps, wrong
job/character denial, revocation, existing v1 fallback, manual checklist,
and the same linked Journey and journal. Test current, stale and foreign
origin form decisions in Chromium. Test any separately approved gear cadence
against the actual Windows package before live acceptance.

## 2026-11-30 — Persistent FFXIV Companion tracking and event alerts

**Status** — Owner approved implementation and testing on 2026-11-30.
Mythic IMPLEMENT01 and CLARIFICATION01 passed checksum verification. The
owner-run verification confirmed the existing 0.3.26 producer and 372
relic achievements on Evercold Prep. No runtime change.

**Current behavior.** The live 0.3.26 producer approves the 372 relic
IDs for the existing Evercold Prep Journey. The shipped collection
upload is a one-time operation. QuestLog also accepts verified current
job and level through the existing tracking context. The server has no
matched equipment feed or verified-login notification contract.

**Collection behavior for approval.** Add an explicit, durable
character-bound tracking choice for automatic collection writes, off
until the owner opts in. Keep the existing one-time flow available.
With the choice on, use a headless initial read, refresh on an unlock
event and use bounded reconciliation if a callback is missed. Accept
only verified positive evidence for reviewed relic achievements,
Orchestrion registration and Triple Triad registration. Suppress writes
on Pause, logout, revocation, stale proof or a different character.
Retain recorded positives on partial reads or failures, and retry the
same operation with its original timestamp and receipt. Show Gold
Saucer, Orchestrion and Achievements separately in Desktop and QuestLog.
Chocobo Racing awaits independent evidence. Unmapped weapons, tools
and armor keep their manual options.

**Job and gear behavior for approval.** On a verified same-character job
change, update the current job and level in place. Replace equipped
slots only after a fresh snapshot matches the current job and same
character. Show awaiting gear while the new loadout is pending and
discard old-job frames. Track changes while the view is closed. Keep
the existing Journey clock, journal and link.

**Voice behavior for approval.** Keep event voice separately opt-in and
off by default. Core may speak once for a verified event start strictly
after the verified login boundary when current world, territory, instance
and spawn evidence match. A first sighting on zone entry, a startup
baseline, an already-running event, unknown timing or a mid-session
attach without a verified login remains visual only. A same-login
reconnect preserves the verified boundary and dedupe. Clear pending
speech on authority or context loss. Preserve the existing MP3 path,
persona, wake and reminder behavior.

**Verification.** Use the existing linked Journey in isolated matched
builds. After login, record one reviewed relic, roll and card without
opening a window or clicking Sync. Check Desktop and QuestLog readback,
exact retry, incomplete scans, Pause and revocation. Swap jobs with
the panel open and closed, including a delayed old-job gear frame.
Replay verified post-login, already-running, unknown, zone-entry and
same-login reconnect event cases. Verify the pre-existing Blade,
Journey, Tracker and MP3 regressions from the pinned release baseline
and extracted candidates before any owner-run deployment.

**Source review result.** The two review ZIPs in
`runtime_data/reviews/20261130-ffxiv-companion01` passed their extracted
checks. QuestLog ran 393 tests (391 passed, two skipped), including the
private collection receiver and same-Journey gear swap. Core ran five
FATE policy tests on the verified r181 file and mode baseline. Production
activation requires the matched native producer and installed-client
verification, including the login and FATE start evidence on the existing
MP3 delivery path. No new producer pins or schema were activated.

## 2026-11-30 — Approve the 372 relic producer after the matched Windows load

The existing Evercold Prep pilot uses add-on 0.3.25 and only accepts
Blade achievement 2857 for relic milestones. The exact reviewed
Desktop 1.0.111 and add-on 0.3.26 pair can use the existing QuestLog
routes with the pinned 372-ID scope. After explicit owner approval
and verification of the loaded Windows pair, switch the legacy and
milestone producers and update the relic allowlist in one transaction.
Rollback restores the prior producer and Blade-only write scope.
Both operations preserve saved evidence, the manual checklist, clock,
permissions and Journey link. Verify one normal upload and an earned
step on both clients. No Server A or Core restart is required.

## 2026-11-30 — QuestLog relic discovery and grouped readback

The active Evercold Prep pilot accepts only Blade achievement 2857.
Stage a closed, private relic capability and grouped readback for the
existing 372-achievement catalog. The QuestLog installer preserves the
active Blade-only producer, stored records and current v1 write routes.
The broader scope requires an exact approved Mythic package and a
separately verified producer pin. Unknown weapon and tool mappings
remain manual. Verify the full twelve-packet scan, exact retry, grouped
owner display, Blade rollback, checklist, character link and clock in
the isolated application before release.

## 2026-11-30 — Rotate the two Blade producers to add-on 0.3.25

The 0.3.24 add-on’s upload path omitted achievement 2857 even when its
local preview found it. The reviewed 0.3.25 add-on reads that one
achievement for the same current character and session. Keep Desktop
1.0.109 and the existing QuestLog receiver. After the owner approves the
exact package and Mythic verifies its load, rotate the enabled armor and
Kobold pin and the enabled 2857 pin in one transaction. Rollback restores
the reviewed 0.3.24 producer to both pins. Existing data, link, clock,
permissions and service configuration remain in place. Verify the
achievement receipt and the single earned entry in both clients.

## 2026-11-30 — Blade milestone matched rollout review

Evercold Prep currently uses the 0.3.23 armor and Kobold producer. The
reviewed Desktop 1.0.109 and add-on 0.3.24 pair introduces a private
milestone receiver for achievement 2857 on that same Journey. This one
earned milestone covers Blade’s Honor and Blade’s Fortitude. QuestLog
installs the receiver with milestone writes disabled. After the matched
Windows load has been verified, one transaction advances the existing
armor and Kobold producer and enables the scoped Blade pin. A rollback
restores the previous producer and disables the Blade pin while retaining
evidence. Journey binding, manual checklist, clock, grants and AI consent
stay as configured.

Mythic passed the synthetic packaged mic check after raising the local
speech detector threshold from 0.50 to 0.65. Verify the owner's microphone
and speakers with background audio, quiet speech and deliberate
interruptions. Verify achievement 2857 through one normal collection check
and confirm the matched receipt and one earned row in both clients.
Server A installation, the matched Windows install and the producer
switch await one exact owner approval.

## 2026-11-30 — Match the collection path repair on Server A

QuestLog currently accepts the approved 0.3.22 producer for Evercold Prep.
The 0.3.23 add-on fixes the file identity check for a stream-loaded plug-in.
The matched Desktop 1.0.107 rollout uses a new exact producer manifest and
one reversible change to the existing pilot row. Apply it after verifying
the running Windows pair and return to the 0.3.22 pin if the pair rolls
back. Tracker grants, AI consent, collection coverage, timing and the
Journey binding stay as configured. Verify both producer identities on a
disposable Journey and verify a positive write through normal Mythic use
after cutover. The intermittent Windows microphone test remains open.

## 2026-11-30 — FFXIV loading and job-swap continuity

**Current behavior.** A brief gap in native samples can reset the Journey
view while the player is still in FFXIV. The browser also replaces verified
character and journal details on lease expiry, on a transient poll failure,
or when it returns to the foreground.

**Owner direction.** Keep zone loads and job swaps visually seamless and
preserve the previous fixes. During a short refresh, the owner’s open
QuestLog tab can keep the details it already displayed for up to eight
seconds beyond their original validity deadline. The page shows a quiet
updating status. QuestLog records time only within the existing lease.
Pause, unlink, access loss, and explicit source or journal clears retire
the relevant display. The browser hints include no expired game data.
The native source overlay uses the game's between-area indicators to defer
sampling during a short load while withdrawing old-zone evidence.

**Affected components and verification.** QuestLog’s private FFXIV Journey
workspace, Mythic’s FFXIV add-on, and the previously staged Desktop and Core
r180 continuity candidate. Test a failed poll, lease expiry, recovery,
explicit Pause, access loss, repeated job swaps, and real zone loads on one
existing Journey. Verify clock accounting, actual zone changes, logout,
and complete MP3 playback. The source change does not authorize activation.

## 2026-11-29 — Show expansions in Free Company Duty Clears

**Status** — Owner approved and implemented. All 102 focused tests passed.
Rendered JavaScript passed syntax and browser checks at 390 and 1440 px.
The live FC page still lacks the Expansion control. Owner restart pending.

**Current behavior.** Duty Clears has a category selector. Neither My clears
nor Compare players displays the expansion, and catalog ID order puts some
later duties among earlier content.

**Proposed behavior.** Keep the existing Duty category selector and add an
Expansion selector beside it using the shared FFXIV searchable combobox and
native select fallback. Default to All expansions. Show the expansion next
to each duty in both views and filter both views immediately on selection.
Order the choices from A Realm Reborn through Dawntrail, with a separate
Expansion unverified choice for rows without reliable attribution. Keep
Special Event I and II selectable there because their territory expansion
tags do not identify a playable event. Preserve duty keys, recorded clears,
player-wide totals, permissions, and the current save and undo behavior.

**Data source.** Pin the duty ID to TerritoryType.ExVersion relationship to
XIVAPI release a72e645591e5bf8b. All 373 catalog IDs returned an expansion
value in the read-only audit. Legacy entries can use an explicit reviewed
expansion when supported. Ambiguous entries stay unverified.

**Affected clients and services.** QuestLog Free Company Progress on mobile
and desktop. No schema or route change.

**Verification.** Compare representative labels across expansions against
the release data, including The Gilded Araya under Endwalker and the Bowl of
Embers under A Realm Reborn. Check category and expansion filters together
in both views, including a clean empty state and keyboard access, and
verify a successful manual save or undo keeps the filters and updates totals.

## 2026-11-29 — Free Company Duty Clears coverage and immediate updates

**Status** — Owner approved. Source and fixture checks passed. The running
Free Company page still returns the legacy catalog. Activation requires the
owner to restart `casualheroes.service` on Server A. No migration or static
asset collection is required.

**Current behavior.** Free Company Progress reads a hand-maintained list with
174 entries across 12 groups. There is no regular dungeon group, and normal
Eden, Omega and Alexander are missing. On a successful manual clear toggle,
the page updates My clears but leaves the member's Compare players cells and
completion totals on the initial page snapshot until reload.

**Proposed behavior.** Rename the tab Duty Clears and reuse the pinned FFXIV
duty catalog for dungeons, raids, trials and alliance raids. Include existing
Ultimate and Variant/Criterion entries and label the relevant difficulty in
the selector. Use the shared FFXIV searchable selector with its native
fallback. Match saved legacy clear keys to verified duty IDs without dropping
existing clears or counting the same clear twice. Keep unmatched existing
entries available until their IDs are confirmed. After an authorized manual
save returns success, update My clears, the member's comparison cell, the
duty totals and the player card count immediately. Keep manual writes under
the existing FC access rules. Automatic import of private Journey events is
outside this proposal.

**Affected clients and services.** QuestLog FFXIV Free Company Progress,
its existing clear API, and the pinned FFXIV duty catalog.

**Verification.** Compare each category to the pinned catalog. Verify existing
legacy clears, clear and undo in both views, totals and counters without a page
reload, failed saves without phantom marks, and denied writes by nonmembers.
Check keyboard selection and the layout on phones and desktop. Verify the
public page and an authorized save after activation.

**Results.** The catalog provides 373 pinned duties, including 103 dungeons,
144 raids across difficulties, 19 alliance raids, and 107 trials. Of the 174
legacy keys, 152 resolve to pinned IDs and 22 remain selectable. The Journey
summary resolves canonical names and deduplicates aliases. All 101 focused
tests passed. Browser fixtures at 390 and 1440 px verified the searchable
selector and real clear-button clicks, including undo and failed saves. The
broader FFXIV suite found a route fixture that omits four existing Companion
collection routes. Duty Clears changes no routes.

## 2026-11-29 — Record QuestLog signup method at account creation

**Status** — Owner approved. Production schema applied and verified on
November 29. The reporting query passed against production. The owner
requested activation alongside Tracker setup. Both schemas are in place.
The running application still needs the owner-run restart.

**Current behavior.** Successful Fluxer signups record a registration funnel
event and queue the existing private staff and site notifications. Admin's
account breakdown uses current linked provider IDs. Linking Discord later
can move an account created through Fluxer into the Discord count. An
account created with email can also move into an OAuth count after linking.

**Proposed behavior.** Persist the signup method on new QuestLog accounts
when they are created. Use that value for Admin's account breakdown. Keep
login, linking, email verification and existing notification destinations
as they are. For older accounts, use a matching successful signup event
when available and show an unknown method when the origin cannot be verified.

**Affected clients and services.** QuestLog email, Discord and Fluxer
registration, account storage and Admin Registration Funnel.

**Verification.** Create one test account per method and verify the Admin
breakdown. Link additional providers and sign in again. Neither action should
change the recorded method or produce another signup notification. Verify a
new Fluxer account produces one private Fluxer notice and one bell notice per
eligible site admin. Verify existing account totals and restricted-account
exclusions before production activation.

## 2026-11-28 — Save additional games on Gamer Hubs

**Status** — Owner approved. Source updated. Production activation pending.

**Current behavior.** Gamer Hub settings show the inherited Games We Play
picker and send selected games to the profile API. The API returns success
but skips that field for Gamer Hubs. The main game is set when a hub is
created and identifies its game page and directory filter.

**Proposed behavior.** Save the selections as additional games while keeping
the hub's existing main game fixed and first in its displayed list. Label the
main game separately in settings and explain that it stays selected. Allow up
to 20 games total, deduplicate selections, and preserve the existing
community profile behavior. Additional games display in Games We Play.
Game-page placement, directory categorization, and LFG defaults still use
the main game.

**Affected clients and services.** QuestLog Gamer Hub settings, profile save
API, and the hub's Games We Play display. No schema change is required.

**Verification.** Add a game, save, reload settings and the hub, and remove
the additional game. Check that attempts to remove the main game, duplicate
selections, non-owner updates, and existing community saves behave as
specified. Verify the affected production paths after activation.

## 2026-11-28 — Use Gamer Hub names in public URLs

**Status** — Owner approved. Source and additive slug backfill prepared.
Production activation pending.

**Current behavior.** Gamer Hub pages use their database IDs in public URLs.
The live route `/gamer-hubs/20/` opens Elden Heroes. Directory cards and
shared links generated by QuestLog currently use the numeric route.

**Proposed behavior.** Use a stable, unique name-based slug for each hub.
Elden Heroes would use `/gamer-hubs/elden-heroes/`. Assign a numeric suffix
only for collisions or reserved names. Keep assigned slugs valid when hub
names change and redirect existing numeric URLs to the named pages. Continue
using the internal numeric IDs for API and membership operations.

**Affected clients and services.** QuestLog web, Gamer Hub discovery and
detail pages, links from posts, events and game pages, and bookmarked URLs.

**Verification.** Check existing and new hub links, numeric redirects,
duplicate and reserved names, renames, and existing visibility rules. Verify
the public Elden Heroes page and its bookmarked numeric URL after activation.

## 2026-11-28 — Accept hosted Fluxer community webhook URLs

**Status** — Owner approved. Source updated. Production activation pending.

**Current behavior.** Community Event Delivery rejects a webhook copied from
hosted Fluxer with “Invalid event Fluxer webhook URL.” The shared validator
allows `fluxer.app` and `fluxer.gg` only. Fluxer’s published instance metadata
now advertises `https://fluxer.com/api` as its public API.

**Proposed behavior.** Accept the exact HTTPS host `fluxer.com` for Fluxer
webhooks with the issued `/api/webhooks/{id}/{token}` and documented
`/api/v1/webhooks/{id}/{token}` paths. Require the standard HTTPS port on
this host and reject non-webhook paths and redirects from the new host.
Keep established Discord and Fluxer formats and delivery behavior. Preserve
encrypted storage, masked display, the owner save/test permissions, and
separate LFG and scheduled-event destinations.

**Affected clients and services.** Server A QuestLog Community Settings,
its owner-only Test action, scheduled-event announcements, and the shared
LFG webhook validator and delivery paths. Activation needs the owner’s
normal production restart.

**Verification.** Reproduce rejection with a synthetic URL. Check both
supported paths through save, test, and delivery with mocked HTTP. Check
lookalike hosts, nonstandard ports, paths and redirects, Discord regression,
and stored-secret masking. Verify production route health after activation.
The owner can use the existing Test button to send a real message.

**Sources.** [Fluxer hosted instance metadata](https://api.fluxer.app/.well-known/fluxer)
and [Fluxer webhook API](https://docs.fluxer.com/http-api/webhooks/).

## 2026-11-28 — Gamer Hubs navigation and community layout

**Status** — Owner requested the reference layout and a direct route to
standalone creation.

**Behavior.** Add Gamer Hubs directly after Communities in the shared
desktop and mobile navigation registry. Expose standalone creation from
Gamer Hubs, Communities, and the site Create menu. Keep the existing
community-owner button for nested hubs. Use the reference's compact banner,
inline hub-card actions, and shorter settings profile. Keep the remaining
settings in an expandable panel, with the same ownership and save rules.

**Verification.** Check the live sidebar's navigation source, render the
sidebar and profile on the candidate, and exercise standalone and nested
creation. Check the shared route on production after the owner restart.

## 2026-11-28 — Gamer Hub game picker and artwork fit

**Status** — Owner requested this change to the existing Gamer Hubs design.

**Behavior.** Search the existing site IGDB API from the creation form,
including games without dedicated QuestLog game pages. Use a server-signed
selection for the saved identity and art. Keep the native game and mod
choices available for entries outside IGDB. Fit banners and covers without
stretching or clipping logos. Use existing uploaded art, sourced game art
and the existing gradient treatment.

**Verification.** Test creation for an IGDB game outside the QuestLog list,
reject modified selections, and validate the existing game routes and
server-rendered template syntax. Check signed-in creation after activation.

## 2026-11-28 — Real Gamer Hubs and community management

**Status** — Owner approved implementation and production rollout. The
complete source is in the Server A checkout. Activation requires the
owner-run rollout because it restarts QuestLog.

**Current behavior.** The clickable Gamer Hubs preview lives outside the
product. The community overview's Game groups card links to the existing FC
page or displays a guild name. It has no hub creation, membership, or feed.
Manage community scrolls to an owner panel. Editing from the directory
opens a separate long modal. The banner uses a contained image in a fixed
frame, which leaves empty side panels on the supplied Casual Heroes header.

**Proposed experience.**

- Keep Communities as the umbrella. Add Gamer Hubs directly beside it in
  QuestLog's Community navigation and on the directory. Put **Create a
  Gamer Hub** at the top of the Gamer Hubs directory and next to **Gamer
  Hubs** on a community home for its owners.
- Use the FFXIV hub's compact image header, shared navigation pattern, and
  responsive card spacing. Use community-owned banners, existing game
  artwork and the existing gradient fallback. Render banners edge to edge,
  keep profile titles and actions out of the crop, and preview the crop
  in settings at phone and desktop widths. Use the long description in
  About and a short description in the hero.
- A verified player can create an independent hub with a name and game.
  Type defaults to Hangout and can be changed to Free Company, Guild, Clan,
  or Raid Team. About and one HTTPS invite link are optional. Starting from
  a managed community preselects that parent. The server verifies ownership
  before attaching a hub. Hub creation has no Legacy threshold. Existing
  Community creation and moderation rules retain their current behavior.
- A hub has its own QuestLog home, member roster and posts, with the existing
  group finder and events. Use the existing community-backed membership,
  post/photo, moderation, event and LFG records. A small hub metadata record
  supplies its canonical game, type and optional parent. Parent membership
  does not automatically enroll a player in a hub. The parent can surface
  publicly visible hub events using the same event records.
- A hub is unlisted until its owner chooses to submit it for the existing
  discovery review. List approved public hubs in the Gamer Hubs directory
  and on their game hub, including FFXIV. Show joined hubs in My QuestLog
  and expose the hub audience in the existing post and LFG composers.
  Show a parent breadcrumb when linked. Keep the current Casual Heroes FC
  link as its existing destination, with owner control to attach a hub.
- Replace both Edit Community entry points with one full-page settings
  experience. Use Profile, Platforms & XP, and Event Delivery & LFG tabs,
  each with its own save and inline error state. Profile owns name, tags,
  images, descriptions, visibility and social links. Platform settings
  retain Discord and Fluxer OAuth and their existing Unified XP/Legacy
  rules. Stoat and Root use validated HTTPS invite links. Event Delivery
  displays configured status and accepts replacement webhook URLs without
  rendering stored credentials. Hubs can show optional invite links
  without inheriting the parent's bot connections, XP settings or webhooks.

**Affected clients and services.** QuestLog web, its existing community and
game hub discovery, the owner editor, post and LFG pickers. Use additive
browser routes and hub metadata with existing APIs, URLs and bot delivery
contracts preserved. Review schema activation separately from source.

**Verification.** Walk through verified independent creation and owner
creation from Casual Heroes. Verify failed foreign-parent attach, no implicit
membership, private and unlisted visibility, existing bot delivery and XP,
posts/photos and LFG backed by the same records, guest behavior, and
correct discoverability on FFXIV and My QuestLog. Verify settings saves,
webhook masking, banner crops, keyboard navigation, and phone/desktop
layouts. Verify existing community and FC pages and registration still load.

## 2026-11-28 — Restore FFXIV references and answer quest questions by zone

**Game scope regression.** Core r151 allowed an admitted WoW Forever intent
to handle the FFXIV zone clarification when the user did not repeat the
game. The follow-up must stay with the selected FFXIV catalog, including
while live location is unavailable. The staged r152 Core fix checks the
explicitly requested game and the confirmed activity scope before catalog
dispatch. During a brief loss of activity it retains the recent FFXIV
reference scope. The named zone remains public reference input. No
changes to the Server A contract, authorizations, or MP3 delivery.

**Status** — Owner approved implementation on November 28, 2026. The matched
Server A release and Core r151 are active. Core r152 addresses the reported
cross-game follow-up. Its activation and live Desktop and Web acceptance
are pending.

**Original failure before r151.** The FFXIV reference broker rejected its
release because the pinned shared Hub Access file differed from the deployed
file. Core r150 expected that same old release fingerprint. After a read-only
substitution of the current file hash, the catalog passes verification.
The resulting fingerprint differs, so changing Server A alone would leave
Core unable to admit the release. Separately, Core can read a live territory
or search quest titles. Neither operation finds quests by their starting
zone. The exact reference search also returns no match for `Koazma'uka`.

**Proposed behavior.** Review the shared Hub Access diff, repin only the
reviewed dependency in the Server A broker and update the matching Core
discovery contract. Keep the existing owner policy, read scopes, release
checks and mTLS. Add a paginated, read-only zone-quest operation against a
hash-pinned index derived from the existing quest catalog's issuer locations.
Return quest name, required level, issuer, start coordinates where known,
and the QuestLog quest link. Return no story or personal availability.
Use a verified live territory when present, or the place the player names
in the current conversation. Normalize apostrophes and case. Resolve a
unique zone name with a single adjacent transposition such as
`Koazma'uka`. Ask for clarification when multiple zones match. Present
zone results as quest starts in that zone. Use distance only when usable
live coordinates and a verified coordinate transform are both available.

**Affected clients.** Server A world-reference broker and Server B Core
shared by Alfador Web and Desktop. The catalog operation uses the existing
world-reference grant and adds no grant, schema migration, or journal
dependency. Keep live observation consent separate from static reference
access. Production activation requires matching releases on both servers.

**Verification.** Reproduce the rejected pin and verify exact old/new
fingerprints on both sides. Confirm Kozama’uka returns the verified starts
including Ripe for the Offering. Exclude To Kozama’uka from zone starts
because it begins in Tuliyollal. Cover exact and transposed spellings, an
ambiguous zone, no live location, stale evidence, and unauthorized access.
After activation test the original two-turn exchange in typed and spoken
chat. Preserve the approved MP3 reply path.

## 2026-11-28 — Two-way manual planning for the existing FFXIV Journey

**Status** — Owner approved source implementation and verification.
Production activation is outside this approval.

**Current behavior.** The browser edits the canonical Journey plan and
queue. Desktop can edit achievement pins through the Tracker, with no
authenticated native read or write for the manual plan or recent moments.

**Proposed behavior.** Add an owner-only native plan read and write
(`GET` and `POST /api/v1/alfador-tracker/ffxiv/journeys/{id}/plan/`) and
a distinct read (`GET /api/v1/alfador-tracker/ffxiv/journeys/{id}/moments/`).
Use the same owner, grant, device and character binding as the existing
FFXIV Journey. Read and write the canonical browser plan, with the browser's
existing limits and actions. Compare the same planning revision under the
canonical row lock. Require a stable operation ID for writes and return the
recorded receipt for an exact retry. Reject mismatched reuse. Keep manual
notes private to the owner and out of Core. Preserve the existing signed
Tracker access model. No new grants or default scopes.

**Affected clients.** QuestLog Website and Mythic Desktop. Keep the same
Journey and independent aim of bringing site and Desktop into sync. Leave
session controls, achievement pins and ER/ERR bindings intact.

**Verification.** Verify a save in each direction on the same Journey,
stable queue IDs, response-loss retry, conflict with an unsaved draft,
telemetry during an edit, wrong grant/device/character, and ER/ERR
isolation. Verify the plan works while journal sync and AI sharing are off.

## 2026-11-28 — Recover FFXIV tracking when the first context never arrives

**Status** — Owner approved the exact QuestLog recovery behavior. This
approval covers the source change and its verification.

**Current behavior.** QuestLog accepted a Resume on Evercold Prep with the
existing FFXIV grant and character link. No initial context was recorded.
The stored state was tracking with sequence zero and no source lease. The
next Resume returned `already_tracking`. The website's Pause button depends
on a fresh running clock, so the waiting state does not expose that control.

**Proposed behavior.** Give a newly reserved FFXIV generation ten seconds
from Start or Resume to deliver its first valid context. After that window,
the same authorized Desktop connection can Resume the existing Journey with
a new generation and current revision. A delayed context from the old
generation cannot start tracking. Keep the clock stopped until valid context.
Keep live leases, revision checks, operation receipts and grant and character
binding intact. No database migration, player reset, or grant change.

**Affected clients.** QuestLog Server A and its existing FFXIV Tracker API
used by Mythic Desktop. Diagnose separately why Desktop 1.0.94 with add-on
0.3.16 did not get its first context accepted. Leave Soulslike Journeys alone.

**Verification.** Reproduce Resume with no initial context. Confirm that a
concurrent Resume during the window is rejected, a fresh generation can
resume when the window expires, a delayed old event is refused, a valid new
context starts the clock, and normal leases and receipt retries still work.
Verify the same Journey revision and grant binding in isolated fixtures before
production approval. Complete live acceptance with a real quest update.

## 2026-11-28 — FFXIV Journey native quest synchronization

**Status** — Owner approved source implementation and isolated testing on
November 28, 2026, and asked to proceed toward production using the existing
styled FFXIV Journey. The full Journey template rendered the verified quest
sample in isolated testing. Activation is pending reconciliation of the web
service's source baseline. The reconnect freshness correction is a separate
regression repair.

**Owner-run coordination.** The production web process preloads the shared
checkout. The exact additional files in the candidate's `SHARED-WEB.sha256`
change primary-community sidebar selection and cache invalidation, and include
FFXIV aliases in the Discovery LFG filter. One shared-service restart would
load all three edits. The owner rollout prints these behaviors and requires a
separate explicit operator confirmation before copying the matching browser
asset and restarting. This is a combined rollout option, with 101 passing
isolated Journey and community checks. The script verifies live discovery,
the pinned Desktop OpenAPI, and the served browser asset.

**Current behavior.** QuestLog serves the owner-browser Journey. The native
Tracker FFXIV manifest and OpenAPI both return 404. Their candidate URLconf
is isolated. Its current events endpoint accepts duty and timing observations
only under the applicable Tracker scopes and rejects quest journal samples.
Mythic has verified an adapter and wire fixtures against the source contract.

**Proposed change.** Mount the reviewed FFXIV Tracker v1 routes under
`/api/v1/alfador-tracker/ffxiv/`, using the existing independent Tracker grant,
the FFXIV owner allowlist, and the exact character link approved in the browser.
Add the separate `journeys/{id}/quest-journal/` write from the November 28
Desktop contract. Require `tracker:timing` and `tracker:progress`, bind the
operation to the owner, originating grant, character commitment and current
source generation, and apply the revision, sequence, idempotency, and ten-second
freshness checks. Accept partial active quest work IDs and steps or explicit
unavailability. Show current verified labels when available in the existing
private Journey on Desktop and QuestLog. A missing work ID in a partial sample
never establishes completion or eligibility. Preserve the accepted source
timestamp and clear current evidence on withdrawal or source invalidation.

**Affected clients and services.** Server A QuestLog and the matched Mythic
Desktop adapter. Browser plans and notes remain site-owned. The owner directed
the first live rollout to use the existing Desktop journal feed with AI
sharing **on**. A separate journal producer for AI-off usage is outside this
rollout. QuestLog writes still use the existing Tracker grant and approved
character link. Preserve Soulslike Journey identity and storage, existing
grants, and public profiles. Default sharing and production activation remain
separate decisions.

**Verification.** Check both discovery routes and the matching OpenAPI pin.
Replay a bound quest sample with the existing Desktop feed and AI sharing on.
See it in both views of the same Journey. Verify foreign owner and character isolation, missing scopes,
expired/revoked grants, partial and withdrawn evidence, duplicate operations,
delayed samples, and reconnect generations with disposable data. Confirm a
fresh complete achievement snapshot restores pins to current status. After
separate activation approval, verify the same flow live, then test an opted-in
Alfador answer and switch to an existing Soulslike Journey to verify isolation.

**Discovery recovery.** After the owner restart, both native discovery routes
returned HTTP 401 `hub_access_required` because the browser VIP gate ran
before the native Tracker views. The recovery sends only the resolved native
FFXIV Tracker URL namespace through its existing Tracker authorization. The
browser link approval and Journey still use the browser hub policy. The
following owner-run restart covers the recovery only and reuses the collected
browser asset. The regression uses the default restricted policy with no
browser session, expects public discovery and native bearer authorization,
and checks that the browser endpoints still require a login. There are zero
of eight native observation tables in production. Installation of those
tables and activation of the exact owner-only pilot remain separate from
discovery and require an explicit owner decision.

**Owner pilot activation.** The owner requested full enablement on November
28 with AI sharing on. Production discovery matches the reviewed OpenAPI.
All eight native tables are installed. The installed FFXIV pilot allowlist
contains only the owner and the owner has one eligible existing Journey with
no native row or previous character link. The owner-run activation prepares
the native extension for that existing Journey and enables only that
allowlist in the same transaction. It grants no new scopes and leaves
browser character approval in place. Disposable verification covered an
idempotent activation, approval onto the same Journey, preserved plans, and
rejection of ambiguous destinations. The matched Mythic build still needs
the relog proof in the enrollment response before live journal acceptance.

## 2026-11-27 — Owner approval for established behavior changes

The owner requires explicit approval before an established setting, default,
fallback, or client-facing behavior changes. This applies to QuestLog on Server A
and Alfador Core on Server B, including behavior defined in code. Approval must
cover the exact proposed change before anyone implements, stages, or activates it.
A bug fix or performance request authorizes repairs within the existing behavior.

For any proposed change, record the current behavior, the exact proposal, the
reason, affected clients and services, verification steps, and the owner's
decision. Keep the proposal pending until the owner explicitly approves it.

### Alfador speech delivery

Spoken replies use MP3. Desktop uses MP3 streaming and QuestLog uses buffered
MP3 for browser playback. The answer and its item link remain visible if
playback fails. This decision permits MP3 reply delivery and no WAV reply path
or fallback. Any change to audio format, delivery mode, defaults, or failure
behavior requires a new explicit owner decision.

### Alfador persona as the only style source

**Status.** The owner approved the exact change, including removal of the fixed
ElevenLabs cue, on November 28. Source and live health were reviewed against Core
r155. Production rollout remains owner-run. The deployment
reports ElevenLabs v4. Luna is the Core source default; live health does not
expose the effective chat model.

**Current behavior.** The shared persona includes reply examples, instructions
for jokes and reaction styles, and sentence-count guidance. Core adds separate
route-specific wording prompts and can ask the model to rewrite a draft for
style. The FFXIV nearby narrator also has a separate delivery prompt and does
not receive the shared persona. Core adds the same fixed acting tag to
ElevenLabs requests in both its negotiated streaming and buffered MP3 paths.

**Proposed behavior.** Give model-written replies one short shared character
description covering Alfador's identity, relationship with Ryven, and personality
traits. Use it for normal replies and grounded retrieval, including nearby
quests. Remove sample replies, canned wording instructions, tone-only retries
and phrase trimming from those paths. Keep intent selection, verified evidence,
permission checks, language and naming rules, size ceilings, and factual
correction or failure notices. Remove the fixed ElevenLabs acting tag and send
the model's final spoken text with the existing pronunciation cleanup.
Apply to chat and voice through Core for Desktop and QuestLog. Keep the
configured model, voice, provider settings and approved MP3 delivery contract.

**Verification.** Compare first model drafts and delivered replies for ordinary
chat, a joke, a correction, directions, a live quest-distance question, and
grounded follow-ups. Use synthetic data, confirm the shared persona is the only
style prompt, and verify that factual and permission failures still fail closed.
Inspect the ElevenLabs request for final text without the acting tag, then
verify buffered and streaming MP3 and obtain an audible sample for owner review.
The r155 health response labels the separate unnegotiated controller path WAV.
The authenticated streaming and buffered reply code uses MP3. Actual playback
on both clients remains a live verification item.

### FFXIV Collection Tracker character search

Status — Owner approved the exact proposal on 2026-11-27.

Prior behavior — Leaving World blank runs Lodestone's North America
default search. QuestLog forwards a supplied World verbatim. Lodestone
silently ignores some variants, including lowercase world names. QuestLog
displays upstream errors as “No characters found.” A name containing an
apostrophe can display correctly but break the result's click binding.

Proposed behavior — Keep the same character name field, optional World
field, and ten-result limit. With World blank, request Lodestone's explicit
all-world search via `worldname=`. If a supplied world is ignored, match the
input case-insensitively against official world options returned with the
Lodestone results. Accept a trailing data center label in brackets or
parentheses when it matches the world. Retry once with the canonical world
name. Show a World field error if there is no matching world. If Lodestone
times out, returns a non-success response, or sends a page that is neither
an identified result page nor a confirmed empty result, report a temporary
search failure. Keep the no-results message for a successful empty search.
Render result names and worlds as text and bind selection to their exact
Lodestone IDs.

Affected clients and services — QuestLog's signed-in Collection Tracker page
and character search endpoint on Server A. Preserve the existing sign-in,
character confirmation and link flow, and collection sync behavior.

Verification — Compare a public Japanese-world profile's visibility in the
current default and all-world queries. Exercise an exact world, lowercase
world, world with data center label, invalid world, confirmed empty search,
upstream failure, and a name containing an apostrophe. Check that selecting
a result confirms its exact ID before linking and that existing linked
characters still open the collection view.

### FFXIV hub navigation and character sync

Status — Owner approved the three-link layout, grouped tools, and Link and
sync flow on 2026-11-27.

Current behavior — The FFXIV landing page leads with Free Company recruiting,
status, and news. Player tools are linked near the bottom. The tools hub and
sidebar repeat a long, flat list, and the character entry uses three labels.
The tools hub implies automatic syncing, but linking alone creates a pending
character. The tracker reloads after linking, asks the player to click Sync,
then polls for achievements before reloading again. Mounts and minions may
already be available during that wait.

Proposed navigation — Put the same three links at the top of the FFXIV
landing page, tools hub, and Collection Tracker: FFXIV Home, My Character,
and All Tools. Make My Character prominent on the landing page and link
directly to the existing tracker. Use the shared QuestLog card and navigation
styles, as on the Elden Ring hubs. Leave Free Company recruitment and application
links together in their landing-page section. Keep all existing tool URLs and
group their links under these headings:

- My progress — Collection Tracker, Journeys, Reset Checklist, Deep Dungeons,
  Field Operations, and Triple Triad.
- Plan my play — Job Guides, Market Board, Gathering Timers, Ocean Fishing,
  Hunts, and Housing.
- Play with others — Party Finder, Free Company Progress, and Apply to the
  Free Company.

Use the three main links in the FFXIV sidebar section, with individual tools
reachable through All Tools. Keep the current Hub Access controls and existing
deep links.

Proposed character flow — On My Character, put the name and optional Home
World fields before rewards information, with visible labels and a stacked
layout on phones. Each search result shows the character name and Home World
beside an explicit Link and sync button. That button is the confirmation.
After the link succeeds, start the first sync once with the exact returned
character ID. Keep the page, scroll position, and visible status in place.
Show character and collection results as each section becomes available,
including when achievements are still loading. If the link succeeds and sync
fails, retain the link, show the error, and offer Retry sync subject to the
existing cooldown. Returning players get one Sync now button and a last synced
label on the same page. Signed-out players still sign in and return directly
to My Character. No recurring automatic sync is added.

Affected clients and services — QuestLog web on Server A, including desktop
and mobile browsers. Preserve the approved Lodestone search, account-scoped
linking and sync, cooldown, reward rules, and game hub access rules. No
Alfador Core, Desktop, or add-on behavior changes.

Verification — At 320 and 390 px and on desktop, check that players can find
My Character from the FFXIV landing page in one click. Test guest sign-in
return, a signed-in first link with two clicks after typing, an existing
character's one-click sync, slow achievements, failed sync after a saved link,
cooldown, keyboard navigation, and unchanged access to locked tools. Verify
that link and sync run at most once per confirmation and that no account data
appears outside the owning session.

### FFXIV art direction and Lodestone character profile

Status — Owner approved starting implementation on November 27, 2026.
Use existing portraits, icons, and CSS for this pass. Owner-supplied banner artwork will follow.

Current behavior — All Tools groups 15 destinations in nearly identical
neutral cards. My Character opens with a small avatar and a horizontally
scrolling collection strip. QuestLog already saves a Lodestone portrait URL,
active job, Free Company, and job levels, but the character heading does
little with those fields. The existing server integration reads public
Lodestone pages and refreshes the linked character through the existing
sync endpoint.

Proposed visuals — Keep the approved three-link navigation, all destinations,
and the Link and sync flow. Give FFXIV Home and All Tools a banner using
approved FFXIV artwork. Add a gold accent and illustrated icons to My
progress, an aether-blue accent to Plan my play, and a violet accent to
Play with others. Keep single-column navigation on phones. Rebuild My
Character as a QuestLog profile with the large Lodestone portrait, name,
world, active job and level, Free Company, and Sync now at the top. Use
visible Profile, Gear, Jobs, and Collections sections. Keep mounts, minions,
achievements, the other collection categories, and rewards accessible under
Collections without a horizontal scrolling strip.

Proposed data behavior — Read the selected character's public Lodestone
profile on the existing Link and sync and Sync now flows. Show race and clan,
nameday, guardian, city-state, Grand Company rank, current public attributes,
and equipped slots and icons when present. Read equipped item names from
Lodestone's exact slot tooltips when available, and item level only when
Lodestone explicitly reports it. Render the current public job rows by
role. Hold the additional profile fields in one owner-bound snapshot tied
to the existing character record, with a fetch timestamp. Retain the last
successful snapshot on temporary provider failures and label it stale. Hide
new profile fields when the provider confirms that they have become private.
Read equipped gear only, with no inventory, account login, live game data,
or change to recurring sync behavior. Keep the current API routes and
existing link, cooldown, reward, and collection behavior.

Affected clients and services — QuestLog's FFXIV pages and existing
character sync on Server A. Core, Desktop and the FFXIV plugin are outside
this change.

Verification — Compare the new profile with Ryven Brodragon's public
Lodestone profile and an independent linked fixture. Check the portrait,
slot identity, visible item details, all returned job rows, timestamps,
private and unavailable states, and account isolation. Verify contrast,
navigation and layout at 320 px, 390 px and desktop widths. Check
the template and script syntax, all tools and collection destinations,
and repeat the original link, sync, retry, and cooldown checks.

### FFXIV character sheet and housing browse refresh

Requested November 28, 2026. Match the approved design's information
density using real Lodestone images, existing icons, and CSS. Move
equipped item and job icon summaries beside or directly below the portrait,
surface public attributes in the sheet, and put collection totals near
the top. Keep full collection and job views and the existing sync flow.

For Housing Tracker, use XIV Housing as a usability reference. Put the
world picker, filters, lottery status, scout freshness, and visible map
links ahead of supporting notes. Use QuestLog styles and the existing
PaissaDB cache and Gametora links. Keep the existing world default,
plot routes, and administrator-only refresh. Verify character and housing
templates, mobile and desktop layout, correct lottery labels, missing
data, filtering, and world changes with out-of-order responses.

### FFXIV compact Collections and housing eligibility

Requested November 28, 2026. Replace the long My Character scroll with
an overview and separate Profile, Gear, Jobs and Collections views.
Keep existing collection categories and search, and show long mount
and minion lists in batches. Use real Lodestone imagery and existing icons.

Put district, size, FC/personal eligibility and lottery controls immediately
above housing results. Decode eligibility with PaissaDB's documented flags.
Old cache entries have no eligibility fields and stay labeled unknown until
refreshed through the existing admin sync. Keep public read routes and
admin-only writes. Verify both eligibility flags, unknown data, filtering,
collection navigation, and phone layouts.

Proposed follow-up for owner approval — Refresh the selected world on
demand after the existing 15-minute cache window, coalesce concurrent
refreshes, and fall back to the last report on provider errors. Confirm
upstream usage expectations before enabling automatic requests.

### FFXIV job level badge correction

Requested November 28, 2026. My Character currently labels regular jobs
at levels 90–99 as CAP and highlights them as capped. Display those as
ordinary levels and show MAX at level 100, consistent with Dawntrail.
Scope is the job cards and XP bar styling. Verify by rendering job cards
at 90, 92, 99, and 100.

Separate reward follow-up — The existing XP and Legacy code infers a cap
from the character's highest job levels. Correcting reward eligibility
would need its own decision, including treatment of limited jobs and
previous awards.

### FFXIV Housing plot card labels

Requested November 28, 2026. Give each reported plot a dedicated Entries
field and explicit FC, Personal, FC + Personal, or unknown eligibility
badge. Preserve verified zero entries and label missing counts unknown.
Use original QuestLog district accents and icons. District screenshots
can be supplied separately. Keep district grouping, filter and map
behavior, public reads and administrator refresh. Verify rendered labels
and map links on desktop and mobile.

### FFXIV Profile attributes styling

Requested November 28, 2026. Replace the flat My Character Profile
attribute grid with color-coded combat stat groups and a compact identity
header. Use available official Lodestone profile and job icons, with
small text-labeled icon accents for stat groups. Preserve every saved
attribute, the existing sync and privacy behavior, and old snapshots.
Verify grouped and uncategorized attributes and the mobile layout.

### FFXIV equipped item links

Requested November 28, 2026. Make named gear tiles open the official
Eorzea Database. Use the exact equipped item link from its Lodestone
tooltip when present. Older snapshots and named items without a verified
detail link use an Eorzea Database name search. Keep unnamed slots
readable. Open links in a new tab to preserve the character sheet.
Verify an equipped item with a different glamour and existing snapshots.

### FFXIV item catalog, first release

Requested November 28, 2026. Add a public FFXIV item directory, category
filters, name and item ID lookup, and stable item pages and JSON routes.
Use one version- and schema-pinned XIVAPI Item snapshot imported to a
local read-only index. Render names, icons, levels, restrictions, base
stats, and trade/HQ flags when the source provides them. The browser does
not submit searches to the upstream API. Keep current gear links and
Market Board behavior. Full acquisition, recipes, shop and loot joins
require separately verified sources. Verify source coverage, multiple item
categories, URL behavior, and search/detail parity.

### FFXIV exact item destinations

Requested November 28, 2026. Replace gear name-search links with exact
item destinations. Existing named gear snapshots without a direct URL
resolve against the linked character's public equipped slots on click.
Verify the name, item level when known, and single destination before
redirecting. Item catalog results open their own exact QuestLog detail
pages. Remove the generic Lodestone search link on the detail page.
Check existing snapshots, glamour, duplicate slots, and unavailable
matches. Keep catalog search, sync, and permissions.

### FFXIV community previews

Approved to build November 28, 2026. FFXIV Home shows up to three public
FFXIV groups forming and three recent FFXIV community or player posts
below the banner, including for visitors without a linked character.
My Character shows one group and one post below unlinked character search
or at the bottom of linked Overview, after Gear, Jobs and collection totals.
Existing listings, post links, network discovery,
blocks, and moderation determine visibility. Recruitment reposts are omitted
from the post preview so group visibility is checked in one place. Verify guest and
linked views, visibility and empty states, and the FFXIV-filtered links.

### FFXIV public character finder and directory

Approved to build November 28, 2026. Add one Characters card under Play
with others. Its public page places Find a Character above a paged,
opt-in QuestLog character directory with Home World and Free Company
filters. Lodestone lookup uses the official public name/world search.
A stable Lodestone ID opens a read-only public character sheet. My
Character adds Share Character and a separate directory listing control.
Directory listing is off until explicitly enabled for the linked
character. Public views use Lodestone data and omit QuestLog account
identity, private snapshots, and rewards. Keep themed existing art and
icons for headers. Additional rotating art can use a curated set of
approved images. Verify public routes, search normalization, ownership,
opt-in/out, privacy, and phone layouts.

### FFXIV artwork in hub headers and Housing Tracker

Owner approved November 28, 2026. FFXIV Home, All Tools and Characters
select one of three genuine loading scenes retrieved from XIVAPI's
`LoadingImage` rows 2, 10 and 13. The Housing Tracker uses official
Lodestone district artwork for Mist, The Lavender Beds, The Goblet,
Shirogane and Empyreum. Images are packaged as optimized static WebP
assets. Housing plot eligibility, filters, lottery state, and map
destinations keep their existing data sources and behavior.

Artwork sources are [XIVAPI LoadingImage](https://v2.xivapi.com/api/sheet/LoadingImage?fields=FileName),
[Patch 3.4 housing preview](https://na.finalfantasyxiv.com/lodestone/topics/detail/359a1eebda113074fb0d67b6adef4f906e0f7e1b)
for Mist, The Lavender Beds and The Goblet,
[Shirogane Housing and Relocation](https://na.finalfantasyxiv.com/lodestone/topics/detail/e24df7e7a5494a6b17682f4ba4d8b8b59dd3942b),
and [Patch 6.0 notes](https://na.finalfantasyxiv.com/lodestone/topics/detail/66a742165e9415790247c1a1f7d909abf5becb5c/)
for Empyreum.

### Reuse QuestLog profile discovery for the FFXIV directory

Owner requested that the directory show existing FFXIV links. The separate
listing table was never installed in production. Browse now reads the
primary character from each existing linked account and respects the
account's current QuestLog discovery setting, hidden and account
status flags, and signed-in viewer blocks. Existing public Lodestone
profile handling and the Share Character shortcut remain in place.
Verify rendering against production links with a read-only query and
exercise the Home World and Free Company filters.

### FFXIV tool headers and Free Company Progress layout

Owner requested consistent image headers on the FFXIV tool pages and a
simpler Free Company Progress page. Reuse the existing XIVAPI artwork
and FFXIV navigation. Free Company Progress puts the group finder and
My Character above Players, Mounts & minions, and Raid clears, with a
single raid series chooser. Data sources, completion records and write
permissions remain as implemented. Test template and script rendering,
mobile layout, roster and filters, and game-specific group creation.

### FFXIV item catalog sort and acquisition

Owner requested sorting by name, item level and where items come from.
Keep name ascending as the default and add explicit sorts for name,
item level, required level, category and verified acquisition method.
Retain filters and sort while paging. Index acquisitions from the
same pinned XIVAPI game build using Recipe, GilShop, GilShopItem,
SpecialShop, GatheringPointBase and Quest rows. Unknown acquisitions
remain unverified. The index covers 29,123 items and the existing
50,883 item records were verified unchanged before catalog promotion.

### FFXIV Item Database duty reward filters

Owner requested dungeon, raid, and trial acquisition filters. Add indexed
duty rewards to the existing item catalog, preserving original items and
shop exchanges. Teamcraft loot relationships are from commit
`10df8f61cf94791a32526d6032e405284d68e8ae`, with source hashes recorded
in SQLite metadata. Duty IDs and categories resolve by unique normalized
title and official content type from the pinned XIVAPI build.
Verified coverage is 6,426 items with duty rewards, and 34,844 items
with any source. Links to Teamcraft credit the provider in the catalog.

### FFXIV Relic Tracker scope and picker standard

Owner clarified November 28, 2026. Relic Tracker and the Relics collection
cover combat relic weapons and armor with a verified relic upgrade chain.
Exclude Antiquated Stormblood job armor, which is starter gear and can be
repurchased for gil. Exclude gear sold outright for Allagan tomestones.
Keep ordinary dungeon and tomestone equipment, Bozjan and Law's Order armor,
Occult Crescent zone armor, crafting and gathering tools, Deep Dungeon
weapons, Ultimate rewards, and glamour collections in the Item Database or
their existing tools. A weapon remains eligible when its relic quest uses
tomestones as a material currency, as with the Manderville series.
Excluded entries disappear from the tracker while their saved rows are
retained. Item names link directly to their QuestLog item detail pages.
Progress remains editable from the tracker.

FFXIV item detail pages and their JSON responses show verified shop prices
and required exchange items from the catalog's pinned game build. Keep
alternative offers separate and show each offer's complete cost and reward
quantity. Verify gil, tomestones, mixed exchanges, and legacy catalogs.

Use the Item Database's dark-blue, gold-focus searchable combobox as the
shared FFXIV picker pattern. Apply it to new and updated FFXIV dropdowns,
with a native fallback, field label, keyboard navigation, and selected
state. The shared component supports each form's existing submission flow.
Verify eligible series, existing progress, direct item URLs, keyboard
selection and mobile display.

### FFXIV collection reference pages

Owner requested November 28, 2026. QuestLog hosts public collection reference
pages keyed by collection category and stable game row ID. My Character,
public character profiles, and Triple Triad link to the same reference pages.
Relic equipment continues to use existing Item Database and Relic Tracker
routes. Public records contain catalog data only. Character ownership and
progress remain in the existing character and tracker flows.

Collection pages link verified unlock items and achievement rewards to exact
QuestLog item pages. Item pages link back to unlocked collectibles and group
container outcomes as possible contents. Verify all category routes, the
Company Chocobo, Wind-up Moogle, the Omega Foot Gear Coffer, and handling of
an unavailable local catalog. The snapshot records collection feed hashes,
the pinned item build, and the exact LuminaSupplemental dataset revision.

### Chat Bridge endpoint labels

Owner requested server and channel names on November 28, 2026. Show cached
names on Admin, Discord, and Fluxer bridge cards. Scope name lookup to servers
owned by the viewer's authenticated platform identities. Show an unavailable
label when the name cannot be resolved. Preserve stored IDs for bridge
operations and verify the existing visibility and ownership checks.

### FFXIV exchange requirements and collection catalog activation

Owner requested exchange requirements November 28, 2026. Show the exact
input items and quantities next to each verified exchange on the item page
and on collection entries with purchasable unlock items. Link the input
items to their QuestLog pages and label the legacy Astronomy exchange
historical. Verify Channeler's Horn +1, scrip shops, the collection catalog,
and the absence of unpriced indexed exchange rows before activation.

### Alfador collaborative builds and Mythic automatic speech capture

**Status** — Owner approved the revised collaborative build flow on November
28, 2026, including model-led comparisons with no three-option cap. The
separate Mythic automatic microphone proposal remains pending approval.

**Collaborative builds.** Core r148 treats “Not a random build, an actual build”
and “Let’s build around Wing of Astel together” as random-build requests. A
pending playstyle question for a random roll can also consume a later choice.
QuestLog's existing ERR weapon search returned zero rows for “something
strange.” The same read-only catalog verified Wing of Astel, Death's Poker, and
Family Heads by name. The pasted interaction alone cannot establish which
route or upstream response the original shortlist attempt reached.

**Proposed build behavior.** On a request to build together, create a
conversation-scoped draft for the explicitly requested edition, then use the
fresh active edition when the user leaves the edition implicit. Cancel any
pending random-build question when the user explicitly switches to working
together. A request for a custom build, an explicit rejection of random
generation, or a weapon to build around must never enter the random calculator.
Keep an explicit request to roll or reroll available. Preserve decisions already
made in the draft and ask one relevant question at a time. For “something
strange,” give GPT-6 the player's wording, their build choices so far, and
access to verified records across the correct edition's public weapon catalog.
Let GPT-6 search across weapon families, request additional pages or detailed
records, and decide what “strange” means in this conversation. A fixed list,
category, skill requirement, or scoring rule must never define “strange.”
Let the player request a specific number or ask to see more. Otherwise, the
model should surface enough meaningfully different options to support the
decision. Group longer lists by how they play. Compare the relevant tradeoffs,
including requirements, spell synergy, resource cost, and how the weapon fits
into combat when the catalog supports those details. Include item links.
Validate the selected record IDs and factual claims against the supplied
records. If evidence or the lookup budget limits coverage, show the verified
options and retain the search context so the player can continue. Wait for the
player to choose a weapon. Then work through level and
stats, casting tools, spells, and equipment with the player. Do not add an
automatic save, tab open, or a finished loadout to a weapons-only request.
Apply the conversation behavior to Elden Ring, Reforged, and The Convergence
using the edition-specific catalog. No change to the established random-roll
settings or private build access.

**Verify builds.** Replay the reported turn sequence with an old random-style
question pending and with no pending state. Assert zero random calculator calls,
retain Reforged and “magic weapon with spells backing it up,” return a verified
comparison, and wait for a weapon choice. Verify that GPT-6 can interpret the
same wording differently as build choices change, examine later pages, compare
more than three options when useful, and continue after “show me more” without
repeating the prior suggestions. Verify that the validator rejects an
unverified selection. Test edition overrides, genuine
“surprise me” and rerolls in the random flow, missing evidence, cancellation,
and text and voice delivery.

**Automatic speech.** The archived Mythic capture source requests echo
cancellation and noise suppression, then decides it heard speech using signal
level and time. A synthetic tone caused audio upload events both with and
without playback declared. Core's current text guard targets one old
transcription-hint artifact. It does not distinguish speech, source, or intent.
The archived capture fixture is not proof of the exact installed 1.0.91
capture source, nor does the transcript identify the audio source in each clip.

**Proposed microphone behavior.** For Mythic Desktop automatic listening only,
use a local WebRTC voice activity classifier before starting a speech turn or
sending any clip for transcription. Reject Windows loopback capture as an
automatic microphone source. Use OS-provided playback echo cancellation where
it supplies the playback reference, and confirm separately whether it
suppresses game audio on Mythic. Drop filler-only automatic transcripts such
as “mhm,” “umm,” and “음” before displaying them or starting/interrupting a
reply. Preserve intentional short speech such as “stop,” an answer to a
direct question, and typed text. Preserve push-to-talk, the existing wake,
mute, sensitivity and privacy choices, and MP3 output. Do not record game
output, enroll a voiceprint, or add audio retention. Voice detection still
cannot identify who spoke if outside dialogue reaches the selected mic and
survives echo cancellation. If Mythic cannot suppress that case, stop and
bring the specific limitation and implementation choice back for review.
QuestLog browser capture is outside this change.

**Verify microphone capture.** Confirm exact installed and candidate capture
sources. In isolated fixtures, exercise quiet speech, matched short answers,
wake, deliberate stop, push-to-talk, silence, tones, keyboard sound, fan noise,
and filler-only transcripts. In the normal app, exercise Alfador playback,
game music, and spoken game dialogue with the selected headset or speakers.
Check both before transcription and before chat admission. Noise and rejected
input must not upload, add a chat row, cancel a reply, or trigger a response
as appropriate for the stage of rejection.

### FFXIV quest reward walkthroughs

Owner requested November 28, 2026. A quest reward source links by its
stable quest row ID to a public QuestLog walkthrough. The page shows the
quest giver and map position, level and class requirements, available
prerequisites, ordered journal objectives, linked item rewards, and
follow-up quests. Use the same pinned game patch as the Item Database.
Verify Taking the Red end to end and check the exact links for all
indexed quest reward sources before activating the quest catalog.

### Sidebar primary community platform

Owner clarified November 28, 2026. When the selected profile community has
multiple platform entries, the sidebar displays that group's active,
approved primary platform. The sidebar falls back to the selected row if
the group has no eligible primary. The profile selection remains the source
for membership and activity delivery. Updating either selection invalidates
the requesting user's sidebar cache. Verify the real Casual Heroes grouping,
pending and inactive primary rows, and standalone communities.

## 2026-11-28 — Community and Gamer Hub roles and invitations

**Status** — Owner approved the role and invitation proposals in chat. Source
implementation and tests. Production activation is separate.

**Current behavior.** Communities and Gamer Hubs share QuestLog membership
rows. Existing platform invite links open external chat services. Hubs can
allow direct QuestLog joins. Event and post management is owner-controlled.

**Approved behavior.** Keep stable Owner, Officer, Recruiter and Member roles
with group-specific display labels. Owners and authorized site admins manage
names, memberships and assignments. Officers manage events and posts.
Recruiters, owners and officers with the invite permission can send bounded
QuestLog invitations. Accepting follows the group's join policy. Recipients
can decline and mute invites per group. Site admins can pause an entire
group or an individual sender and revoke outstanding invites. Preserve
existing platform links, memberships and owner identity. Existing legacy
roles keep their current permissions until explicitly reassigned.

**Verification.** Exercise both group types, separate permissions for a hub
and its parent, closed-group approval, concurrent and repeated invitations,
expired and revoked links, muted and blocked recipients, audit records and
CSRF enforcement. Check the OWASP Top 10 2025 risks for the feature and map
authorization and audit handling to NIST CSF 2.0.

**Security and release checks.** Role IDs and owner identity are authoritative
on the server. Display labels are presentation data. POSTs use CSRF protection
and the existing account and admin guards. Hash invitation codes at rest, keep
them out of request URLs, apply expiry and one-use redemption, and serialize
invite limits and acceptance. Render role labels and account names as escaped
text. Verify schema compatibility with `manage.py ensure_group_access --preflight`
before activation. The additive schema installer has a matching `--check` mode.
The reminder command records delivery per RSVP and event start so repeated
timer runs are safe. The timer is separate from the web service.

These checks support OWASP Top 10 2025 and NIST CSF 2.0 least privilege
(PR.AA), data security (PR.DS), monitoring (DE.CM), and response
mitigation (RS.MI) for this feature. Group and sender pause are the
operator containment controls. Review their audit entries during rollout.

## 2026-11-28 — Public view-only FFXIV Journeys

**Status** — The approved public fields and watchlist scope still apply. The URL and publication flow were superseded by the ERR Journey publishing decision below.

**Current behavior.** FFXIV Journey creation is private. The Journey and
imported watchlist are accessible only through the owner workspace. The
owner URL serves editing controls and is subject to the existing hub gate.

**Proposed behavior.** Add an owner-only Share Journey action with a field
preview, Publish, Copy public link, and Make private. Keep existing Journeys
private until their owners publish. A different public URL uses an opaque
share ID independent of the owner token and supports direct no-sign-in
viewing. The viewer displays the Journey name, selected achievement names
and available progress with its freshness label. Add a separate opt-in
for the full imported achievement watchlist, with search and pagination and
the same freshness handling. The public URL can link directly to the
watchlist when enabled. Keep private notes, unpublished objectives, quest
journal contents, live location, character bindings, grants and edit controls
out of public HTML and data responses. Unpublishing invalidates the link.
No discovery listing is added in this change.

**Affected clients.** QuestLog's FFXIV browser Journey and its public
viewer. Keep Desktop and Core Tracker discovery, permissions, and payloads
unchanged. Preserve ER and ERR sharing and the owner's FFXIV editing flow.

**Verification.** Exercise a signed-out visitor, different signed-in user,
and owner. Cover private, published, and unpublished states, pins-only and
full-watchlist opt-in, partial and stale progress labels, missing or revoked
source, wrong-game tokens, owner-only publication with CSRF, and denial
of write methods on the public URL. Verify revocation invalidates the
link immediately and no owner data or controls appear in public responses.

## 2026-11-28 — ERR Journey publishing is the standard

**Status** — Owner directed this change in chat. It supersedes the separate
public-share-code proposal above. Source implementation and verification.

**Standard.** Follow Elden Ring Reforged's established Journey workflow
when adding Journey features to other games. Save & Publish saves the
owner's plan and enables view-only access at the normal Journey URL.
Use the canonical Journey visibility flag. A public Journey needs no
separate code. Make Private closes public access. Owners can explicitly
create or revoke an invite code for private, view-only access. Preserve
the signed-in QuestLog shell with `web_user` in interactive and fallback
templates.

**Affected clients.** FFXIV Journey browser editing and viewing. Use the
previously approved public fields and optional watchlist. Keep Tracker
contracts and owner-only controls unchanged. Keep FFXIV out of Soulslike
public listings and legacy token-only read APIs. Private invite codes
are valid only while the Journey is private. Publishing revokes any old
private invite. This does not publish any Journey on the owner's behalf.

**Verification.** Check atomic plan save and publication, the canonical
public URL while signed out, owner and non-owner views, private invite
creation and revocation, and public-to-private transitions. Verify that
the old public URL cannot reveal an owner snapshot or private fields.

## 2026-11-28 — Review the full deployment before calling a release complete

**Status** — Owner-directed QuestLog release standard. Applies to standalone
features and changes that become active through a shared service restart.

**Before activation.**

1. Review the exact candidate diff and the regression results. Confirm that
   the candidate implements the approved behavior and preserves unrelated
   changes. Identify all pending source changes that the restart will load.
2. Review the deployment end to end. List the required database tables and
   migrations, configuration, assets, permissions, workers or timers, and
   compatible clients. Specify install order, read-only readiness checks,
   verification steps, and rollback. A schema compatibility preflight checks
   whether an installer can run. Readiness requires a separate check that
   the required schema actually exists and matches. Keep activation pending
   while a required dependency is missing, and complete the approved setup
   steps before enabling the feature.
3. Activate only the reviewed scope with the required owner authorization.
   Record which source and prerequisites were installed and which services
   loaded them.

**Before reporting completion.** Verify the changed workflow through the
production URL and the normal user entry point. Exercise the relevant
signed-in roles, signed-out access, and fallback behavior. Check both the
visible page and its underlying actions, including the correct `web_user`
context when a request fails. Confirm that the running service is using the
reviewed source. Report the last verified state as source tested, ready for
activation, activated, or live verified. Use **complete** only after the
required live checks pass.

**Group access acceptance.** The deployed route rendered the unavailable
fallback because the five access and reminder tables were absent. For this
release, `ensure_group_access --check` must pass against the running site's
database. Then open the page as a signed-in owner, verify the roster and
invite controls, and confirm a permitted invite can be accepted and an
unauthorized member cannot send one. If reminders are in the release,
verify the timer runs and delivers one reminder for the test RSVP.

## 2026-11-28 — Starting a group requires Community or Gamer Hub membership

**Status** — Owner directed the member-only behavior in chat.

**Current behavior.** The LFG tab and Gamer Hub overview can expose creation
links to visitors. The standalone composer can ignore a disallowed community
selection, and the creation service permits a site-admin bypass.

**Approved behavior.** Only existing members and the owner can start an LFG
within that Community or Gamer Hub. Use the same server check for the button,
direct composer URL, and creation API. Linked platform rows of the same
Community count as one membership. A parent Community and its Gamer Hubs
retain separate membership. General Play Together creation remains available
under its existing rules.

**Verification.** Cover signed-out users, members, owners, nonmembers with
site-admin permissions, parent-only members, and linked platform membership.
Verify both entry points and reject a direct submission for an unjoined group.

## 2026-11-29 — GIF picker first-open loading, preview size, and pagination

**Status** — Owner approved in chat. Source tests and the configured GIPHY
first-page checks passed. Production activation and browser layout checks
are pending.

**Current behavior.** The Community and Gamer Hub wall picker opens with a
placeholder already in its results container. Its empty-container check skips
the trending request. The preview tiles crop GIFs into an 80-pixel strip, and
the signed-in GIPHY search and trending endpoints return at most 20 results
without a way to request the next page. Some provider failures appear as no
results.

**Proposed behavior.** On Community and Gamer Hub walls and their replies,
show trending GIFs on first open and when search is cleared. Use a full-width,
scrollable results pane up to 420 pixels tall with uncropped previews up to
128 pixels tall, adapting the grid to phone widths. Offer **Load more** in
search and trending whenever GIPHY returns another page. Append 20 results at
a time, reset pagination when the query changes, and show a retryable failure
when results cannot load. Keep the current provider, attribution, PG-13
rating, sign-in and rate-limit checks, and GIF attachment validation.

**Affected paths.** QuestLog web Community and Gamer Hub post and reply
composers and the shared GIF API. Retain the existing first-page response for
other callers, adding optional pagination metadata and offset support.

**Verification.** Check first open, search, clear, multiple pages and the last
page, rapid query changes, provider errors, and selecting a GIF in both
composers. Verify larger previews and keyboard selection at phone and desktop
widths. Run the existing post and reply tests and verify the signed-in
production flow after activation.

## 2026-11-29 — FFXIV shared Journey viewer parity with ER/ERR

**Status** — Owner approved the expanded viewer fields in chat. Implemented
in source. Production activation and live visitor verification are pending.

**Current behavior.** The public and private-invite viewer shows the Journey
name, pinned achievements, and the optional full achievement watchlist.
The ER/ERR public Journey shows a read-only overview and progress, with
current objective, up next, and objective lists filtered by owner sharing
settings in the canonical Journey state.

**Proposed behavior.** Use the ER/ERR Journey as the standard for the FFXIV
viewer. Show Overview, Objectives, Goals & Watchlist, and Recent Moments on
the same read-only Journey page. Include recorded play time, personal deaths,
Journey completion state, and verified completed duties and gameplay
milestones. Use the canonical ER/ERR visibility rules for current objective,
up next, queued objectives, and completed objectives. Give the owner the
same sharing choices in the FFXIV editor. Preserve the existing watchlist
opt-in. Keep private notes, raw quest journal, live location, character and
device bindings, and owner-only controls out of the viewer.

**Affected clients.** FFXIV browser owner workspace, canonical public
Journey, and private invite view. Publication still uses Save & Publish.
Save and sharing controls stay at the bottom. Existing public and invite
URLs and access rules apply. Desktop, Core, and ER/ERR are unaffected.

**Verification.** Test the owner, another signed-in player, and a signed-out
visitor. Cover public access, private invite access, revocation, shared
versus unshared objectives, goal and watchlist freshness, and milestones
with and without authorized source data. Confirm owner fields and mutation
controls are absent from rendered HTML and that signed-in navigation remains
signed in. Check the deployed Journey from a visitor session before reporting
completion.

## 2026-11-29 — FFXIV Journey character and activity progress

**Status** — Owner approved character selection and expanded sharing in
chat. Source implementation and 147 targeted tests passed. Production
activation and a live viewer check are pending. The read-only Server A
preflight found that additive sharing and progress setup is pending.

**Current behavior.** The Journey and Lodestone character sync are separate.
Evercold Prep is public and has no linked Tracker or saved watchlist. Ryven
already has a synced QuestLog character with saved job and mount snapshots.
QuestLog also has distinct sources for verified Tracker duty events,
self-reported clears, Deep Dungeon runs and personal bests, Field Operations,
character-scoped relics, and manually tracked Triple Triad cards.

**Proposed owner view.** Add Character and Progress to the canonical Journey.
Let the owner select one of their already linked Lodestone characters for the
Journey, independent of starting the Desktop Tracker. Show the selected
character's name, public portrait, Home World, Free Company, and synced job,
crafting, and gathering levels. Show collected and missing mounts using the
same catalog and completeness rules as the Collection Tracker. Display
verified Journey duty completions by dungeon, trial, raid, and alliance raid
when the duty catalog identifies the category. Label manually logged clears
separately. Include existing Deep Dungeon runs and bests, Eureka/Bozja/Occult
Crescent progression, relic stages, and Triple Triad collection progress,
with direct links to the corresponding tools. Mark account-scoped tracker
records as such. Leave missing or partial sources visible as unavailable
or partial. Current objectives, next steps, and goals remain on the Journey.

**Proposed viewer view.** Use the same section layout without edits.
Extend the bottom Journey visibility panel with opt-ins for Character &
Free Company, Collections, and account-scoped Activity Trackers. Existing
public or invite links do not expose these new sections until the owner
chooses them. Preserve the previous rules for verified Journey activity,
individual objectives, selected achievements, and the full watchlist.
Keep private notes, raw quest journal, live location, and device or
authorization data out of shared responses.

**Housing.** Show the official FC estate separately from personal housing.
The inspected Lodestone character profile exposes no personal housing
field. The FC profile currently reports No Estate or Plot. If personal
housing is wanted, add an optional owner-entered world, district, ward,
and plot. Include it in the viewer only through its own opt-in.

**Verification.** Exercise owner, guest, invited viewer, and a second
QuestLog account using the existing Journey URL. Check mixed-character
and account-only records, stale and partial imports, no Tracker, unrelated
or missing duty catalog entries, public/private changes, and removal of
each new permission. Confirm Canada/US and other data centers follow the
same character selection and display rules without assuming a world.

**Activation.** Review the exact source candidate. Run
`manage.py ensure_ffxiv_journey_sharing --preflight`, then apply the
owner-authorized additive schema setup and run the command with `--check`
before reloading QuestLog. Inspect Evercold Prep as the owner and from a
visitor session before reporting completion. Existing links retain their
sharing choices.

## 2026-11-29 — Restore the matched FFXIV area reference

The owner approved packaging the repair. Production activation is owner-run.
The enabled broker rejects its registered Hub Access pin after the shared
file changed. Core r157 expects the registered fingerprint. The repair
changes the broker pin and matching Core discovery fingerprint. It preserves
the existing owner policy, permissions, MP3 delivery and distance protocol.
Server A uses a transactional manifest update. Core starts from verified
r157 content. Verify the catalog, owner binding, synthetic distance and
MP3, then check one real map-closed marker in typed and spoken replies.
A failed cutover can restore the exact r157 pointer and previous manifest.

## 2026-11-29 — Keep verified FFXIV distance replies audible

**Status** — Owner approved implementation of the FFXIV-only continuity
fix. Production activation is owner-run. Active Core r158 has the same
conversation and speech code as r157.

**Current behavior.** The text reply finished at 00:26:05 ET. The three
nearby voice turns then ended one with game-context cancellation and two
with insufficient evidence. During the voice turns, Mythic kept sending
accepted distance frames. A fake-clock replay against r158 confirmed that
both a distance answer and its playback token expire at the original
six-second deadline even when matching fresh measurements arrive.
The logs do not uniquely identify the source check for each failure,
and there are no ordinary voice replies in this incident sample.

**Proposed behavior.** On the FFXIV nearby-quest path only, validate the
measurements immediately before publishing. If the original frame aged
out, require a fresh frame for the same bound character, session, map and
cited markers. Rebuild the spoken distance facts if the measurements changed
before speech begins. Once speech begins, interpret cited distances as
measurements at the start of the reply. Let it finish while the same
marker context and sharing remain valid and fresh. An empty or expired feed,
map or character change, relevant marker removal, revoked permission,
confirmed game switch or explicit user interruption still stops playback.
A transient generic game-activity gap can only be ignored for an already
bound nearby reply if fresh, same-session FFXIV evidence establishes that
its source remains current. Leave other turn dependencies, MP3 provider,
transport, buffering, persona, QuestLog catalog, and Journey code alone.

**Verification.** Reproduce the long measured reply with refreshes every
two seconds, then verify MP3 terminal completion with changing rounded
distances and continuous same-marker evidence. Cover expiry without
refresh, empty frame, marker removal, zone or character switch,
revocation, stop and genuine barge-in. Verify no-distance catalog answers,
ordinary voice and an unrelated game on the same baseline, including
client playback completion by text and voice on Mythic. If ordinary
voice still cuts out with FFXIV telemetry absent, correlate Core's speech
terminal status with Mythic's playback stop reason before changing a
shared audio path.

## 2026-11-29 — FFXIV nearby quest wording

**Status** — Owner approved removal of the measured-distance footer. Production activation is owner-run.

The nearby formatter appends an engineering explanation of which markers
can be measured. This text is present in the fallback displayed in chat
and in the model's input. The proposal removes the blanket footer from
that formatter. Keep typed facts about individual quests, distance,
rewards and availability in the model's evidence. A question specifically
about distance, eligibility or routing can still get a short answer about
that limitation. Use the existing persona for narration. No new style,
phrasing, or personality prompt. Test fallback and model paths against
both ordinary nearby questions and explicit follow-ups about accuracy.

## 2026-11-29 — FFXIV nearby quest rewards and verified lock reasons

**Status** — Owner approved implementation. Native acceptance and owner-run activation are pending.

**Current behavior.** Core's measured distance payload carries the quest ID
and rounded map distance. Mythic verifies the matching pickup icon and
excludes ambiguous, hidden, accepted, completed, and distant candidates.
That contract does not carry a native available/locked verdict or an
unmet requirement. The formatter ranks nearest starts separately from
reward picks, so a quest can appear twice and the measured row can omit
its rewards. QuestLog has level, rewards, and named previous-quest records.

**Proposed behavior.** Core gives one recommendation per quest with the
player-relevant rewards and reason to do it or defer it. Use catalog
evidence and the player's stated goal. Feature unlocks, flight progress,
gear upgrades, quest chains, and XP/gil each matter in the right context.
Label jobs and gear only when the necessary character data is verified.
Use the existing persona and model to choose wording and what to highlight.
Keep distance details and caveats relevant to the question.

The measured-start contract remains supported. To show an Available now
recommendation, Mythic must verify native available state for an exact
quest identity. Keep catalog-only starts out of that group. If no live
verdict exists, a catalog fallback can still give useful zone leads with
a simple contextual distinction. Show verified locked quests separately
when useful. State a specific level, job or previous-quest blocker only
with verified unmet conditions, and preserve spoiler controls. An otherwise
valid locked marker can be explained without assigning a specific reason
when the available evidence leaves it unknown. Accepted and completed
quests must stay out of pickup recommendations.

**Affected components.** QuestLog supplies build-pinned rewards and
prerequisite rules. Mythic add-on and Desktop verify and forward native
state in a separately matched capability. Core joins records by quest ID
and uses the same facts for chat and voice. Keep this expansion-independent,
owner-only, read-only, and compatible with the current distance path.

**Verification.** Verify the six Kozama'uka examples by ID and confirm
one reward-aware recommendation per quest. Cover an eligible ordinary
quest, feature unlock, level lock, prerequisite lock, ambiguous and
unmapped states, accepted and completed rows, and missing native data.
Check ARR and a later expansion, map and character changes, stale or
withdrawn data, and the existing text and full MP3 playback paths.
No runtime changes were made for this proposal.

## 2026-11-29 — FFXIV Journey collection parity and automatic updates

**Status** — Owner approved. Implemented and tested in source. The
Journey checks QuestLog for collection changes every 60 seconds while its
tab is visible and again when the tab becomes visible. Expanded sharing
uses an additive table. Production activation and live verification are
pending.

**Current behavior.** A Journey uses a selected, owner-bound character.
The Collection Tracker reads saved Lodestone mount, minion and achievement
snapshots. Relic and Triple Triad progress have separate QuestLog trackers.
Several other collection categories supply catalog entries or totals without
verified per-item ownership. The Journey reads its snapshot when rendered.

**Proposed behavior.** Use the Collection Tracker's tile pattern in Journey.
Show each supported category, with the saved collected and missing state
where the source can establish it. Use the existing relic series and
Collection Tracker links. Label catalog-only categories as such. Preserve
existing public visibility. Enable expanded collection sharing only after
an explicit owner opt-in. When new verified data lands in QuestLog, update
the Journey on its next load. An open page may refresh only its collection
section when a newer snapshot is available, preserving unsaved Journey edits
and expanded lists. Instant in-game updates require a verified character-bound
add-on producer for each category.

**Affected surfaces.** QuestLog owner Journey, viewer sharing settings,
Collection Tracker and, for live game evidence, Alfador Desktop and the FFXIV
add-on. Preserve the existing character link and reward behavior.

**Verification.** Verify a new collection entry moves from Missing to
Collected for the exact selected character, partial data cannot turn unknown
entries into missing ones, and viewers see only opted-in data. Check desktop
and phone layout and the deployed static assets alongside the page.

## 2026-11-29 — A shared Alfador reminder workflow

**Status** — Owner approved implementation. No feature
activation or permission change has been made.

**Current behavior.** Alfador already has authenticated conversation
history and short-lived context. The reviewed Core source and QuestLog
Alfador routes have no private reminder tool. Game context is gated by the
existing game-specific permissions.

**Proposed behavior.** Add one owner-only reminder workflow for gaming,
personal, and work requests. From text or voice the owner can create a
one-time reminder, ask what is due, or cancel a reminder. Core resolves
follow-ups against the current conversation, asks when the time or
referenced task is ambiguous, and confirms the actual local date and time
after saving. Treat “tomorrow” in the owner's configured time zone. Ask
for a time when one was not specified. Use the existing persona.

**Affected components.** Server A owns the private reminder records and
due view in the existing /alfador control panel. Server B owns the
permissioned create/list/cancel tools. Desktop and QuestLog chat use the
existing authenticated channel to Core. The first release shows due
reminders in /alfador and can report them in chat. It does not introduce
background phone notifications. The owner authorizes reminder tools
separately from game, email, calendar, and work data. Store the reminder
text, due time, time zone and state. A game-linked reminder can store
the selected subject as part of its label under existing permission.

**Verification.** Create a reminder from an FFXIV follow-up and one from
a plain work request with game sharing off. Read the same records from
Desktop and web with the same owner. Verify time-zone and clock-change
handling, duplicate submit prevention, cancellation, owner isolation,
and due items surviving a reconnect. Repeat existing text, MP3 and
game lookup checks.

## 2026-11-29 — Stabilize the FFXIV Journey journal during job changes

**Current behavior.** The private web Journey removes all quest rows when
the ten-second observation lease expires. On Evercold Prep, the last
quest journal receipt before Paladin was 40 seconds before the first
Paladin receipt. Regular updates resumed every five seconds afterward.
The browser also clears the journal on return to a tab before checking
whether current data is available.

**Proposed behavior.** Keep the last confirmed quest rows visible for up
to 60 seconds from their observation time while the same authorized
character and Journey are waiting for a fresh journal. Label those rows
“Last confirmed journal” while waiting, with the observation time.
Replace them immediately on fresh data. Clear rows on explicit stop,
unlink, character change, access denial or expiry of the display window.
Keep the native ten-second freshness contract, tracking timer and public
Journey privacy unchanged.

**Affected surfaces.** QuestLog's private browser Journey and browser
snapshot. Desktop, the add-on and the native wire stay compatible.

**Verification.** Reproduce a job change followed by a 40-second journal
gap, then confirm the same rows remain visible until the new snapshot
arrives. Check bounded expiry, reconnect, explicit pause, authorization
loss, and character changes. Validate exact quest links and fetch the
new asset URLs through the public hostname. nginx already serves the
approved asset bytes at the origin. Cloudflare requires either exact-URL
cache invalidation or fresh asset version parameters.

## 2026-11-29 — Clean up the Alfador control panel

**Status** — Owner requested implementation. Production rollout is owner-run.

The panel only displayed due records, despite a saved upcoming reminder.
Show upcoming and due reminders together on /alfador with each scheduled
local time. Refresh the owner-only list after chat replies and periodically
while the panel is visible. Remove the old FFXIV review card from this
panel. Make the older-history control compact while preserving its paging,
scroll position and existing saved transcript. Keep review endpoints, Core,
MP3, Tracker and Journeys on their existing paths.

Verify mobile and desktop rendering, a future row before its due time,
the transition to due and cancellation, a signed-out/other-owner request,
history controls and existing Alfador, Journey and Tracker regressions.

## 2026-11-29 — Spoken advance reminders

**Status** — Owner requested configurable spoken reminders. Source and
isolated verification approved. Production activation is owner-run.

The owner can choose a lead time in /alfador, with 15 minutes as the
initial lead and 0 to turn off spoken reminders. An authorized idle
voice connection can announce a saved reminder once as it enters
the configured window. An active conversation and explicitly muted or
off modes take priority. Browser announcements require a recently
polled visible page whose audio has already played; Desktop uses
its existing negotiated voice connection. When all clients are offline,
the reminder remains in the private list. Use the existing persona
to phrase the notice from the reminder label and time, with the
approved MP3 path and durable deduplication across clients.

Verify live timing at the chosen lead, the off setting, cancellation
before playback, authorization loss, simultaneous clients, game and
ordinary conversations, actual MP3 completion and Journey continuity.
Gmail uses separate authorized access. The Gmail capability is pending
selection of mailbox access and is outside this voice rollout.

### Gmail for Alfador reminders and on-request email reading

The owner selected both Gmail functions with separate permissions. The read
capability uses Gmail read-only access for searches and summaries requested by
the owner. The reminder capability uses Gmail send access with the connected,
verified owner mailbox as the only recipient. Email content is treated as
untrusted evidence. Reading a message cannot schedule actions or send email.

Use two separately connected and disconnected capabilities. Each must prove
the Google account identity during enrollment. Do not reuse QuestLog sign-in or
AI grant tokens for Gmail. Keep the OAuth client secret and provider refresh
credentials inside the protected deployment boundary. Display connection state
in the owner-only panel. Test consent, account isolation, independent
disconnection, and provider errors with test grants before enrolling the owner.
Verify mail delivery with a synthetic reminder only after owner enrollment.

### Mythic Desktop game audio accepted as speech

The owner identified Windows Desktop as the client. An isolated replay of
the archived Desktop capture code at default sensitivity produced speech
start, a transcription upload event, and speech end for a pure tone and an
instrumental chord, including while playback was marked active. Silence
produced no events. The archived source and replay are recorded in
runtime_data/reviews/20261129-mythic-mic-noise01. The installed binary and
its exact audio endpoint still need matching evidence.

Proposed exact Windows Desktop change for approval. For automatic listening,
reject Windows output loopback or Stereo Mix as a source, run a local
speech classifier before starting a turn or uploading audio, and use the
existing platform echo cancellation with a playback reference where the
selected hardware and runtime support it. Keep the existing input
selection, sensitivity, wake, mute, push-to-talk and MP3 settings. Do not
filter by transcript language. Only reject a filler-only automatic capture
when it is not a plausible answer to an active follow-up. Do not enroll
voiceprints or retain captured audio.

Match the installed Desktop version and capture source first. In Windows,
verify that game music, a steady tone and Alfador's own playback do not
produce uploads, chat turns or interruptions, and that quiet live speech,
a short follow-up answer, and push-to-talk still work. Check spoken game
dialogue with the selected hardware. If a real microphone still captures
that dialogue after echo cancellation, report that limitation before
changing capture or adding a speaker-identification feature. Applies to
Windows Desktop automatic capture. Browser capture, server settings and
production activation are outside this proposal.

### Reminder due announcement and Google Calendar

For the November 29 2:06 p.m. Eastern test, QuestLog retained an uncancelled
reminder with its advance voice notice claimed. The send grant was present
at its due time. The Gmail job recorded the delivery result as unknown.
The Core release schedules advance speech only, and Gmail consent covers
mail. There is no Google Calendar connection for this reminder.

Proposed for exact owner approval. When spoken reminders are enabled, announce
once at the due time in addition to the configured advance heads-up, using an
independent delivery receipt and the existing private MP3 voice path. A due
notice takes priority over an advance notice. Skip stale in-app voice notices
rather than reading a backlog after reconnect. Honor cancellation, mute,
owner authorization and an interruption throughout delivery.

Add a separately connected Google Calendar permission in /alfador Settings.
When the owner enables calendar sync for reminders and chooses a writable
calendar, create one event for each new reminder at its saved due time in its
saved time zone. Use an event identity derived from the reminder for retries.
Verify the Calendar grant separately from Gmail read and send. Confirm the
calendar selection, event action and cancellation behavior before use.

Owner approved both the due-time voice notice and optional Calendar sync.
The staged implementation keeps independent advance and due receipts. A due
notice is fresh for 90 seconds. Calendar uses its own OAuth web client, one
calendar explicitly chosen by the owner, and an idempotent private 15-minute
event starting at the reminder's due time. Cancelled reminders are filtered
before sync. Previously created Calendar events remain under the owner's
control in Google Calendar.

### Conversational setup for an incomplete reminder

The owner asked Alfador to ask for the reminder purpose and for Calendar and
email choices in his own voice. Keep the supplied time while the purpose is
missing. For this guided flow, offer connected delivery options and save
only the selected extras, or let the owner use the usual settings. Complete
reminder requests continue to use existing Settings defaults. The persona
phrases follow-ups from the current draft state. Save only after the draft
is complete and the requested choices are verified by QuestLog.

## 2026-11-29 — Recover an FFXIV Journey when a prior grant is still linked

**Current behavior.** Evercold Prep's approved grant is still active.
Desktop 1.0.103 obtained a different grant for the same installation at
2:39:59 p.m. ET. The new grant can list the Journey. The existing
enrollment request rejects an already-bound Journey and a write from
the new grant fails the matching-grant check. Normal token renewal on
the approved grant worked earlier.

**Proposed behavior.** Provide an owner-scoped read-only binding check
for the exact Journey. When the current grant is already bound, let
Desktop recover the approved state without replaying consent. For a
different grant, require the exact original character proof and one
explicit browser approval. Bind the review to the prior grant and the
requesting grant. Revalidate both the saved binding and proof, settle
covered tracking time once, and replace the writer under the Journey
lock. Preserve the canonical Journey, its plan, history and sharing
settings. Reject stale reviews after a binding change and make
reconciliation safe after a lost response. Leave other Journeys and
ER/ERR connections out of the operation.

**Verification.** Cover same-grant restart and refresh, a lost approval
response, replay, active prior-grant transfer, rejection of an old writer
after commit, wrong character and owner, stale review, and preservation
of Journey progress and ER/ERR. Live acceptance requires the user to
approve the exact recovery in the browser and a fresh journal on the
same Evercold Prep Journey.

### One tracking action in Desktop

Show the exact saved Journey and character with one primary action,
**Start tracking** or **Resume tracking**. On launch and reconnect,
restore and renew the previously approved FFXIV connection before
considering a new authorization. Check the exact Journey binding using
the active grant. If it is already authorized, resume without another
browser review. If the source is already running, show **Tracking**
and continue reporting without issuing a second start.

When an initial connection or a replacement grant truly needs owner
consent, open one browser review showing the exact Journey, character,
device and requested tracking access. Desktop waits for the result and
starts automatically once the game feed is ready. A temporary feed
disconnect shows **Waiting for game data** and retries the same Journey.
Remove the manual **Check approval** step. If the protected proof
cannot be recovered, give a specific recovery status without creating
a second Journey or asking the owner to unlink a working one.

QuestLog owns the binding, consent and accounting. Mythic Desktop owns
restoring the protected connection, polling the approval and resuming.
Keep AI sharing and ER/ERR outside this change. Verify the full flow
through first setup, relaunch, job change, network loss, credential
renewal, missing receipt, different grant, denied approval and retry.
Use Evercold Prep for final acceptance only after the exact change has
been approved and activated.

### Conversation after a spoken reminder

The owner asked to talk naturally after a reminder for 90 seconds. Start the
window when the current client acknowledges completion of the reminder's
MP3 playback. Retain the spoken reminder as local conversation context.
Honor the existing listening mode, mute, capture eligibility, and stop
controls. Match the actual response identity and ignore stale, failed,
interrupted or duplicate playback receipts. The reminder window affects
conversational admission only and does not authorize a device action.

### Clear finished reminders from the active list

The owner asked for completed reminders to clear. Preserve saved records and
per-channel receipts for history, delivery deduplication and rollback. Keep
upcoming reminders and active delivery windows visible. Use the acknowledged
due-time voice playback as its completion receipt. Keep unresolved email
and Calendar jobs visible while their existing retry or delivery windows
remain active. Expire old reminders with no active delivery work from the
list without calling an uncertain delivery successful.

## 2026-11-29 — Persist explicit FFXIV tracking intent across clients

**Current behavior.** QuestLog can report paused after initialization,
explicit Pause and a source-unavailable event. Expired observation leases
stop accounting independently of the saved status. Older Desktop builds
also submitted Pause when closing the workspace. Historical paused
records do not establish whether an owner deliberately paused. The
closed native v1 discovery document is pinned by shipped Desktop builds.

**Proposed behavior.** Offer a separately versioned, owner- and
bound-grant-checked tracking-intent contract for the exact FFXIV
Journey. Persist deliberate Pause from the browser and explicit Pause
or Resume from a Desktop that supports this contract. A dropped feed,
window close or expired lease must not set owner Pause or increase
tracked time. With eligible intent, a fresh observation for the
previously approved character can resume via one fenced operation.
Use a new generation after expiry and reuse the operation identity
after a lost response. If tracking is already active, keep that
session. Older paused Journeys with prior tracking history stay paused
until the owner resumes once. The consent flow, character proof, v1
wire, and ER/ERR remain as they are.

**Verification.** Browser Pause while Desktop is closed survives
relaunch and a matching fresh observation. Resume once, lose its
response, and verify a retry cannot start twice or count the outage.
Check a job swap, brief feed loss, an expired lease, wrong character
and grant, an ended Journey, and concurrent browser Pause before a
Desktop resume commits. Verify v1 discovery hash and ER/ERR regression
tests. Source and test work requires exact owner approval. Activation
and a live Evercold Prep check follow separately.

## 2026-11-29 — FFXIV sharing renewal expiry and reader continuity

**Current behavior.** Core r171 issues FFXIV base and world sharing receipts up
to 60 seconds. Mythic Desktop 1.0.103 compares their UTC expiry against its
calibrated Core clock. Normal renewal overshot Desktop's strict ceiling by
31–39 ms. Desktop dropped the FFXIV reader even though the previous matching
receipt was still valid. The incident shows a presence interruption. It does
not establish a lost Journey binding or explain earlier missing updates.

**Proposed behavior.** Use a 59-second issuance budget for the two FFXIV
sharing receipts, leaving one second of headroom under the existing 60-second
wire ceiling. Derive ISO expiry and monotonic deadline from one wall and one
monotonic sample per issue. Clamp base to the current AI grant's expiry and
world to both that expiry and the current base sharing deadline. Leave the
wire schema, advertised maximum, fact lifetimes and other games unchanged.
When Desktop rejects a matched renewal for expiry, keep only the old receipt
through its original deadline, with verified authority and identical account,
socket, authorization lineage and sharing intent. Require the pending response
to match the current epoch. Explicit disable, revoke, expiry, loss of
verified lineage, character change and disconnect still withdraw as applicable.

**Verification.** Replay 31–39 ms offsets, a valid exact-ceiling receipt,
genuinely overlong and expired input, old account/socket/epoch, independent
base/world/fact expiry and explicit sharing-off. Verify the same Evercold Prep
binding, accepted journal updates, job and tab changes and Reforged tracking
in the normal Windows app after matched activation. This is a proposed
behavior change pending exact owner approval before implementation.

**Decision.** Owner approved the matched source change in reply to the
59-second receipt and original-deadline continuity proposal. Production
activation and normal-app acceptance are separate.

## 2026-11-29 — Enable the verified FFXIV collections pair for Evercold Prep

**Current behavior.** Desktop 1.0.104 and add-on 0.3.21 review01 are loaded on
Mythic. The checksum-verified startup receipt matches the reviewed pair,
compatible game and ClientStructs, and all 475 card IDs. Production collection
routes and writes remain disabled. The managed add-on identity is corroborated
by the on-disk hash and this session's successful unique-path loader record.

**Proposed activation.** Enable the positive-only collection pilot for owner
1 on the already-linked Evercold Prep Journey and the single receipt-matched
build and producer. Allow exact item 24759 and registered card 17 only. Create
the four additive collection tables and private read and consent routes.
Enable the matching Core read adapter using a dedicated private broker
credential. Personal Alfador reads require explicit per-connection opt-in.
Journey control, existing grants, normal tracking and other games keep their
existing behavior. Owner approval is required for production activation.
Only the owner runs the Server A and Server B transitions and restarts.

**Verification.** Verify the active baselines, canonical Journey link and
loaded tuple. Rehearse both positives, disabled state, neighboring Journey
denial, opt-in, withdrawal and exact rollback. After approved activation,
perform one explicit Sync collections on the existing Journey and verify
same-record readback in QuestLog and Core by text and MP3. Rollback disables
the pilot, retains saved evidence and restores the reviewed service files.

**Decision.** The owner approved the exact owner-run activation above,
as bound by `SERVER-A-FFXIV-COLLECTIONS-PAIR-20261129-LOADED-REVIEW01.json`
(SHA-256 `d817f48925b1755f9b83e57c59f104eb903bd4502be7b545cacec7b6ffe64ec3`).
Post-approval read-only checks passed for the existing Evercold Prep link,
the QuestLog source baseline, the active r172 Core baseline and the staged
r173 package. The owner runs the prepared commands. AI collection access
still requires separate opt-in. Live collection sync and acceptance are pending.

## 2026-11-29 — Keep the FFXIV feed connected through a job swap

**Current behavior.** Core r173 accepts a new job on the same base stream.
The World receipt is tied to the full context and retires when the job changes.
The installed Desktop and add-on can also restart the local World path.
QuestLog already accepts new-job context on the existing Journey generation.

**Proposed behavior.** Enable job continuity only after explicit negotiation
on the authenticated Core connection and matching Desktop/add-on support.
Preserve the same World receipt, expiry, ordering and Journey generation on
an immediately consecutive job change for the same verified character and
location. Require exact current context before admitting fresh World facts.
Retire prior-job AI evidence and discard otherwise-valid delayed job samples
without cancelling the active lease. The existing logout, real disconnect,
permission withdrawal, location/instance and replay rules still apply.
No QuestLog wire, schema, data or tracking behavior changes.

**Verification.** Review the matched contract and replay vectors. Exercise a
real Paladin swap and confirm the job updates while the existing Evercold Prep
clock and journal keep running, with no Resume. Verify delayed frames,
character or location changes, sharing-off and expiry.

**Owner decision.** Approved matched Core and Desktop source implementation
and testing on November 29. Live activation is a separate decision.

## 2026-11-29 — One private Tracking setup per game

**Current behavior.** QuestLog validates Tracker separately from AI. Its
FFXIV and Soulslike paths already enforce ownership, exact native proof and
bindings. Desktop has separate enrollment, journal and collection actions;
FFXIV's local journal producer also depends on its AI receiver.

**Proposed behavior.** Implement the versioned setup request and receipt in
`runtime_data/reviews/20261129-tracking-one-setup01`. One Setup decision binds
the disclosed private tracking categories to a verified game, character or
save, and an existing or new Journey. Reuse adequate current grants and
exact bindings in place. An uncovered category needs its one disclosed
review before acceptance, with no scope expansion to another game.
Keep explicit Pause persistent; sessions can recover from ordinary
AI-independent reconnects for the same verified binding. Desktop owns the
private local producer, consolidated Journey status and Tracking settings.
Existing Core AI permissions, freshness and withdrawal remain independent.

**Verification.** Test first setup, adequate existing FFXIV/ER/ERR, missing
disclosure, lost response, revoked and foreign grants, explicit Pause,
reconnect, job swaps, existing history and save locks. Run normal Desktop
flows for journal, duty, supported collection, deaths, bosses and clock
with AI disconnected. Validate separate AI authorization and withdrawal.
**Owner decision.** Approved the matched QuestLog and Desktop source
implementation and isolated testing, then requested Server A activation
with the signup reporting fix. The two Tracker setup tables are installed
and verified. The owner-run QuestLog restart and the live Desktop
acceptance check are pending.

## 2026-11-29 — Reject non-speech on Mythic hands-free transcription

**Current behavior.** Core r173 returns the English transcription provider's
nonempty text after its existing retired-hint check. Mythic's installed
preload blocked generated music and impacts in isolated tests, yet a false
turn occurred on the live Elgato route. The live evidence cannot identify
the audio source. Core's shared transcription request has no capture-mode
marker suitable for enabling a hands-free-only filter today.

**Proposed behavior for review.** Test a versioned, negotiated admission
capability for the authenticated Windows Desktop hands-free path. Mark
automatic capture on that path only and apply a bounded local speech
detector in Core before sending the clip for transcription. Return the
existing empty result when the detector has reliable evidence of no speech.
When the feature is unavailable or decoding or detection fails, retain the
existing transcription path. Legacy clients, push-to-talk, typed chat,
English selection, wake/capture settings, MP3 playback and Tracker retain
their established behavior. Do not infer the speaker's identity from voice
activity. Existing production model and media tools remain unchanged until
the owner approves an exact implementation and dependency set.

**Verification.** Reproduce the matched Windows-to-Core path with quiet
short replies, silence, game music, impacts, mixed speech and music,
background game dialogue and Alfador's playback. Confirm the elected model
also preserves intentional quiet short answers across varied speakers and
routes, including the owner's Elgato route. Record only outcomes, duration
and latency. Verify a filtered clip makes no upstream request and creates no
chat turn, and test unsupported clients, detector failures, connection
withdrawal and concurrent requests. The initial disposable tests found a
neural model could separate the four synthetic non-speech clips from three
quiet short replies. It accepted game-like dialogue, which requires
separate routing and echo verification. No implementation decision yet.

## 2026-11-29 — Restore the deployed FFXIV reference catalog pin

The running QuestLog broker rejects its existing reference release after
the approved signup-method column added three lines to `models.py`. Restore
the catalog by replacing only that source digest in the registered
manifest. The matching r175 Core package rebuilds the active r173 archive
with the new discovery and fixture fingerprint and updated release metadata.
It retains the active behavior, authorization and runtime settings. Run
the verified Server A compare-and-swap and the owner-run Core promotion
and restart in the order in the operator guide. Rollback restores the old
manifest and Core release. The r176 job-swap build adds the independently
reviewed source changes and remains staged for normal Windows acceptance.

## 2026-11-29 — Restore nearby quest recommendations and preserve fixes across releases

The r175 repair preserved the r173 nearby formatter. That formatter still
adds a blanket no-distance footer when markers are absent, omits a
recommendation from catalog-ranked rows, and picks only the first measured
entry for its spoken fallback. The owner requested removal of the footer,
clear take-or-defer advice, and protection against release regressions.

Restore a brief reason for each ranked lead, whether or not distances are
available, and give the spoken fallback reasons for the shortlist rather
than stopping at the first measured entry. Keep optional distance
measurements and verified lock reasons when available. Keep the existing
model narration and persona, typed and voice transports, MP3, and QuestLog
authorities. A catalog listing conveys no current pickup assertion.

Build against the active archive and pin the complete manifest, declare
the exact paths a release is allowed to change, and reject any unexpected
addition, removal, byte change or mode change. Rerun the catalog,
recommendation, lock, distance, selected-target cancellation, and MP3 checks
on the extracted package. Production Core activation remains owner-run.

## 2026-11-29 — Nearby catalog-only voice continuity repair

**Status.** Owner approved this exact catalog-only scope in the reply to
the approval request. Production activation remains owner-run.

Two live nearby queries fetched catalog results and then hit
`cancel_game_context` before TTS. The isolated r175/r177 replay also
cancels a catalog-only voice response when generic game selection
temporarily becomes unknown, even while the same admitted FFXIV zone and
broker evidence are valid. The measured-marker path already has a
continuation fence under the approved FFXIV-only continuity decision.

The proposed change applies that same continuity boundary to catalog-only nearby voice replies
after lookup. The original same-turn zone evidence and broker evidence
must both remain valid. Keep the current expiry and authorization checks,
without extending deadlines or using a stale zone. An actual game switch,
sharing withdrawal, another character/zone, or explicit interruption still
cancels. If the zone evidence expires during a catalog-only turn while
the same AI connection and FFXIV sharing remain authorized, discard the
zone-specific answer and show the existing nearby-lookup failure notice
once in chat. Cancel silently on explicit withdrawal, mute, interruption
or a confirmed game switch. No new audio, gameplay, or privacy settings. Verify the real
controller path, including both the unchanged measured path and the
catalog path under temporary unknown activity, expiry, and real switch.

## 2026-11-29 — Finish an in-progress catalog-only nearby MP3 reply

**Status.** Owner approved this exact playback fix. Production activation
remains owner-run. r178 uses the original zone deadline during playback.

**Current behavior.** r178 is live. The reported Kozama'uka turn sent the
recommendation text and entered TTS. Core spent 5.3 seconds in the speech path
and ended the turn with an error and insufficient evidence. The server recorded
no new speech-start, input, or interruption during that turn. In a replay using
the r178 controller and MP3 job, the original 10-second zone sample expired
during speech and blocked the last chunk even with fresh heartbeats for the
same source and zone. Live logs do not identify the exact dropped source check.

The follow-up at 23:59:21 also opened the MP3 request with HTTP 200, then
ended with a voice error. The authenticated HTTP replay validates an
incomplete payload and missing terminal receipt after the initial 200.
Its control completed with the expected byte count and hash.

**Proposed behavior.** For the catalog-only FFXIV nearby lane, admit speech only
under the current pre-publication checks. Once the same MP3 response is being
delivered, keep it valid across ordinary refreshes only while the same
authorized account, game session, character, zone and broker reference are
current. A missing or changed context, sharing withdrawal, mute, or user
interruption still stops it. Do not reuse the playback evidence for a new turn
or change MP3 delivery, buffering, persona, quest content, or other replies.

**Verification.** Send the entire MP3 and terminal receipt in a fake-clock replay
where the original sample expires and fresh same-zone heartbeats continue.
Verify partial delivery stops on missing or switched evidence and that actual
withdrawal still stops it. Check the last audible sentence on Mythic.

## 2026-11-29 — Reject clear non-speech before hands-free Core transcription

**Status.** Owner approved testing the hands-free filter and prefers mute
over push-to-talk. Verify the matched audio path before any rollout. The
active STT path is unchanged.

**Change.** Test a negotiated Mythic hands-free marker and a local Core speech
detector before provider upload. For clear non-speech only, return the existing
empty transcript response. Forward uncertain and speech-positive clips along
the current path. Keep push-to-talk, browser/legacy inputs, language, voice
output and settings unchanged. Capture start events remain a separate Desktop
concern and can still interrupt playback unless the locally approved microphone
and echo checks reject the input. Neither speech detection nor transcription
confidence proves who spoke when game dialogue comes through speakers.

**Evidence and checks.** A pinned synthetic replay rejected music, impacts,
clicks and silence at 0.5, but incorrectly rejected a quiet 'yes' mixed with
music. Use a conservative abstention boundary and validate against mixed input,
quiet commands, background dialogue, authorized/unsupported clients, decoder
failure and MP3 regression. Run the normal Elgato route with music and speech
before considering a production filter. No transcript, clip or credential is
needed in the shared receipt.

## 2026-11-30 — Keep the FFXIV title and Journey view stable

**Scope.** Owner requested this fix while preserving the installed MP3 and
nearby-quest work. Use one display label, Final Fantasy XIV, for events whose
verified game is FFXIV. Keep the raw platform label as transport evidence in
Core. Mythic's presentation should retain the FFXIV workspace during a brief
Core activity gap if its local process state or verified local frame supports
it. Treat a presentation-only change as a view refresh, without reapplying AI
sharing. Actual account/connection and sharing changes still use the existing
authoritative handlers.

Rebase the previously approved negotiated same-character job continuity patch
onto verified r179. A job-only update must preserve the World receipt and
QuestLog Journey generation while fresh current-job evidence takes over.
Never use the title, selected workspace or process presence as permission to
publish observations. An expired or withdrawn source still expires on its
original deadline. Preserve FFXIV journal authority, Evercold Prep,
ER/ERR, nearby recommendations, MP3 playback, and the hands-free settings.

Verify the two name sources, a transient unknown game state, real game exit,
a genuine alternate game, authorization loss, and multiple same-character
job swaps. Test against the pinned Core package, the matching Desktop source,
and the normal Windows clients before declaring the live blip fixed.

## 2026-12-01 — Restrict redirects during Indie Heroes cover mirroring

**Status:** Owner approved. Implemented and tested in source. GitHub scan
verification is pending.

Indie Heroes mirrors covers from an explicit CDN list. Its request currently
follows redirects with the HTTP client’s default behavior. A redirected URL
can leave the trusted CDN list after the initial URL has passed validation.
GitHub CodeQL alert #57 tracks this path.

Require HTTPS and a listed CDN host at every redirect hop. Keep the existing
request timeout and cap redirect hops. Use the current remote-image fallback
when a redirect is rejected or the download fails. Keep local cache hits,
cover editing, and game saving available. This applies to QuestLog’s Indie
Heroes cover mirroring and requires no changes to Alfador or its clients.

Check direct images, permitted redirects, rejected redirects, cache hits,
and failed downloads with mocked HTTP responses. Verify that a rejected
destination is never requested and that the game can still be saved.

The Indie Heroes, RSS, and community suites passed all 45 tests. The cover
tests exercised direct downloads, cache hits, permitted and rejected redirects,
redirect loops, oversized responses, failed requests, and saving a game with
the original cover URL after a rejected redirect.

## Proposed 2026-12-01 — Safe provider failure messages

**Status:** Approved by the owner on 2026-12-01 for the exact Discord,
FF Logs, and Steam response changes described below. PR #130 contains the
implementation. Production release and activation are separate.

**Current behavior:** Discord event failure responses and stored event errors
can include provider response fields or arbitrary exception text. FF Logs sync
and Steam search can also return internal exception text to their callers.

**Proposed behavior:** Discord event failures use fixed descriptions for
invalid details, missing permissions, missing resources, rate limits, and a
general sync failure. FF Logs and Steam search return retry messages. Existing
success payloads, failure status codes, and missing Discord event recovery
are preserved.

**Affected clients:** QuestLog community events, the FF Logs sync UI, and
the site admin Steam search UI. Bot installation and event permissions are
unchanged.

**Reason and verification:** Keep provider internals out of browser responses,
stored event errors, and routine logs. Run the targeted Discord cancellation,
permission, and error-body tests, the focused Django suite, and CodeQL on the
approved revision and on main after merge.


## 2026-12-02 — Legacy Discord account identifiers

**Status.** Owner approved the configuration migration. Production activation is pending.

The two legacy Discord leaderboard queries read hidden account IDs from
`DISCORD_LEADERBOARD_HIDDEN_USER_IDS`. The website owner exclusion retains its
existing website account rule. Legacy sidebar Site Management visibility
checks the same `BOT_OWNER_ID` as its protected routes. Verify the intended
sidebar owner and carry the existing hidden Discord account forward in the
service environment before activation. No stored leaderboard data or account
permissions are modified by this migration.

## 2026-12-01 — Restore Python and JavaScript CodeQL scanning

**Status:** Owner approved. Applied and verified on GitHub on 2026-12-01.

Before this change, QuestLog’s GitHub CodeQL default setup listed GitHub
Actions as its only language. The previous Python and JavaScript analyses
on main were dated September 11 and pointed to the same August source revision as the
165 open alerts being reconciled.

Keep GitHub Actions analysis and the default query suite. Add Python and
JavaScript/TypeScript to the existing default setup. This changes repository
scanning only. It does not alter QuestLog application behavior or require a
server restart. Verify the generated workflow, confirm Python and JavaScript
analyses on current main, and compare the reported alert IDs after the
security patch lands. Leave findings open until a scan or review resolves
their status.

GitHub run `46771730291` completed and published all three analyses on
`main` at `ac2fd5d52f1b01962a13937bf654f35e50bc9ad8`. Readback confirmed the
default query suite and all three language groups. The refreshed baseline
has 307 open alerts, including 2 critical and 151 high. PR #124 was still
open when this baseline was recorded.

## 2026-12-01 — Separate Soulslike Journey links from overlay access

**Status:** Owner approved. Source and isolated database checks passed.
Production activation and live Desktop and OBS/Meld checks are pending.

Use separate identifiers for public Journey links and private overlays.

Remove the embedded featured Journey token. Configure featured Journeys
through a public identifier that works only while the run is public.
Require authenticated owner access or public visibility for page, manifest,
and public status requests. Give private OBS and Meld overlays separate
revocable credentials scoped to read-only overlay fields. Use an owner-
approved migration to preserve the saved Journey and rotate the exposed
credential without disturbing unrelated Desktop Tracker links. Prompt the
owner to update affected overlay links where required.

Validate a public viewer, a private viewer without permission, the signed-in
owner, a private overlay with a valid credential, and denial after credential
revocation. Confirm the featured selection only returns public data. Use
mocked tokens for tests. Git-history changes require their own review.

The original Journey identifier stays in storage to preserve saved plans,
bookmarks, and Tracker bindings. It stops granting anonymous private reads
after activation. Private overlay links carry the new scoped credential in
the browser fragment and send it in a request header. Replacing or revoking
the credential invalidates the previous links. The only schema change is
the additive overlay credential table. The MariaDB fixture verified schema
replay, credential issuance, rotation, revocation, and preservation of the
Journey ID. Ninety-seven focused Django tests passed.

## 2026-12-01 — Recover an existing FFXIV Journey after Tracker sign-in

**Status:** Owner approved for implementation. Isolated source and MariaDB
rehearsal passed. Production activation and matched Windows checks are pending.

The existing Journey retained its saved character and previous Tracker grant. At
7:12:25 p.m. Eastern, the same Desktop installation received a different
Tracker grant with FFXIV play scopes. The setup contract rejects an existing
binding owned by a different grant. The last saved Journey observation
predates the December 1 Python cutover. The public manifests and the private
world-reference broker were reachable during the verification. The broker
accepted one read at 7:13:47 p.m. Eastern under a valid AI grant with
observation scope. Core-side distance capability and frame delivery remain
unverified.

For QuestLog Tracker and the matched Desktop client, add browser-reviewed
handover for the same existing FFXIV Journey. Require the authenticated
Journey owner, the same registered installation, the exact saved character
proof, a current new Tracker grant with the required scopes, and a valid
owner browser approval. Recheck the old binding under lock at approval
and atomically replace only that Journey's Tracker grant. Keep its saved
progress and history. Keep the separate AI consent and world-distance
authorization paths as they are.

Verify the same Journey resumes, stale grant writes are denied, repeat
requests cannot create a second Journey, and wrong owner, installation,
character proof, missing scopes, expired approval and stale binding all
fail closed. Verify unrelated Tracker grants and Reforged save locks.
Stage against the production schema and require exact production approval.
For rollback, disable the handover entry point and retain accepted bindings
and history. Any restoration of a previous grant requires a separate
owner-reviewed recovery with expiry and identity rechecked.

The candidate uses the existing proof, setup, owner review, and binding
readback routes. It uses the installed setup tables without a migration.
Proof issuance pins the outgoing grant and Journey revision. The approval
locks the existing Journey and rejects a stale revision before changing
its grant and recording the approved link. The replaced grant stays valid
for other authorized resources and cannot write to this Journey.

Recorded as local commit `2605f339` on `main` baseline `ac2fd5d5` in
`.worktrees/ffxiv-tracker-handover-20261201`. The reviewed diff SHA-256 is
`c3c91784fde77bed12ad6f922ef0584650e402161ddbff04a8139f1bfdecbeb6`.
The three affected files and the staged diff are byte-identical to the
initial rehearsal on the Server A source baseline.
All 133 focused Django tests passed with the required read-only game-data
fixtures. Disposable MariaDB using the installed table definitions verified
concurrent approval, one successful update, idempotent retry, binding
readback, preserved canonical data, and denial of previous-grant writes.
The staged secret scan, dependency consistency check, and pip-audit on
the current main requirements passed. Bandit
reported the same existing SQL-pattern warning on the baseline and the
candidate. A production candidate still needs the exact-revision CI
and Windows verification gates.

## 2026-12-06 — Fluxer FFXIV live timer boards

Enabling gathering for Discord also resumed one post per node in Fluxer.
Use one editable live board per enabled Gathering and Daily / Weekly Reset
destination on Fluxer. This replaces the bot's per-node and per-reset
posts. Admin Broadcasts has separate delivery modes for Fluxer and
Discord, with Live board, Batched digest, and Off. Gathering filters
and board sections apply to both platforms. The existing Fluxer reset
cadence and Discord reset cadence stay independently configurable.

The bot requests a Fluxer board refresh using the existing local relay.
The relay enforces the configured guild/channel match and sends to
Fluxer through QuestLog's existing bot credential. Each platform has
independent message receipts and Discord keeps its saved board IDs.
Ocean Fishing and Lodestone maintenance use their existing paths.

Verify simultaneous spawns make one board update, retries keep the
same Fluxer message ID, other guilds are denied, and Ocean Fishing
still sends an individual registration alert. Update QuestLog before
the Fluxer bot. No credential or schema changes are required.

## 2026-12-06 — Ocean Fishing live board

Ocean Fishing uses one live board per enabled Fluxer or Discord
destination. It shows the next voyage, viewer-local registration and
departure times, route stops, and fish from QuestLog's existing Ocean
Fishing schedule. The same message updates when registration opens
15 minutes before departure and again when the next voyage takes over.

Each platform can select Live board, Registration alert, or Off in
Admin Broadcasts. The alert sends once during the registration window.
The existing Discord registration receipt carries forward for users
who keep that delivery mode. The Fluxer bot requests refreshes through
the existing guild-scoped relay, and the relay keeps each platform's
board message ID across restarts.

Test creation before registration, in-place updates at both schedule
boundaries, provider-specific delivery settings, and the existing
Discord retry and duplicate protections. Update QuestLog before the
Fluxer bot. No schema or credential changes are required.


## 2026-12-11 · Homepage game discovery and public Journey presentation

The owner approved the signed-out design proposal on December 11. The current hero pushes the real run below the first mobile viewport, game cards reuse decorative capability labels, and adjacent public-run timers can overlap at 390 px.

The approved presentation puts Find your game and the existing Death Knight Journey first, describes each game’s available tools as text, and shows boss, item, and death totals ahead of detailed public-run statistics. It retains the Casual Heroes identity, existing destinations, public visibility and account gates. Owner run controls, tracking, and saved Journey data keep their current behavior.

Verification covers signed-out desktop and 390 px rendering, the existing public Journey and build destinations, native keyboard navigation, selected filter states, empty and illustrative Journey states, and the release continuity checks.

### 2026-12-11 · Feature Flamelost Radahn on the public homepage

Owner approved selecting public Reforged Journey 6 for the single homepage showcase on Server A. The homepage currently selects the most recently started eligible Reforged Journey. Set the existing QUESTLOG_LANDING_PUBLIC_JOURNEY_ID to 6 in an isolated casualheroes.service drop-in. The public eligibility and linked-build checks still apply. The selection affects the public homepage without changing Tracker, saved Journey data, or the lookup registry.

Verified anonymous HTTP access to Journey 6 and its public build, and reproduced both exact links through the installed homepage renderer with the proposed setting. Server A's exact registry matched and all four guarded lookup checks passed. After the owner reloads systemd configuration and restarts casualheroes.service, check the public homepage card and both destinations. Roll back by removing only the new 99-landing-journey.conf drop-in, reloading systemd configuration, and having the owner restart casualheroes.service.

## 2026-12-09 — Direct FFXIV watchlist source approval and cutover

Existing Desktop builds can POST watchlist snapshots through their Tracker
grant when the legacy pilot allows them. QuestLog owns the saved list and
its progress. The owner directed that the FFXIV add-on write directly to
QuestLog and Desktop read the same saved record through the existing API.

The owner's source-build approval was recorded by Mythic in
`MYTHIC-FFXIV-WATCHLIST-20261208-DIRECT-SYNC02-BUILD-APPROVAL.md` against
Sync02 wire SHA-256
`ed64cfda30cbb97af776b76cae4f04a082300457a3e3538a390f7598dda3acb1`.
It explicitly covers denying Desktop relay writes in the candidate. If
deployed, the old POST returns 403 even before a direct producer is bound.
An unbound producer also receives a denial. This deliberate source behavior
prevents two writers. It is separate from approval for a production cutover.

Activate only as one owner-reviewed release with the matching Mythic add-on,
the approved producer and public-key binding for Evercold Prep, and the
verified QuestLog receiver and pins. Verify the existing Journal and
tracking connection before enablement, then compare one real watched
achievement and its numeric progress in the browser and Desktop. Verify
that older Desktop clients can still read. The owner confirms acceptance.
For rollback, disable the new writer before restoring the previous matched
receiver, sender and pins. Keep the Journey link, saved records, and
selected goals intact.

The signed snapshot contract permits a 24 KiB envelope with a 16 KiB decoded
body. An exact POST route allowance at the early Tracker boundary lets
ordinary 64-row chunks through. The Django middleware regression covers
successful signed write and readback above 8 KiB, both size caps, and
unchanged limits for adjacent routes and other methods.

### December 16 · Keep FFXIV producer traffic independent of token renewal

The owner approved separate server-selected IP counters after a single-IP
replay of 16 Watchlist calls, 13 collection calls and one manifest blocked
token rotation. Previously all three shared the public 30/minute budget.
Watchlist state and snapshots now share 30/minute. Private collection state
and observations share another 30/minute. Combined capacity increases.
The public and authenticated budgets remain 30 and 180. Both producer
signer limits, signature checks, invalid-request charges, Pause and lease
expiry remain unchanged. No client may select a counter.

Verify the 31st request in each family, rotation and replacement access,
signer limits across IPs, and reset at minute boundaries. After activation
observe two renewals on the linked Journey, job and zone changes, reconnect,
Pause and Resume. Roll back code and matching research manifests together.

### December 16 · FFXIV Journey owner refresh

Server A builds retained Watchlist progress on every browser snapshot.
The owner page waits two seconds after completion to poll again and fetches
equipment details separately. A measured 678 ms snapshot spent 614 ms
in retained progress. The browser can exhaust its previous sample during
a healthy read. See the timing regression in questlog_ffxiv_journeys/test_workspace_refresh.cjs.

Approved for isolated source and tests. Keep the full snapshot for
existing clients. Give the owner page a lightweight authenticated state
read with matching verified gear, clock, journal and context. Schedule
one live read at a time two seconds apart measured from request start
on success. Preserve existing failure backoff, Retry-After and limits.
Read goals independently on initial load and when the Watchlist or goal
selection changes. Reject late or mismatched details and show saved
progress as saved while pending. Check ownership, grant and consent on
every read. Keep the ten-second expiry, Pause and access loss authoritative.
No change to Desktop, add-on uploads, settings, stored progress or schema.

Verify the deployed failure replay against the candidate, slow history,
unchanged gear, job changes, expiry, denial, cross-owner isolation,
Pause, revocation, throttling and existing clients. Retain baseline for
rollback. Protected pin replacement, publication and activation are separate.

Owner approved the protected pin update, commit, push and PR. Merge and activation remain separate.

### 2026-12-16 · Journey collection website presentation

Owner requested Server A begin the four website corrections while Mythic
reviews native coverage. The current owner grid loses art and prints
question marks, catalog rows omit verified positives and the shared
Orchestrion URL redirects to HTML. In an isolated website candidate,
render verified names with matching catalog art, label the catalog and
saved list separately, mark exact Tracker positives on catalog pages,
preserve independent Lodestone evidence and use the existing item image
route for exact Orchestrion unlocks. Retain readable text without a
verified mapping. Preserve both pagination positions and existing access.
Leave Desktop API, sharing, authentication, automatic collection consent,
observation capture, leases and saved records unchanged. Check all 13
tabs, both emote pages, zero and ambiguous links, all 886 roll mappings,
anonymous/shared isolation and Tracker continuity. Publication and
activation remain separate decisions.

### December 16 · Mythic collection mapping follow-up

Mythic supplied the XBMPet art mapping for pinned IDs 1–50. The website
currently has only the owner registration list for this category. Include
the mapped catalog and verified art in the isolated website correction.
Use the existing authorized native tab, reviewed names and saved positives.
Never interpret an empty registration list as a confirmed missing pet.
Keep Field Records on its existing per-record icons without ownership.
Test all 50 images, page boundaries, unsupported IDs and shared-view denial.
No change to upload eligibility, public access or Desktop.

Owner approved publication for review. Merge and activation remain separate.

### December 16 · Journey links to exact collection entries

Bestiary tiles currently have names and images without URLs. The public
collection view rejects that category. Add a searchable Master's Bestiary
index and detail pages at /ffxiv/collections/beastmaster_bestiary/<id>/
using only the 50 reviewed names, numbers and icons. Link both verified
and catalog tiles to those exact pages. Preserve existing collection,
item and relic destinations for other tabs. Never guess an ambiguous ID.
No Journey, ownership or user data enters public Bestiary responses.
Check valid and invalid IDs, category navigation, all tile destinations,
sharing boundaries and Tracker regressions in isolation. No deployment.

### December 16 · Complete Master's Bestiary

Owner approved reference pages and requested placement in Tools, public
Collections, My Character and Journey. Use the existing reference routes,
local reviewed English XIVAPI records and icons, with explicit source
version, unknown location fallback, and links to verified destinations
only. Preserve authorized Journey positives and never infer character
ownership from the catalog or a name. Check all 50 records, character
navigation and search, shared privacy and regression gates. No deployment.

### December 21 · Player Hub artwork saves, editor change approved

Player Hub Settings previews files in the browser. Save Profile uploads the
icon, then the banner, then saves profile fields. An icon rejection exits the
handler before it sends the banner request. On December 21, seven icon
requests returned HTTP 400 with a 49-byte body, the exact response length of
the icon size rejection. No paired banner upload reached the application.
The isolated browser-handler replay reproduces the blocked banner request.

Proposed for the shared Player Hub and Community Settings editor. Display
the existing 2 MB icon and 5 MB banner limits beside the inputs. Save each
selected image independently, identify the outcome of each image by name,
and preserve a rejected field's existing saved image. Clear each successful
selection so retry does not upload it again. Keep profile-field submission
conditional on all requested images succeeding, with explicit feedback when
profile fields still need saving. Retain the current endpoints, ownership
checks, validation and caps.

Verify two valid uploads persist after reopening, an oversized icon leaves
the old icon intact and allows the valid banner to persist, and a retry
uploads only the replacement icon. Check the reciprocal banner error,
profile-only saves and owner-only upload access. Approval is for the shared
editor behavior. The owner approved that behavior. Git and production
actions retain their normal gates.

### December 22 · Community schedule appears repeatedly above Posts

The Casual Heroes recruitment series has 11 distinct occurrence dates and
one linked discussion post. The community tab selector moves the full
schedule into Posts when Posts is opened, so the weekly dates look like
reposted announcements. The database has one announcement flag for this
series.

Proposed for the shared community and Player Hub detail page. Keep the full
schedule and Schedule Event control in Events. Keep the original pinned
event discussion and its direct link in Posts. Do not move, delete, or
reschedule occurrence records or change RSVPs, platform announcements,
permissions, reminders, or Discord event sync. Confirm #wall, #events and
#post links, tab switching and owner event actions. The owner approved the tab behavior change.

### December 22 · Recurring events with no end and explicit series edits

A recurring event currently generates dates once, through 90 days after
creation. The event editor has one Edit action, which silently copies some
fields across future dates. The owner requested a Never ends setting and
an explicit series editor.

Proposed for Community and Player Hub events. Show Never ends when a repeat
cadence is selected. Make the setting opt-in for existing and new series.
An idempotent background job keeps a bounded window of upcoming dates and
stops when a series is cancelled. It does not create additional discussion
threads or resend the original announcement. Existing occurrences and
RSVPs remain associated with their original identities.

Offer Edit this occurrence and Edit series. A single-occurrence edit
affects only that date. A series edit updates future dates and the defaults
for later dates. Allow details, duration, schedule and the no-end setting
to be edited. Preserve existing occurrence IDs and RSVPs when an occurrence
moves. If changing cadence would remove a date that has an RSVP, show the
conflict and require an explicit decision before changing those dates.
Keep past dates intact and preserve the existing community and linked
Discord authorization boundaries. Show sync failures in the current event
sync UI. Keep the full schedule under Events and the discussion under
Posts as proposed above.

Verify that repeated scheduler runs cannot create duplicate dates or posts,
that cancelling stops future generation, that one-date and series edits
apply to the intended rows, and that RSVP and permission checks survive
edits. Review timezone and daylight-saving transitions, rollout and recovery
for any schema or scheduler changes. The owner approved this design.

The tested rollout creates the additive web_community_event_series table
with `manage.py ensure_community_event_series` before serving the new
controls. The existing event-reminder timer extends opted-in series.
A private MariaDB rehearsal verified the exact table definition and two
competing scheduler passes produced one set of dates. The ordinary
reminder queue commits before attempting schedule rollover. A rollback
can restore the previous code while retaining the additive table, events,
and RSVPs. Existing series are never opted in by a migration. Native
Discord cadence changes and reschedules of an already-started linked
series are refused before mutation so QuestLog cannot detach or clone
those native events. Live cutover and owner acceptance are separate.

### December 22 · IGDB MCP for Alfador game discovery

The current public game-info broker serves exact catalog operations and
official Steam news. The proposed pilot adds opt-in semantic discovery for
the same game-info owners. This change is source-only and has no new
consent or scope. The owner approved activation on Server A before the
matching Core release. The installed Core r229 requires an exact match for
both the legacy schema and operation list. Server A preserves both.

Server A exposes an owner-only semantic game search through the private game-info
broker. The installed broker configuration keeps its existing behavior unless
the operator sets the optional boolean semantic_search_enabled to true.
Server A uses its existing protected environment for IGDB_MCP_CLIENT_ID and
IGDB_MCP_SECRET. The usual IGDB credentials still resolve the returned game IDs
to catalog records. Core and its clients need neither set of credentials.

Server A's worker uses the fixed HTTPS exchanges verified against IGDB's
published client wheel, version 0.1.0, SHA-256
22f6399db6195656f356f5680034638422de404431c9db69baf990cecf523875.
It uses the existing requests transport and worker deadlines. It requests only
game IDs from semantic_search_games and resolves them in ranked order through
the existing catalog projection. A separate MCP provider cooldown keeps MCP
throttling from turning off keyword search. The MCP operation is never part of
scheduled cache refresh.

#### Server B consumer

Use the existing authenticated public game-info envelope and execute route.
The existing manifest and served OpenAPI document retain the legacy contract.
The updated Core client opts into catalog_semantic_search using the extended
schema extension in the source tree and its own rollout switch, after confirming the
Server A pilot is active. The operation takes a standalone natural-language
game query of 2 to 300 characters and an optional limit of 1 to 5. It returns
data.matches in recommendation order, using the existing Game schema and
source igdb_mcp. The checked-in OpenAPI document defines the exact shapes.

Build the query from the requested public game characteristics, keeping player
data, conversation history, identifiers and credentials out. Treat returned
catalog text as untrusted. Credit IGDB. Use catalog_details with the selected
IGDB ID for edition, platform and release claims. Use the existing official-only
Steam news lookup for patch announcements after verifying the Steam app mapping.

For absent capability, rejected scope, timeout or unavailable MCP, keep the
current exact catalog and Steam paths available. Preserve the existing grant,
audience, request digest and freshness checks when accepting the result.
Desktop and mobile use the matching Core release through their existing
conversation path.

#### Release acceptance

Verify both natural-language searches, an exact platform or edition follow-up,
and a Steam announcement with its source URL. Verify default-off behavior,
denied access, in-flight disablement, bounded results, sanitized failure and
legacy discovery output with the pilot enabled. Enable the Server A flag on
the reviewed release before enabling the matching Core client. Removing the
flag disables new discovery requests and drops results still in flight at the
broker. The existing catalog and news remain available through their current
routes.

### December 25 · Soulslike Journey with a connected Tracker shows unavailable browser controls

The legacy Journey page offers controls for timing, death and boss progress,
and collection edits even when the independent Tracker owns gameplay. The
server returns HTTP 409 and a readable reason, but the page shows its internal
error identifier. An expired heartbeat does not release Tracker ownership.

Owner approved this correction. Surface the existing control ownership in
the owner's Journey view, disable only the browser gameplay actions the server
already rejects, and explain how to continue tracking in Alfador Desktop.
Handle the same HTTP 409 with that explanation if ownership changes between
the page refresh and a click. Leave navigation, reading, and permitted edits
usable. Preserve the save lock, authority and history. A browser handoff or a
new browser write path is outside this proposal.

Verify armed, paused, expired-heartbeat and disarmed cases with synthetic
Journeys. Verify that an owner-only explanation is absent for guests, an
HTTP 409 does not retry a write, and manual controls resume after an authorized
disarm. Run the existing native Tracker ownership and continuity checks.

## December 29 · Elric seven-day NWS reader and dashboard

The owner approved an isolated NWS-only successor and Server B pairing.
This supersedes the three-day proposal. Current dashboard city lookup and
observations depend on a keyed provider. Core receives only 24 hourly slots.
Use local Census places and ZIP areas, rounded saved locations and the
existing explicit one-shot device action for the dashboard. Retain the
dashboard refresh of current conditions only. Request seven-day data on
demand. Unsupported points stay unavailable. No automatic provider fallback.
Keep Personal, current grant, owner, alert choice and device checks before
and after Core reads. Preserve existing operations. Pair separate weekly
and amount operations with Core before activation. Treat mixed precipitation,
incomplete intervals and unknown warning coverage conservatively. Exercise
permissions, DST, short horizons, pauses, malformed input, dashboard rendering,
privacy, quota isolation and the previous contracts offline. No live settings,
credential deletion, deployment or user weather requests in this review.
## December 29 · NWS week Server A release

The owner requested replacement on Server A after verifying WEEK01.
Publish the reviewed candidate and any tested release corrections after
approval. Switch the web dashboard and Desktop current conditions from
the keyed provider to NWS, including local place search and the weekly
view. Test against public NWS example data only. Leave user choices and
the existing alert cadence unchanged. Hold the two new private Core
operations until offline pairing is confirmed. Preserve rollback settings
privately. Run owner-controlled service activation after CI, review,
research and Tracker gates. Check public and origin health, owner view,
and four fresh Core lookups afterward.

## December 29 · NWS latest temperature

The public NWS example returned seven days, but its newest station
report omitted temperature. Three of the last twelve reports at that
station had a temperature within the approved three-hour freshness limit.
Request up to twelve observations once instead of requesting a single
report. Select the newest valid temperature within three hours from the
same station. Use the selected report's actual time and conditions for
the dashboard and Desktop, never mix observations or substitute a forecast.
If none qualify, keep unavailable. Test missing, reordered, future and
stale samples, unchanged request count and the public NWS example.

## December 29 · Your Day precipitation labels

The owner approved clarifying the seven-day dashboard. “Peak hourly chance”
did not name precipitation and “Precip —” looked like a missing percentage.
Name the highest hourly chance of precipitation, separate amounts by type,
and label unknowns as unavailable. Preserve measured zeros, units and the
liquid-equivalent total. Check desktop, narrow screens, nulls, zero, mixed
conditions and small amounts. No API, location, forecast calculation, Core
operation or permission changes.

## December 29 · Bleach advisory blocking PR 236 · approved through merge and installation preparation

QuestLog currently pins Bleach 6.4.0 to clean creator bios and ESO rich
text. No direct linkify or parse_email use was found. The dependency gate
now reports GHSA-g75f-g53v-794x and upstream lists no fixed version.
Use an isolated replacement with a reviewed pinned nh3 wheel.
Keep bios plain text, escape display text, preserve explicit line breaks,
and constrain ESO formatting, attributes and URL schemes to the existing
allowlist. Reject unsafe markup. Compare rendered differences including
malformed tags, links, comments, entities and Unicode on synthetic fixtures.
Run all dependency and security checks, test both allowed and denied HTML,
and rehearse restoration of the environment and code together. No live
data, permission changes, policy exemptions or production action proposed.
Owner retains installation and service control.

### PR 236 dependency scope clarification

ESO is archived by default through PUBLIC_ESO_ENABLED. Leave that setting
and the archived routes unchanged. Creator bio processing also uses Bleach.
Approved scope for PR 236 is nh3 0.3.8 instead of Bleach for all three HTML
cleaning calls, with tests and the same formatting and link restrictions.
Verify the pinned wheel, archived route denials, creator rendering, full
audit and reviewed CI before merge. Prepare an owner-run dependency and
code switch with matching rollback. Keep the production restart with the
owner. No expansion of the accepted Pillow exception.

## 2026-12-30 — Reminder CI and release evidence

The historical pair verifier checks a fixed source and two archived overlays.
Thirteen local source checksums differ. Keep that gate blocking the reminder
release and preserve the pinned files unchanged. Proposed separately for
GitHub Actions, add five offline authorization and delivery regression tests
for the current main branch, using current Elric browser paths and the existing
Gmail callback. This gives reviewers early feedback without deploying either
overlay, modifying provider permissions or changing required branch checks.
Verify an isolated dependency installation, five successes and rejection
of missing tests, skipped tests and socket attempts. Revert the workflow
and its test directory together if it cannot run on clean runners.

## December 31 · Restore the FFXIV world manifest and preserve public research

Server A serves a world discovery 400 because the current introspection
source (8157f8868435) differs from the reviewed version (912876eb0703).
Restore the reviewed diagnostic code, including bounded error categories
and elapsed time, with its regression tests. Preserve authorization, game
data, the world digest 48cdd7488511 and Core r252. Rebuild the six public
research inventories and four matching registry documents together. Add a
preflight check against the candidate and a negative source drift test.
Rehearse rollback of code, inventories and registry together. Require both
release gates, owner-run activation, authenticated manifest 200 with both
flags and all six operations, and fresh four-game receipts for acceptance.
Report UTC recovery only after verification. No automatic Core retry.

## January 1, 2027 · Separate Elric game research from website deployments

The research and world services currently import and validate files in the
editable website checkout. Two FFXIV overview view changes in #275 broke all
four public starts even though no catalog or Core operation changed.

Proposed change for Server A only. Give the two research and two world units
a dedicated, versioned, read-only release of the reviewed #274 source, its
same interpreter environment, six inventories and pinned game files. Keep
the same internal paths, private listeners, grants, database and release IDs.
Site edits and routine site releases must leave this release untouched.
Check the installed research tree separately on every deployment. Require
explicit review for research code, catalog, API contract, security or shared
schema updates. No automatic re-pinning. Keep Core and website unchanged.

Verify both manifests, existing denial and admission checks, four search and
record pairs, unchanged website and unrelated new API or game files. Damage
to the isolated release must still block use. Rehearse service configuration
and recovery. Owner alone activates and restarts after release checks.

### January 1 · Protect the isolated research release parent

Server A's /srv is owned and writable by the service identity www-data.
A root-owned child alone does not prevent the parent owner replacing its
directory entry. Store the same reviewed archive under root-owned
/var/lib/questlog-research/2710f6a9-01 instead. Only the host source of
the read-only mount changes. Service paths, permissions, game IDs, API
contracts and the website stay unchanged. Verify parent ownership, archive
bytes, the four systemd definitions and private mounts. Require owner
activation separately. Never change /srv ownership as part of this release.

### January 1 · Base Elden Ring equipment map evidence

The approved isolated build corrects invalid parent tiles for base-game
equipment on the website and in public research. Require a matching map
family, layer, child tile and bounded projection. Retain acquisition identity
without publishing unsupported positions. Give nearby atlas landmarks and
compass direction as proximity only. Use chest evidence from the same
placement. Preserve IDs, other games, permissions, stats and player saves.
Test the sealed catalog, map links, full record and search, malformed and
unsupported data, and guarded lookup continuity before release.

### January 1 · Owner-approved isolated correction of 12 stale Reforged and map tests

The current tests expect earlier Reforged releases, a retired mock loader
and old template strings. Only the four test files for weapons, armor,
talismans and site release would change alongside the existing map candidate.
Check the current 2.3.11.3 archive digest, 603 records including 59 ammunition,
6129 weapon and 8158 armor projections. Verify the four unique entrances on
the matched atlas and recompute visible counts by kind. Verify the actual
layer switch and item image binding. Keep negative and base-game checks.
No runtime, API, UI or data changes from these test corrections.
Review all four test file deltas, verify their exact path set in addition
to the prior ten inputs, rebuild all isolated research inventories and
rerun equipment, Tracker and guarded research gates. Do not loosen any
production gate or change a protected production pin.
