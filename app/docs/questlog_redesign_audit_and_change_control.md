# QuestLog redesign audit and change control

Status: active redesign source of truth, created 2026-10-02.

## Mandatory scope confirmation for "full review"

Owner decision, 2026-10-18: the phrase **"full review" is not authorization**
for a repository-wide review, security scan, automated audit, test sweep,
dependency mutation, implementation change, commit, push, merge, reload, or
deployment. It is intentionally treated as ambiguous.

Before taking any review action, the assistant must ask what "full review"
means for that request and receive an explicit scope covering the files or
systems, review type, permitted tools, and whether changes are authorized.
Until that answer is received, do not start a scan, inspect broadly, mutate
files or environments, or infer authorization from nearby vulnerability,
pull-request, audit, or release language. Prefer one concise scope question;
do not spend tokens planning or scanning first.

Failure rule: when scope is absent or unclear, stop and ask. Prior approvals
do not carry forward to a new use of "full review."

Full-scope correction, 2026-10-14: this is an active, repository-wide
application extraction, not a Helldivers 2 and Fluxer-only cleanup. The earlier
deferred status below records the old decision and is superseded by this
approval. Every first-party template and its owning Python, data, static,
command, and test surface is in scope. Work remains phased so each extraction
can be proven compatible before the next one begins.

The target ownership map is:

| First-class application | Product surface |
| --- | --- |
| `platform_web` | Shared shell, navigation, authentication, security, access policy, common UI, and cross-app contracts |
| `warden` | Warden and Discord administration surfaces |
| `fluxer_guild` | Fluxer guild dashboard and guild configuration |
| `helldivers_2` | Helldivers 2 hub and player tools |
| `ffxiv` | Final Fantasy XIV tools, guides, housing, marketboard, Triple Triad, and Field Operations |
| `soulslike_hub` | Shared Soulslike discovery and hub navigation only |
| `elden_ring` | Elden Ring tracker, data, maps, and builders |
| `elden_ring_reforged` | Elden Ring Reforged tracker, data, maps, and builders |
| `dragons_dogma_2` | Dragon's Dogma 2 wiki, maps, and player tools |
| `remnant_2` | Remnant II builders, data, and player tools |
| `mortal_shell_2` | Mortal Shell II builders, data, and player tools |
| `no_rest_for_the_wicked` | No Rest for the Wicked builders and data |
| `crimson_desert` | Crimson Desert builders and release surfaces |
| `survival_hub` | Shared survival-game discovery and navigation |
| `game_servers` | Enshrouded, Palworld, and other owned server surfaces |
| `journeys` | Journeys, objectives, plans, and Quest Queue |
| `lfg` | Looking for Group and Play Together |
| `communities_social` | Communities, profiles, relationships, and social activity |
| `discovery_library` | Game discovery, IGDB-assisted search, and member library |
| `questlink` | QuestLink and game-control integrations |
| `creator_os` | CreatorOS |
| `learning_os` | LearningOS |
| `stream_arena` | Stream Arena and stream rewards |
| `labs` | Labs routing and access boundaries, without absorbing product ownership |
| `admin_operations` | Restricted operational and site-administration tools |

Names in this map describe ownership boundaries. Existing public URLs, route
names, template loader names, model table names, and permission behavior do
not change merely because the source files move. ESO and any additional
feature discovered by the inventory receive their own product owner instead
of being forced into an unrelated application.

The repository-wide compatibility baseline now snapshots 1,381 resolved URL
patterns and all 418 first-party Django template loader names. Its tests also
compile every template and reject duplicate loader names, which prevents a
move from silently shadowing another app's template. This gate runs before and
after every extraction alongside the affected app's focused tests, Django's
system check, Python compilation, static discovery, and scoped diff checks.
Database table moves, production reloads, static collection, commits, and
pushes remain separate explicit release steps.

Repository cleanup execution checkpoint, 2026-10-14: the deferred audit is now
active. `scripts/audit_repository_ownership.py` inventories source artifacts
without scanning virtual environments, runtime data, collected static output,
media, caches, or deployment backups. Its generated
`app/docs/questlog_repository_inventory.tsv` currently accounts for 8,338
artifacts: 417 HTML templates, 7,359 source static files, 174 data files, 53
view modules, 4 route modules, 3 model modules, 6 service modules, 114
management commands, 53 scripts, and 155 test modules. Proposed ownership is deterministic;
ambiguous and shared artifacts remain marked for manual review rather than
being silently assigned.

The approved target is a set of flat, first-class Django product applications
under `app/`. Each independently owned product keeps its `apps.py`, `urls.py`,
views, models, services, templates, static assets, curated data, commands, and
tests together. Shared authentication, navigation, access governance, base
templates, and cross-product contracts remain platform-owned. Public paths,
route names, database table names, permissions, data provenance, and rendered
behavior must remain stable throughout extraction.

The first extraction is complete in source: Helldivers 2 now lives under
`app/helldivers_2/`, including its routes, views, SQLAlchemy models, upstream
service, catalog adapter, templates, static catalog and icon, management
command, and focused tests. The shared URL module includes the app at the same
`/helldivers-2/` prefix, and all existing route names are preserved. The 47-test
Helldivers and Hub Access gate passes with an isolated writable cache. Django
system check has only the pre-existing `admin_tools.W001` warning; static
discovery finds both moved assets, and the existing storage command name is
still registered. No production reload or static collection has been done for
this structural extraction.

FFXIV extraction checkpoint, 2026-10-14: `app.ffxiv` is now a registered,
first-class application and owns all 18 FFXIV templates while retaining their
original loader-visible names. Its 65-route feature contract, template
ownership tests, existing guide and housing tests, the repository-wide route
and template contracts, Python compilation, and Django system check pass. View
modules, models, data, and static assets have not moved in this checkpoint.

Cleanup order is dependency-driven: characterize and extract Fluxer Guild;
separate the Discord guild dashboard; extract game products and hubs; extract
Journeys, LFG, community/social, discovery, and profile surfaces; extract Labs
products and external integrations; then reduce the remaining shared web core.
Duplicated management commands and ambiguous shared partials are audited before
deletion or relocation. Structural moves must not include feature redesign or
schema/data migration.

Fluxer characterization checkpoint, 2026-10-14: the current surface has 147
resolved URL contracts containing Fluxer ownership, 45 explicitly named
templates or partials, the `bot_dashboard.html` Fluxer landing page, and 29
distinct `WebFluxer*` model classes. All 46 confirmed Fluxer templates now live
under `app/fluxer_guild/templates/questlog_web/` while retaining their existing
template loader names for compatibility. The route
contract is snapshotted in
`app/fluxer_guild/tests/route_contract.json` and enforced by a passing test
before route extraction begins. This contract intentionally freezes public
paths and route names while allowing callback modules to move.

Fluxer extraction checkpoint, 2026-10-16: `app.fluxer_guild` is registered as
a first-class Django application. It now owns the 46 Fluxer templates, 95
dashboard page and API callbacks, 29 `WebFluxer*` model definitions, webhook
delivery service, Fluxer favicon, and webhook table setup script. Existing URL
paths, route names, database table names, template loader names, and legacy
Python imports remain compatible. The remaining 52 routes in the frozen
147-route Fluxer surface contract intentionally stay with their authentication,
member, LFG, discovery, or administration owners. Focused authorization,
bridge, dashboard, route, model, template, webhook, and LFG validation passes
137 tests. Read-only rendering against production data returned HTTP 200 for
both the authorized Fluxer landing and a real guild dashboard. A production
service restart and external post-restart check remain separate deployment
steps.

Architecture ownership finding, 2026-10-14: the repository does not provide
clear Django application boundaries for independently owned product areas.
Only the broad `app` package is registered in `INSTALLED_APPS`; Fluxer Guild
and the Helldivers Hub are implemented inside `app/questlog_web` alongside
unrelated QuestLog features. The current evidence includes a 6,473-line
`views_bot_dashboard.py`, 241 Fluxer or guild route references in the shared
URL module, 46 Fluxer-facing templates, and 29 `WebFluxer*` model classes.
The new Helldivers Hub similarly spans shared URL and view modules, thirteen
templates or partials, static catalog data, four feature modules, two test
modules, middleware registration, and a storage command. This prevents a
developer from locating, reviewing, testing, or assigning ownership to either
feature without traversing the shared monolith, and it increases regression
risk during otherwise narrow changes.

Required cleanup is repository-wide, not limited to Fluxer Guild and the
Helldivers Hub. Before proposing application boundaries, perform a complete
inventory of every created template, partial, curated or generated data set,
static asset, route, view, service, model, management command, script, and test.
Map each artifact to a product or shared-platform owner, identify duplicated
and orphaned implementations, and document cross-feature imports and runtime
dependencies. The resulting architecture should give independently owned
products first-class Django applications; `fluxer_guild` and `helldivers_2`
are confirmed examples, not the full scope.

Status: documented and deliberately deferred. This cleanup is not approved for
implementation during the week of 2026-10-12 and requires a separately scoped,
higher-token repository audit before any files move. A future implementation
must preserve every public URL, route name, database table, authorization
boundary, attribution, generated-data provenance, and rendered behavior. Use
characterization tests before moves and compatibility imports during phased
transitions. Do not combine structural extraction with feature redesign,
schema renaming, data migration, or unrelated cleanup.

Current implementation checkpoint, 2026-10-02: the first connected-product
slice is implemented for Journey objectives, explicit build publishing,
truthful Community Journey activity, and the reduced public landing story.
Automated and configured-database validation passed. Manual responsive,
keyboard, authenticated-flow, deployment, and five-second comprehension review
remain required; repository reconciliation, commit, and push have not begun.

Owner review correction, 2026-10-02: the objective workflow must not render as
a full editor within the Journey detail. The Journey is a progress/return view;
the full configuration surface belongs on a separate owner-only Planner route.
The underlying objective state and security contract are retained.

Correction implementation checkpoint, 2026-10-02: the separate owner-only
Planner and compact Journey summary passed the 97-test integrated suite and
configured-database owner/public renders. Production has not reloaded the route:
the service reload requires administrator authentication unavailable to this
session. Do not mark deployment or post-deployment visual review complete until
an authorized reload and live owner/guest verification succeed.

Landing hierarchy checkpoint, 2026-10-02: the product landing now renders the
Journey-led hero and authentic proof first, an eight-game cover-art Hub grid
second, and the connected Journey / Build / Find a Group explanation third.
Soulframe is explicitly planned; Palworld and ESO are not promoted. The shared
Discover picker remains intact. The 108-test cross-slice suite, request-path
render, Python compilation, system check, and diff validation passed. The
production reload remains blocked by interactive administrator authentication,
so live visual and five-second review are not complete.

Guest Journey checkpoint, 2026-10-02: supported public Start Journey actions
now open a private, device-local Journey workspace instead of registration.
The matching builders retain guest device saves and expose a direct private
Journey handoff. The final 174-test cross-feature gate, JavaScript syntax,
Python compilation, Django system check, and diff validation passed. The known
`admin_tools.W001` configuration warning is unchanged. Browser/device manual
review, static collection, service reload, and live deployment verification
remain open release gates; no commit or push has occurred.

Builder/Journey linkage correction, 2026-10-03: the owner confirmed that a
member-created Journey must remain usable without a build, appear as a
same-game destination inside every live Journey-capable builder, and accept a
compatible build from either direction. The implementation must preserve the
existing Journey Planner build picker and add `journey=<owned token>` handoff
to the matching builder. A builder save may connect only a server-resolved,
same-game build and Journey owned by the signed-in member. The authenticated
Journey list's Crimson Desert collation failure is a release-blocking defect
in this same slice; it is corrected in the query without rewriting stored
records or changing database collation globally.

Correction validation checkpoint, 2026-10-03: the focused 52-test suite and
the 192-test cross-builder/security regression gate passed, as did template,
Python, JavaScript, Django system-check, live-schema render, static parity, and
diff validation. The production worker reload is not complete because service
control requires interactive administrator authentication. Live authenticated
browser verification remains an open release gate.

Landing-page 90% threshold decision, 2026-10-03: the owner approved one final
truthfulness and conversion pass, then a move to My QuestLog and authenticated
navigation rather than continued landing-page expansion. The pass preserves
the approved Journey proof -> supported Game Hubs -> connected product loop
order. It may improve evidence, capability labels, account language, search
boundaries, and the closing action without adding another competing feature
inventory. A dedicated social-share image, more real member Journeys, and real
scheduled groups are growth/content work rather than release blockers.

Authenticated Home correction, 2026-10-03: the owner rejected the automatic
redirect from `/` to My QuestLog. The product landing is the canonical Home for
guests and authenticated members alike; My QuestLog remains the separate
personal workspace. Both Home entry views must render the same server-owned
public product context for a member, the QuestLog logo and navigation item
labeled Home must resolve to `/`, and My QuestLog must remain directly
available as its own destination. Signed-in landing conversion actions must
open My QuestLog rather than invite the member to register. This change does
not expose private member state or alter authentication, Journey, build, or
publishing permissions.

Supported-game label correction, 2026-10-03: the owner clarified that Elden
Ring, Elden Ring Reforged, Crimson Desert, No Rest for the Wicked, Remnant II,
and Mortal Shell II all support both Journeys and builds. `Full Journey` is not
a valid maturity tier and must not imply that manual Journeys are incomplete.
ER/ERR are labeled `Live Tracking` to identify their actual differentiator;
released manual-tracking games are labeled `Journey + Build`. Crimson Desert
uses `Preview` to communicate release state while its capability chips retain
Journeys and builds. Enshrouded remains `Community / Server` until its
Journey/build release, while FFXIV remains the different `Utility Suite`
product lane.

Landing audience-language correction, 2026-10-03: the owner selected `For long
games, changing builds, and unfinished goals` as the hero eyebrow. Group finding
remains an optional connected capability described by the existing `when you
need one` supporting copy; it must not imply that every Journey goal requires a
group, especially before the separately planned LFG redesign.

QuestLog typography rule, 2026-10-03: em dashes are prohibited in all
user-facing QuestLog copy. Use a period, comma, semicolon, colon, conjunction,
or explicit empty-state label according to the sentence's meaning. New and
modified user-facing templates, server messages, and client messages must be
checked for the Unicode em dash before validation is considered complete. Do
not perform blind substitutions inside third-party or game-derived datasets;
review those separately under the repository provenance rules.

QuestLog display-label rule, 2026-10-03: internal identifiers such as
`crimson_desert`, `mortal_shell_2`, and `remnant_2` must never be formatted
directly into player-facing copy. Views and registries provide canonical game
labels, including intentional names such as Mortal Shell II and Remnant II.
Generic template capitalization is not a valid fallback for internal game
keys. Unknown keys use a neutral label and are logged or audited separately
rather than exposing storage notation to players.

QuestLog internal-asset naming rule, 2026-10-03: implementation names, service
codenames, repository names, worker names, adapter names, and other internal
asset identifiers must never appear in member-facing copy, rendered HTML,
client-delivered comments, notifications, installation responses, help text,
or product metadata. Public surfaces use the approved product name, such as
`QuestLog Bot`, without aliases or explanations of internal terminology.
Internal identifiers remain limited to server-side code, operational logs, and
restricted engineering documentation. Template-wide regression checks enforce
this boundary for known internal bot names.

Global game search correction, 2026-10-03: the shared header search is a live
IGDB-assisted game finder, not only a form over QuestLog's local catalogue.
Results use the current server-held IGDB client credential, remain public and
rate-limited, and must never expose OAuth credentials to the browser. Selecting
an external result opens the All Games discovery lane with that exact game and
its IGDB artwork available as a temporary result. User search text is bounded,
normalized, and escaped before it reaches IGDB's query language. When IGDB is
unavailable, normal form submission and local catalogue discovery remain the
non-blocking fallback.

Final landing proof correction, 2026-10-03: an unfinished public Journey is
labeled `Public`, not `Ongoing`, unless current-play evidence is implemented for
that specific surface. The freshness date remains visible. Server-rendered game
card actions must contain final encoded game values and may not expose the
client-side `{game}` substitution token. Authentic objectives, member Journeys,
and scheduled groups remain owner/community content work and may not be faked.

Journey Planner save defect, 2026-10-03: the owner reported that active-plan
and Quest Queue controls rendered but did not save. The page script executed
inside the content block before the shared footer installed `window.csrfFetch`.
Its initialization guard returned early and never attached the form or plan
action handlers. The approved correction removes API-helper availability from
initialization guards while retaining element guards; event callbacks continue
to call the shared CSRF wrapper after the completed document has installed it.
The same correction applies to the compact Journey `Mark complete` control.
No authentication, CSRF, ownership, validation, or database contract changes.

Builder/Journey selector completion, 2026-10-03: owner browser review found the
earlier bidirectional-linkage checkpoint incomplete. My Journeys did not expose
the compatible build choice accepted by the create API, and builders hid active
Journeys once any build was connected. The corrected contract lists compatible
owned builds after a game is selected during Journey creation and lists every
active same-game Journey in each supported builder. Replacing an existing
Journey build requires an explicit replacement choice. Journey names remain
player-authored and are not overwritten by the selected build name. Server-side
ownership, game compatibility, verification, CSRF, rate limits, and visibility
separation remain authoritative.

The selector correction passed the 49-test focused gate and 187-test
cross-feature gate, rendered JavaScript checks, Python compilation, Django
system checks, configured-database adapter reads, and diff validation. An
authorized production restart and owner browser round-trip remain open release
gates.

Builder header visual correction, 2026-10-03: the boxed action groups and More
menu were rejected in owner review because they did not match the established
builder interface. Signed-in save controls must not be duplicated in both the
header and Build Info. The shared header uses a flat Explore, Play, and Reset
hierarchy. Authenticated Save privately and Save & Publish actions remain in
the explanatory Build Info visibility panel. Guest Save on This Device remains
available in the header because it has no equivalent account visibility panel.
Reset and conditionally available Delete actions are directly labeled. Existing
handlers, permissions, confirmation behavior, and storage contracts remain
unchanged. The dedicated Remnant II builder follows the same one-save-location
rule while retaining its existing flat header and guest device-save action.

My QuestLog and authenticated-navigation decision, 2026-10-03: the personal
workspace is a deterministic command center rather than a second discovery
homepage. Its primary hierarchy is Continue, Your Work, and contextual Play
Together. The shared desktop/mobile player decisions are My QuestLog,
Journeys, Game Hubs, Community, and Profile. Deep game tools remain inside
their existing hubs. Home remains available through the QuestLog logo and an
explicit Home action. Labs is one conditional destination and is limited by a
server-owned policy to VIP/tester, moderator, or administrator accounts, with
optional narrower per-feature grants. CreatorOS, LearningOS, and Stream Arena
remain Labs. Journey overlays and active creator profiles, schedules, and
channel links remain active products.

Logged-out My QuestLog correction, 2026-10-03: the public `/my-questlog/`
route follows the same command-center boundary and does not repeat Home's game
picker or feature catalogue. It shows device-local Journey and build state when
present, an honest empty state when absent, and a clearly labelled preview of
Continue, Your Work, Since You Were Here, and Play Together. Account value is
explained through protected cross-device work, social participation, and
sharing controls. The page states that signing in does not automatically upload
or merge private browser records, consistent with the approved guest-storage
contract.

The owner retained subtle social discovery on My QuestLog. Player suggestions
first use evidenced shared games, interests, communities, platforms, or
playstyle. If there is no strong match, a small `Discover QuestLog players`
fallback may show eligible members from across the site. It must be labeled as
broad discovery and must not invent or imply a personal match. LFG groups do
not use the same fallback: the personal page shows the member's own group and
explicit game matches, followed by honest empty-state actions.
Equally relevant player suggestions rotate, including the broader fallback,
while all block, visibility, verification, account-state, follow, and discovery
consent exclusions remain enforced.

My QuestLog return-value expansion, 2026-10-03: the returning-member dashboard
also includes the member's most recently completed Journey, recent visible
posts from the member and people around their games or joined communities,
updates from joined communities, and upcoming scheduled activity. Upcoming
activity separates groups and events the member created or joined from clearly
labeled suggestions. Suggestions use explicit favorite and Play Together games
plus current Journey and recently played context. They must never be labeled as
confirmed plans, and blocked, hidden, disabled, banned, or non-discoverable
accounts remain excluded from social recommendations.

The return-value expansion passed the 60-test My QuestLog, navigation, and game
discovery gate, Python compilation, Django system checks, diff validation, a
configured-database query smoke test, and a full authenticated template render.
The existing `admin_tools.W001` configuration warning is unchanged. Responsive
browser review and the authorized production worker reload remain open gates.

Journey-list performance correction, 2026-10-03: `/soulslike/runs/` is a
return-and-navigation surface, not an Intelligence report. The list must not
calculate complete boss-wall analysis or present every play session before it
can send HTML. Core Journey state, aggregate metrics, and linked-build actions
remain server rendered. Detailed session and boss evidence remains available
through the Journey and Intelligence destinations. Linked-build resolution for
the list shares one database session instead of opening one session per row.

Intelligence performance correction, 2026-10-03: boss-wall, session, trend,
and revision reports retain their complete recorded evidence, but their shared
adapters use bounded run-level queries. Play-session evidence loads death,
clear, and build-segment rows once per Journey instead of once per sitting.
Build labels across revision history use batched catalog lookups. Revision boss
attribution indexes each segment's deaths by canonical boss identity instead
of rescanning every death for every boss. The evidence-heavy Flamelost report
must remain the performance reference case because it contains more than forty
build segments, nearly three hundred boss rows, and more than eighteen hundred
death events.

My QuestLog artwork correction, 2026-10-03: recently played game cards use a
taller fixed presentation with top-aligned cover cropping in both the initial
server render and the Steam-library hydration path. The two paths must retain
identical dimensions and artwork treatment so cards do not resize or revert
after client-side refresh.

QuestLog game-art direction, 2026-10-03: primary game artwork follows the
approved landing-page cover treatment instead of forcing images into shallow
banners or decorative blurred fills. Portrait cards use a consistent 3:4 frame
and centered `object-fit: cover` so the frame is filled without letterboxing.
Minor edge cropping is preferred over black bars. True landscape server
headers retain a 16:9 frame and show the full supplied landscape image. This
applies to game discovery, Game Hubs, Indie Heroes, My QuestLog, hosted-game
cards, the existing landing grid, and library grids. Small selector thumbnails
retain compact portrait ratios and use the same fill behavior.

Play Together uses the same rule. Compact group cards place the shared 3:4
game-art frame inside the card at thumbnail scale. They must not stretch cover
art into a full-height side rail, invent an LFG-only crop, or replace the
shared `ql-game-art` and `ql-game-art-cover` behavior. New game-image surfaces
must select one of the established portrait-card, compact portrait-thumbnail,
or true landscape-header treatments rather than creating a new image ratio.

QuestLog consistent-development rule, 2026-10-04: one canonical content type
must have one canonical component, interaction contract, and artwork treatment
across every surface where it appears. Feed cards, community walls, profiles,
detail pages, dashboards, and hydrated client views call the shared renderer or
shared partial. They must not copy markup into page-local implementations or
create visually similar variants. A surface-specific wrapper may provide layout
or surrounding actions, but it may not redefine the content card. Changes to a
canonical component require regression coverage proving all consuming surfaces
still reference it; duplicated renderers are release-blocking design drift.

Play Together feed-lifecycle rule, 2026-10-04: the canonical group and its
social promotion are separate state. Active group activity may appear in feeds
for seven days from its latest approved publication. Expiration removes it from
social feeds without closing the group or removing it from Play Together and
its community wall. An authorized manager may repost an expired active group,
which refreshes the existing activity record and restarts the seven-day window
without creating duplicates. Completed, cancelled, closed, or deleted groups
must leave every social feed immediately. Feed cards always resolve current
canonical group status and roster data instead of trusting creation snapshots.

IGDB artwork persistence correction, 2026-10-03: a selected IGDB URL is not a
durable QuestLog asset by itself. Shared artwork normalization routes trusted
IGDB cover, screenshot, and artwork URLs through a constrained same-origin
cache. The first request downloads and validates the image into persistent
media storage; later requests reuse that local file with immutable browser
caching and do not call the IGDB image CDN again. The cache route constructs
the upstream URL only from allowlisted transformation, image-ID, and extension
components, enforces response type and size limits, and rejects arbitrary
remote URLs. A clean placeholder remains the failure path.

Game community panels require a populated landscape banner for every selected
game. Artwork resolution follows one shared order: an IGDB landscape
screenshot, a Steam library hero when the mapping exists, the canonical game
cover, then QuestLog's cover resolver. The banner uses a fixed landscape frame,
centered fill, and a readability gradient. The frame uses a true 16:9 ratio so
a landscape source is not forced into a shallow strip that removes most of its
composition. A missing Steam mapping must not leave an empty hero when IGDB or
canonical cover art is available.

Discovery product-boundary correction, 2026-10-03: Elden Ring and Elden Ring
Reforged are separate QuestLog products even though the mod uses Elden Ring's
Steam executable. The vanilla discovery card exposes only vanilla hub,
database, build, run, boss, collection, and overlay tools. The dedicated
Reforged card exposes only Reforged data, builds, runs, Hollow, and overlays.
Exact product identity takes priority over a shared Steam app ID throughout
discovery. A shared executable without an exact product label resolves to the
commercial base game and must not merge mod-specific tools into that card.

The Journey-to-LFG audit found that the current group creator preselects a game
but does not yet carry a Journey objective, platform, or schedule. Public copy
must not claim that full handoff. Objective-to-group creation remains part of
the later authenticated Journey/My QuestLog phase. It must reuse the existing
verified LFG flow and must not create synthetic groups or activity.

Play Together experience audit, 2026-10-03: the canonical LFG domain, v1 API,
game schemas, lifecycle, delivery outbox, share links, and adapter boundaries
remain authoritative. The next phase is a presentation and handoff overhaul:
one Play Together shell, relevance-first browse lanes, compact group cards, a
progressive creation flow, decision-first group detail, and action-oriented My
Activity. The full findings, privacy boundary for Journey objectives, staged
order, and acceptance measures are recorded in
`app/docs/questlog_play_together_lfg_experience_audit.md`.

This document controls the QuestLog product redesign. It exists to preserve
working mechanics, prevent accidental feature loss, make access changes
explicit, and require validation evidence before a redesign phase is called
complete.

## Governance rule

This document is authoritative for all QuestLog redesign, audit, security,
repository-reconciliation, cleanup, commit, and push work. Its requirements are
mandatory gates rather than optional guidance.

If planned or in-progress work would deviate from this document, work on the
affected scope stops before the deviation is made. The deviation, reason,
risks, alternatives, validation impact, and proposed document change must be
presented to the owner for review. Work resumes only after the owner approves
the direction and this document is updated to reflect the decision.

Urgency, implementation convenience, existing code behavior, or a desire to
obtain a clean working tree does not waive this rule. When instructions appear
to conflict, the conflict is surfaced rather than resolved through an implicit
exception.

The redesign is an information-architecture and product-focus project first.
Existing mechanics are improved, connected, or repositioned unless a separate
sunset review explicitly approves removal.

## Product direction

QuestLog is a living gaming journal and connected player workspace. Its three
connected player promises are **track the Journey**, **keep the build with
it**, and **find players for the objective when a group is needed**. Journeys
are the connective tissue between those promises, not the whole product and
not a replacement for Game Hubs:

- **Journeys** preserve a player's playthrough, character, season, challenge,
  or long-term goal.
- **Game Hubs** collect the capabilities QuestLog supports for a game.
- **Profiles and Players** express identity and support useful matching.
- **Play Together and Communities** connect journeys and players to groups and
  to the community platforms they already use.
- **QuestLog Labs** contains controlled experiments without exposing unfinished
  systems to ordinary users.

The public product must lead with a clear player outcome. It must not present
every implemented feature as an equal reason to join.

## Decisions that override older planning documents

These decisions are authoritative for the redesign even where an older product
document uses a different lifecycle classification.

1. Soulslike journey overlays are an active product. Collection, death,
   mortality, and combined stream overlays are not Labs features. They remain
   supported journey and creator outputs.
2. Desktop Tracker 2.0 is active development with substantial modifications in
   progress. It is not a missing feature and must not be redesigned from
   scratch. Journey work must preserve its contracts and planned migration.
3. QuestLink is the game communication layer for Stream Arena. It is not the
   general Journey/Desktop Tracker connection label.
4. CreatorOS, LearningOS, and Stream Arena are QuestLog Labs systems during the
   controlled test period.
5. Labs eligibility is VIP/tester, moderator, or administrator unless a more
   specific capability is required.
6. FFXIV features remain supported. The redesign changes their presentation
   and navigation, not their existence.
7. Game Hubs remain part of the product. A Journey represents a player's state;
   a Game Hub represents QuestLog's capabilities for a game.
8. Posts, LFG, profiles, communities, platform links, playstyle, availability,
   and related mechanics already exist. Redesign work must audit and improve
   those implementations rather than recreate them.
9. Palworld is approved for a controlled sunset because the community has
   moved on and the owner no longer intends to support it. Data, dependencies,
   redirects, background jobs, and rollback requirements must be reviewed
   before code or records are removed.
10. The initial promoted-game set for the public capability picker is Elden
    Ring/Reforged, Mortal Shell II, Remnant II, No Rest for the Wicked,
    Enshrouded, Final Fantasy XIV, and Crimson Desert. Each game receives only
    actions backed by its audited capability tier; inclusion does not imply
    equivalent Journey, build, tracker, or utility support.
11. A generic Journey-state foundation may be developed as a separate,
    additive phase before the remaining landing presentation work. Existing
    game-specific run, build, session, and tracker records remain authoritative
    and are connected through adapters rather than migrated or replaced.
12. Journey objectives use the player-facing sequence Current Objective, Up
    Next, Quest Queue, and Completed. Objective types are Session Quest,
    Long-term Goal, and Challenge. Builds and Play Together may attach to an
    objective, but remain independently useful product capabilities.
13. Player-facing group language uses Find Players, Find a Group, or Play
    Together. The redesign does not introduce "crew" as a product noun.
14. The public landing page uses a game-first supported-game grid. Every live
    card opens that game's canonical hub and states only capabilities backed by
    audited routes. Search supplements the grid; it does not replace it.
15. Soulframe is a planned supported game. It is retained in product planning
    and the canonical registry, but must be labeled Planned until a real hub
    and audited capabilities exist. Planned status must not imply live Journey,
    build, tracker, database, or group support.
16. ESO's QuestLog product/build surfaces are sunset. They are not promoted,
    connected to the new Journey contract, or developed further. Existing
    records, guild/community workflows, routes, and dependencies are preserved
    until a separate sunset audit approves redirects, archival, or removal.
17. The game-first structure of another product may inform QuestLog's
    information architecture, but its copy, visual expression, assets, code,
    datasets, and game-specific content are not copied.
18. Guests may create private, device-local Journey drafts for Journey-capable
    games without registering. This is an additive private-draft capability,
    not an anonymous server write: publishing, community discovery, overlays,
    LFG creation, and account synchronization retain their existing
    authenticated and verification gates. The device-local implementation must
    follow the bounded, versioned, recoverable storage pattern already used by
    anonymous builds and must never imply that browser-local data is synced.

## Working navigation hypothesis

The information architecture remains a design hypothesis until the page audits
and route inventory are complete.

Ordinary player navigation:

- Home
- Journeys
- Game Hubs
- Community
- Profile

Conditional destinations:

- QuestLog Labs for eligible testers, moderators, and administrators
- Admin or moderator workspace for authorized operators

FFXIV remains a Game Hub and may appear as a pinned or recent hub. Community
contains Posts, Play Together, Communities, and Players. Contextual actions may
link directly to those features without requiring navigation through the
Community landing page.

## Feature lifecycle decisions

| Feature family | Current redesign decision |
| --- | --- |
| My QuestLog/Home | Promote and simplify around the next useful action |
| Journeys and journey detail | Promote and deepen without breaking tracker contracts |
| Journey overlays | Active product; preserve and integrate |
| Desktop Tracker 2.0 | Active development; coordinate with its existing plan and tests |
| Builds, revisions, sharing, and matchups | Preserve; attach naturally to Journeys and Game Hubs |
| Soulslike game data, guides, and checklists | Preserve; present contextually within hubs and journeys |
| Game Hubs | Preserve and standardize capability presentation |
| FFXIV tools | Preserve all working tools; consolidate navigation inside one hub |
| Profiles and player discovery | Promote; improve progressive setup and matching |
| Posts and feed | Preserve; improve game, journey, creator, and community context |
| LFG / Play Together | Preserve canonical mechanics; consolidate presentation |
| Communities, bots, and webhooks | Preserve; emphasize connected-community operation |
| SteamQuest and My Games | Maintain and connect accepted choices to durable actions |
| XP, Legacy, Hero Points, Shop, and giveaways | Preserve; present only in relevant profile, supporter, creator, or community contexts |
| CreatorOS | Labs |
| LearningOS | Labs |
| Stream Arena, viewer loadouts, and experimental arena economy | Labs |
| QuestLink | Stream Arena subsystem with its own security boundary |
| Indie Heroes and disconnected experimental directories | Labs or hidden pending individual audit |
| ESO product and build surfaces | Controlled sunset after dependency, record, guild, and redirect review |
| Soulframe | Planned supported game; retain in registry/docs but do not claim live capabilities |
| 7 Days to Die/Synapse experiments | Labs pending strategic and usage audit |
| Community/admin platform dashboards | Role-restricted operator workspaces |
| Palworld | Controlled sunset after dependency and data review |

## No-recreation rule

Before proposing or implementing a capability, the audit must search for its
existing routes, templates, services, models, APIs, tests, documentation,
background jobs, integrations, and stored data.

The page audit must distinguish:

- missing capability;
- existing but undiscoverable capability;
- existing but poorly explained capability;
- duplicated capability;
- incomplete or unreliable capability;
- working capability that only needs repositioning.

A replacement implementation requires a documented reason that the current
mechanic cannot be safely adapted.

## Page audit record

Every redesigned page receives a record with all of the following sections.

### 1. Identity

- Route and route name
- Templates and included partials
- View/controller and service dependencies
- APIs called by the page
- Data models read or written
- Background jobs, bots, webhooks, desktop clients, or external providers
- User roles that can access it

### 2. Current behavior

- Primary user job
- Existing working mechanics
- Entry points and outbound paths
- Empty, loading, success, failure, and unauthorized states
- Desktop and mobile behavior
- Accessibility behavior
- Existing analytics and known usage evidence

### 3. Problems

- Comprehension and hierarchy
- Duplicated or conflicting actions
- Missing context
- Broken or stale behavior
- Performance and operational risk
- Privacy and security observations

### 4. Target behavior

- One-sentence page purpose
- Primary and secondary actions
- Exact section order
- Content that remains unchanged
- Content that moves and its new destination
- Content hidden by role or feature state
- Explicit non-goals

### 5. Change surface

- Files expected to change
- URL compatibility and redirect requirements
- API compatibility requirements
- Database migration or backfill requirements
- Analytics changes
- Documentation changes
- Dependencies on active uncommitted work

### 6. Validation and rollback

- Tests added or updated
- Commands executed and results
- Manual desktop and mobile scenarios
- Role/access matrix exercised
- Data integrity checks
- Security review result
- Rollback steps
- Known limitations accepted for the release

## Safe change workflow

Each implementation phase follows this order:

1. Capture the current page audit and route/data dependencies.
2. Identify overlapping uncommitted work and avoid overwriting it.
3. Define acceptance criteria and negative/security cases before editing.
4. Make the smallest coherent vertical change.
5. Preserve old URLs with redirects when external or saved links may exist.
6. Add or update automated tests in the same change.
7. Run targeted tests during development.
8. Run the broader QuestLog regression gate before completion.
9. Record commands, results, security notes, and rollback instructions.
10. Do not label the phase complete while required validation is failing,
    skipped without justification, or unavailable.

Large destructive cleanups are separate phases after the replacement behavior
has been observed. Hiding and access control changes should be reversible until
the underlying feature disposition is confirmed.

## Validation contract

The exact commands may expand as the affected surface becomes known. At
minimum, a code-changing redesign phase must include:

- focused unit/integration tests for the changed feature;
- navigation and template rendering tests for changed entry points;
- authorization tests for guest, unverified, verified, VIP, moderator,
  administrator, owner, and non-owner cases where applicable;
- CSRF tests for cookie-authenticated writes;
- direct API tests in addition to hidden-navigation tests;
- mobile and desktop rendering/interaction review;
- `python manage.py check`;
- `git diff --check` scoped or global as appropriate;
- dependency validation when requirements change (`pip check` and a current
  vulnerability audit);
- migration validation and rollback notes when schema changes;
- manual verification of redirects and bookmarked/shared URLs when routes move.

Passing a template snapshot alone is not sufficient. A page is not complete
until the underlying write/read paths, permissions, failure states, and related
integrations have been exercised.

## Security review baseline

QuestLog redesign work uses the current OWASP Top 10 and OWASP ASVS as review
frameworks. The intended assurance baseline is ASVS Level 2 for ordinary
authenticated product functionality, with additional scrutiny for
administrative, economy, platform-integration, and machine-client operations.

Every changed surface is reviewed for:

1. **Authorization and ownership**
   - deny by default;
   - enforce access on the server and on every API request;
   - verify object ownership and community/session scope;
   - do not treat hidden navigation or unguessable URLs as authorization;
   - test direct access and identifier substitution.
2. **Authentication and sessions**
   - preserve secure login, verification, 2FA, logout, and session rotation;
   - do not broaden cookie or token scope without a documented need;
   - separate browser sessions, desktop listener credentials, platform OAuth,
     bot clients, webhooks, and signed Stream Arena/scene capabilities.
3. **CSRF and request integrity**
   - require CSRF protection for cookie-authenticated state changes;
   - use scoped credentials and replay/idempotency protection for non-browser
     clients where appropriate.
4. **Input, output, and injection controls**
   - allowlist and bound inputs;
   - parameterize database operations;
   - use context-appropriate output encoding;
   - sanitize rich content with an explicit policy;
   - validate URLs, redirects, embeds, webhooks, and external resource hosts.
5. **Files and game-data ingestion**
   - use explicit per-game consent and narrow filesystem scope;
   - never accept a client-supplied arbitrary server path;
   - validate type, size, structure, version, and provenance;
   - avoid logging private game files or secrets.
6. **Privacy and data protection**
   - private by default for personal journey data;
   - return only fields authorized for the current viewer;
   - document retention, export, deletion, and public-sharing behavior;
   - minimize provider payload storage.
7. **External integrations and SSRF**
   - allowlist outbound schemes and hosts;
   - enforce timeouts, response-size limits, redirect policy, and secret
     redaction;
   - keep platform callbacks and webhook signatures independently verified.
8. **Rate limits and business rules**
   - protect registration, verification, messaging, posting, follows, LFG,
     rewards, economy actions, and expensive integrations;
   - enforce caps, evidence references, idempotency, and ownership in domain
     services rather than only in the interface.
9. **Logging and errors**
   - log security-relevant failures in a structured form;
   - never log passwords, tokens, secrets, private payloads, or unnecessary PII;
   - provide safe user-facing errors and preserve actionable internal evidence;
   - document alerting expectations for repeated or high-risk failures.
10. **Configuration, dependencies, and exceptional conditions**
    - fail closed for permissions and sensitive integrations;
    - keep secrets outside source control;
    - audit dependency changes;
    - test upstream failure, timeout, stale data, and partial-success behavior.

Security observations found during product auditing are recorded even when they
are outside the current redesign slice. They are not silently mixed into a
large UI patch; each receives severity, evidence, affected surface, proposed
remediation, and a separate verified fix unless it blocks the safe release of
the current change.

## Known review items at baseline

These are review items, not findings declared exploitable without further
verification.

- Labs needs one centralized, server-enforced feature-access policy. Existing
  template visibility and per-feature checks are inconsistent.
- Stream Arena control, viewer, loadout, action, reward, shop, scene, callback,
  and machine-client routes require a documented capability matrix before the
  Labs rollout is considered locked down.
- CreatorOS and LearningOS have existing access logic, but it must be tested
  against the shared Labs policy rather than assumed correct from navigation.
- The current desktop navigation and mobile bottom navigation expose different
  priorities and require one tested source of navigation truth.
- An older disabled navigation implementation remains in the sidebar template;
  removal must wait until includes, history, and regression coverage confirm it
  is unused.
- Current navigation/onboarding tests intentionally encode Palworld links and
  the old destination hierarchy. They must be changed together with the
  approved product behavior, not deleted merely because they fail.
- The existing security baseline records pending CSP, session-cookie,
  forwarding-header, edge-header, credential-rotation, and deployment work.
  Redesign work must not claim those pre-existing items are resolved unless
  they are separately verified.
- The unverified-account activation proposal requires an explicit capability
  matrix and abuse tests before allowing private Journey or build drafts.

## Documentation and evidence locations

- Page audit records: this document or linked page-specific review documents.
- Public landing page audit: `app/docs/questlog_landing_page_audit.md`.
- Product contracts: `app/docs/questlog_future_product_design.md` and focused
  contracts, subject to the overriding decisions recorded above.
- Security baseline: `app/docs/security_baseline_2026-08-24.md` and
  `app/docs/outbound_request_security.md`.
- Feature-specific implementation reviews: existing Phase and portfolio review
  documents under `app/docs/`.
- Validation evidence: recorded in the page/phase review before completion.

## Final repository reconciliation gate

After the redesign phases are validated, and before any final push, the entire
working tree and unpushed commit range must be reviewed deliberately. A clean
working tree is an outcome of the review, not permission to commit every file
that currently exists.

### Inventory and classification

Every pending path is classified as one of:

- authored source code, tests, templates, or documentation intended for Git;
- configuration safe to publish;
- database migration or durable application-owned dataset;
- generated build output, cache, report, log, or local runtime state;
- secret, credential, token, private endpoint, or user data;
- third-party or game-derived asset/data with verified redistribution rights;
- third-party or game-derived asset/data with unknown or restricted provenance;
- obsolete or accidental local file.

Files are reviewed from both the working tree and the commits that would be
pushed. Ignoring an untracked file does not remove a copy already present in a
commit or earlier repository history.

### Game-data and copyright hold

Game files, extracted tables, maps, icons, text, images, guides, identifiers,
and transformed datasets are not committed merely because the application can
use them or because a script generated JSON from them. Before inclusion, each
dataset needs a provenance record containing:

- source game and version;
- acquisition or extraction method;
- original publisher/developer;
- applicable license, API terms, modding policy, or written permission;
- whether the repository redistributes expressive content or only necessary
  factual/interoperability fields;
- transformation performed and fields retained;
- maintainer decision and date.

Unknown provenance means **do not push**. The default disposition is a local or
deployment-time generated artifact excluded from Git until redistribution has
been reviewed. Legal uncertainty is escalated to qualified counsel rather than
represented as resolved by a technical audit.

### Pre-push checks

The final review includes:

1. inspect `git status`, tracked files, ignored files relevant to the product,
   staged changes, and the exact unpushed commit range;
2. review diffs by feature/owner and separate unrelated work into coherent
   commits;
3. scan candidate commits and relevant history for secrets and private data;
4. identify oversized binaries, generated files, vendored dependencies, game
   assets, and extracted datasets;
5. verify dataset provenance and licensing records;
6. run the full validation contract for each code-bearing commit set;
7. prepare an explicit keep, ignore, remove-before-commit, or investigate list;
8. review the final commit list and remote target with the owner;
9. push only after the owner approves that exact scope;
10. verify the remote branch and CI result after the push.

Repository cleanup must preserve recoverability. Potentially valuable pending
work is not deleted solely to obtain a clean status, and questionable files are
not added to Git as a temporary backup.

Desktop density decision, 2026-10-03: the shared QuestLog shell uses a 93%
root font size at standard desktop widths and 91% at wide desktop widths.
Rem-based typography, spacing, controls, cards, navigation, and content
containers become more compact as one system, with a more visible correction
on 16:9 desktop displays. Mobile retains the browser-default root size for
readability and touch comfort. Do not reproduce browser zoom with CSS `zoom`,
transforms, or independent page-level scaling, and do not add local reductions
unless a specific component still fails its responsive layout after browser
review.

Desktop density correction, 2026-10-03: the owner superseded the earlier
93%/91% proportional scaling after reviewing the result on a 16:9 display.
Desktop structure now uses one 93% root density at all widths from 1024px,
while the standard Tailwind type scale and line heights are restored to their
normal pixel sizes. This makes cards, controls, artwork, spacing, and layout
slightly denser without shrinking page copy. Primary sidebar labels use 15px,
child and utility links use 13px, and mobile retains its original sizing. CSS
`zoom` and transform-based page scaling remain prohibited.

## First redesign audit order

1. Public landing page
2. Registration and first useful action
3. Authenticated Home
4. Journeys list and creation
5. Journey detail and Continue Card
6. Builds and Journey attachment
7. Game Hubs directory and standard hub frame
8. Profiles and Players
9. Play Together and Communities
10. FFXIV hub presentation
11. Labs access and experiment catalogue
12. Progression/economy placement
13. Long-tail, archive, and sunset reviews
14. Full repository reconciliation, provenance review, commit plan, and
    owner-approved push

No product-code redesign begins until the affected page's current-state audit,
target design, acceptance criteria, security cases, and rollback scope are
recorded.

The owner approved the generic Journey-state foundation on 2026-10-02 after
the landing audit showed that current goal and next action were missing product
capabilities rather than copy defects. Its phase record is
`app/journeys/docs/questlog_journey_state_foundation.md`.

The owner approved the objective-workflow extension on 2026-10-02. Its audit,
state-transition design, acceptance criteria, and release gates are recorded
in `app/journeys/docs/questlog_journey_objectives_product_spec.md`.

The owner approved explicit private-save and public-publish build actions on
2026-10-02 after auditing the existing builders. The shared behavior and
privacy contract are recorded in
`app/docs/questlog_build_publishing_audit.md`.

The owner approved private device-local Journey creation on 2026-10-02 so
public `Start a Journey` actions provide immediate value instead of redirecting
to registration. Its page audit, storage contract, security cases, validation,
and rollback plan are recorded in
`app/journeys/docs/anonymous_device_journeys.md`.

The owner extended that decision on 2026-10-02 to one Journey-first entry
contract for guests and members. A build is optional at creation and may be
connected later; Journey-capable hubs must expose the same allowlisted route.
Unverified accounts are limited to one private server-backed Journey, while
publication remains verification-gated. The approved access matrix and
acceptance criteria are recorded in `app/journeys/docs/anonymous_device_journeys.md`.

The owner approved separating public, unfinished, and currently-playing Journey
state on 2026-10-02. The corrective classification contract is recorded in
`app/docs/questlog_community_journey_activity_audit.md`.

The owner accepted the landing page at a 90% code-level threshold on
2026-10-03 so the redesign can proceed to My QuestLog and authenticated
navigation. The final correction and validation record is maintained in
`app/docs/questlog_landing_page_audit.md`. The production reload, persistence,
browser rendering, and genuine owner-published Current Objective and Up Next
gates were verified on 2026-10-03. Post-landing product and content work remains
separately tracked in the landing audit.

The owner approved the My QuestLog and authenticated-navigation implementation
on 2026-10-03. Its state hierarchy, social fallback rules, centralized Labs
authorization, acceptance criteria, completed automated validation, and
remaining live browser gates are recorded in
`app/docs/questlog_my_questlog_and_navigation_audit.md`.

The owner approved the Play Together experience overhaul on 2026-10-03. The
preserved LFG service boundary, shared information architecture, progressive
group creation, discovery lanes, My Activity hierarchy, privacy-safe Journey
handoff, validation requirements, and migration boundary are recorded in
`app/docs/questlog_play_together_lfg_experience_audit.md`.

## Shared performance budget, 2026-10-03

The owner approved a whole-site performance correction after a local LCP of
3.94 seconds identified ordinary hero copy as the largest painted element.
Because text was late rather than computationally expensive, the shared
render-blocking asset path is the first correction boundary.

The release contract is:

1. desktop LCP targets 2.5 seconds or less under representative production
   conditions;
2. the generated render-blocking Tailwind stylesheet remains at or below
   320 KB uncompressed and is delivered compressed by Nginx;
3. dynamic template classes receive narrow, documented safelisting rather
   than permutations of the entire color system;
4. same-origin static assets and cached game artwork receive explicit browser
   cache lifetimes;
5. IGDB artwork is fetched server-side into QuestLog's persistent cache and
   pages do not repeatedly connect browsers to the IGDB image origin;
6. repeated personalized shell lookups may be cached only with user-scoped
   keys, short lifetimes, and display-safe data;
7. primary Journey and build state stays fresh on each request unless a
   mutation-aware invalidation contract is added;
8. changes must pass CSS budget, dynamic-class, cache-isolation, navigation,
   My QuestLog, and artwork regression tests before deployment;
9. production release includes regenerated static assets, an Nginx config
   test and reload, then a real-browser LCP and layout verification.

The shared-shell audit also prohibits synchronous, site-wide loading of
feature-specific device-vault scripts. Registration handoff may load its
minimum dependency pair with `defer`; builders and anonymous Journey pages
load blocking vault code only when their inline initialization requires it.
Font Awesome and DOMPurify are pinned locally so initial rendering does not
depend on additional CDN origins, and DOMPurify plus its helper wrapper are
deferred because neither participates in the first paint.

The first implementation reduced the generated Tailwind file from 1,507,403
bytes to under 294 KB while preserving the known dynamic color utilities.
My QuestLog continues to compute its primary action state live. Its people and
return-context sections use 30-second user-scoped caches, while the shared
authenticated navigation metadata uses a 60-second user-scoped cache.

### Survival Hub performance correction, 2026-10-03

The Survival Hub initial response no longer waits for AMP or Palworld network
status. It renders configured hosted games from the database with only an
already-available persistent status value, then refreshes server state through
the public status endpoint after the window load event. A remote server timeout
therefore cannot delay the hub HTML or its largest contentful paint.

The hero now uses responsive, locally served 1280px and 1920px WebP variants,
an explicit high-priority preload, dimensions, and the original JPEG as its
fallback. Hosted-game thumbnails are lazy decoded and loaded so they do not
compete with the hero. The visual design, game catalog, destinations, and live
status semantics remain unchanged.
