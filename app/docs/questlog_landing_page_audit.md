# QuestLog public landing page audit

Status: revised connected-product page implemented and automatically validated;
manual responsive/keyboard review remains required before the landing phase is
complete.

Approved supersession, 2026-10-02: the next landing iteration is game-first and
is governed by
`app/docs/questlog_game_first_landing_and_builder_journey_design.md`. A visible
supported-game grid will replace the chip-led picker as the primary handoff.
Every live card opens its audited Game Hub. Soulframe remains a planned
supported game in a separate Coming Next lane; ESO and Palworld are sunset and
not promoted.

Parent control:
`app/docs/questlog_redesign_audit_and_change_control.md`.

## 1. Identity

### Routes and views

- The QuestLog-domain root is served by `app.views.home` through the project
  root route named `home`.
- The QuestLog URL module also defines `/` as `questlog_web_home`, rendered by
  `app.questlog_web.views_pages.home` when that URL configuration is mounted.
- Both paths render `questlog_web/landing.html` and assemble substantially the
  same context. This duplication is a drift risk; changing one view without the
  other can create host-dependent behavior.
- The page is the public product experience. After authentication, and when an
  authenticated member requests the product root, the member goes to My
  QuestLog. Product marketing and the authenticated workspace are deliberately
  separate experiences.

### Templates and static behavior

- `questlog_web/landing.html` extends `questlog_web/base_web.html`, removes the
  application sidebar, and includes
  `questlog_web/partials/guest_home.html` with `landing_mode=True`.
- `guest_home.html` is also used by the public Discover page without
  `landing_mode`. Landing changes must not silently alter Discover behavior.
- The partial contains the game picker, destination mapper, onboarding event
  calls, signed-in library-add action, and most landing content.
- Inline scripts and styles use the request CSP nonce. The shared base installs
  `window.csrfFetch` and retries a failed CSRF request after refreshing the
  token.

### Context and data

- The landing page no longer loads gamer, LFG, creator, or community inventory.
  Those existing discovery mechanics remain available on their focused pages.
- The public page may present one owner-approved, explicitly public Journey and
  its explicitly public linked build as a curated product demonstration. The
  presentation is curated; the underlying progress, names, totals, and links
  are live data rather than invented examples.
- If that public showcase is missing, private, archived, owned by a banned or
  disabled account, or cannot be loaded, the page falls back to a generic
  explanation of the Journey information contract. It must not expose private
  member-home state or fabricate progress.
- A guest landing request does not query public people/community inventory.

### APIs and integrations

- `GET /api/igdb/search/` searches QuestLog's local catalogue or IGDB and may
  enrich results from Steam-related data.
- `POST /api/onboarding/interaction/` stores allowlisted game/intent context in
  the session and records value-free funnel events.
- `POST /api/library/add/` adds the selected game for a signed-in member.
- Registration query parameters preserve an allowlisted game, intent,
  destination, internal next path, and numeric game identifiers.
- External image sources may include Steam, creator avatars, game covers, and
  community icons.

### Access roles

- Guest: read landing content, search games, preview destinations, create an
  account, sign in, and browse public destinations.
- Unverified/verified member: redirected from the product root to My QuestLog.
  The login and registration success paths also default to My QuestLog after
  safe internal-next validation.
- No moderator, administrator, VIP, or Labs capability should be exposed merely
  because of role on this page.

## 2. Current behavior

The page currently presents, in order:

1. broad QuestLog identity copy and account/game CTAs;
2. a game search and dynamic destination action map;
3. lifestyle, matching, and tool value statements;
4. Journey, LFG, and community cards;
5. public gamer cards and aggregate counts;
6. open LFG and creator activity;
7. Soulslike, FFXIV, and Survival destinations;
8. communities and an optional Indie Heroes spotlight;
9. creator discovery and active stream-overlay capabilities;
10. a final account CTA.

Working mechanics worth preserving:

- visitors can inspect capabilities before registering;
- selecting a game produces contextual actions;
- the selected game survives the registration transition;
- signed-in selection can add a game to the member library;
- privacy-aware discovery filters exist for gamers, LFG, and communities;
- public context failure does not take down the page;
- analytics intentionally excludes the selected game name;
- CSRF-aware writes and navigation fallbacks are present;
- template coverage checks CSP nonces and avoids inline event attributes.

## 3. Problems

### Product comprehension and hierarchy

- The hero lists games, builds, progress, tools, and people but does not show
  what QuestLog's core Journey object is or why a player returns to it.
- “Start with a Game” is an input choice, not a strong product outcome.
- Journey tracking, general discovery, social proof, game hubs, creator
  discovery, Indie Heroes, and streaming compete as equal pitches.
- The page repeats similar promises and CTAs across a long sequence without a
  single concrete before/after demonstration.
- The game picker routes Soulslike users to separate build and tracker actions
  instead of explaining that a build can live inside a Journey.
- Signed-in “continue” uses the latest Steam game rather than the member's
  active Journey. This is useful fallback behavior but is not the final Home
  contract.
- Palworld remains a quick choice and survival destination despite the approved
  controlled sunset.
- Indie Heroes is eligible for Labs/individual review but can still appear as a
  public landing promotion.
- The first implementation used fabricated example-Journey details even though
  the signed-in member already had a real featured Journey and live build.
- Mortal Shell II was absent from the game classifier and therefore inherited
  the generic LFG fallback instead of a Journey-capable game destination.

### Supply and credibility

- Empty or low-volume gamer, creator, community, and LFG sections can make an
  early product feel less active rather than more useful.
- Aggregate activity numbers are presented as proof before the product's core
  result is demonstrated.
- The LFG count includes every open group while cards require network discovery;
  the difference needs a privacy and meaning review.

### Technical and accessibility defects

- The current guest landing hides the right-side game-picker panel initially
  while retaining a two-column desktop grid, leaving an empty hero column until
  the CTA is activated.
- The gamer section contains a duplicated wrapper opening in the current
  template.
- `showDestination` declares the same `panel` variable twice.
- The autocomplete lacks full combobox/listbox semantics, active-option state,
  arrow-key navigation, and an announced result status.
- The shared partial makes landing-only edits risky for the public Discover
  page.
- Public landing context loads all eligible users into memory to count them and
  select three, producing avoidable growth cost.

### Security and privacy observations requiring verification

These are review findings, not declarations of exploitability.

- Creator discovery filters do not visibly require `email_verified`; confirm
  whether an unverified creator can become publicly discoverable.
- Usernames are interpolated into profile paths. Confirm canonical username
  validation and URL construction rather than relying only on HTML escaping.
- External avatar and cover URLs need a documented scheme/host policy to limit
  tracking, mixed-content, unsafe-scheme, and broken-media behavior.
- The public IGDB query has a minimum length and result cap but no visible
  maximum query-length rejection before local/external work.
- IGDB rate limiting keys directly from `CF-Connecting-IP`; verify that the edge
  strips client-supplied values and that non-Cloudflare traffic cannot choose
  the rate-limit identity.
- The landing context catches broad exceptions. Logs must stay useful without
  including provider secrets, personal payloads, or raw upstream responses.
- Public discovery consent must be enforced in every data source and not only in
  template visibility.

## 4. Target behavior

### One-sentence purpose

Show a player, in concrete terms, that QuestLog keeps their playthrough,
current goal, build decisions, and next action together, then connects that
same game context to players, groups, communities, and optional stream outputs.

The landing page sells three connected player promises: track the Journey,
keep the build with it, and find players when the objective needs a group.
Journey is the connective tissue, not the only product capability. Player-facing
copy uses Find Players, Find a Group, or Play Together; it does not introduce
"crew" as a product noun.

### Target section order

1. **Concrete hero**
   - Eyebrow: “For long games, changing builds, and unfinished goals.”
   - Headline: “Track what you did, what you're building, and what comes next.”
   - Use one supporting paragraph that defines a Journey and the information it
     keeps together. Do not add a second explanatory paragraph or try to sell
     players, groups, communities, trackers, and the wider ecosystem in the
     hero; those relationships are demonstrated below the first viewport.
   - Primary action: “See QuestLog for your game.” It scrolls to the visible
     capability picker and says exactly what it does. Sign in remains visually
     tertiary.
2. **Real Journey outcome demonstration**
   - Present one owner-approved, explicitly public Journey and linked public
     build through a curated layout.
   - Show only facts actually present in the live records, such as game, Journey
     name, active/completed state, death or milestone totals, build name, and
     public detail links.
   - Never substitute invented boss, quest, session, build, or progress facts.
   - Fall back safely to the Journey information contract when a valid public
     showcase is unavailable.
3. **Game capability picker**
   - Preserve the existing search, quick choices, registration handoff, and
     contextual destination behavior.
   - State that capabilities shown are what QuestLog supports today.
   - Prefer Journey first when a supported tracker exists; builds, tools, and
     people remain contextual actions.
   - “Start a Journey” appears only after a supported game is selected and
     enters My Journeys quick-start, not the desktop tracker download page.
   - “Continue” never defaults to LFG. A featured Journey resumes directly;
     otherwise the player reaches My Journeys, a Journey-capable game hub, or
     the searched game's discovery result.
4. **Connected playthrough workflow**
   - Demonstrate the relationship rather than listing unrelated products:
     track the Journey, keep or attach the build, carry game/goal context into
     Play Together, and connect activity to the player's existing community.
   - Name the return loop explicitly: Current Objective, Up Next, Quest Queue,
     and Completed. Show that a completed objective advances the plan rather
     than leaving another static note to maintain.
   - Contextual posts are milestones, updates, and recaps created by this
     workflow; a generic social feed is not the landing-page pitch.
5. **Game-specific capability lanes**
   - Explain that a Game Hub collects capabilities while a Journey represents
     the player's state inside that game.
   - Present concise, honest lanes for Soulslike, Final Fantasy XIV, and the
     currently supported survival/Enshrouded direction.
   - Label capability availability accurately. Replace the current primary
     picker with one server-rendered supported-game grid; do not create a second
     competing picker elsewhere on the same page.
   - Do not restore Palworld or Indie Heroes promotion. Soulframe may appear
     only in the separately labeled Planned/Coming Next state until its hub and
     capabilities are live.
6. **Players and connected communities**
   - Explain how game, platform, goal, availability, timezone, and playstyle can
     support player discovery and Play Together.
   - Explain that a community can live on QuestLog or use QuestLog tools from
     its existing home through approved bot/webhook integrations.
   - Link to focused discovery surfaces without rendering random people,
     community, creator, LFG, or activity-count inventory.
7. **Profiles, selective sharing, and active overlays**
   - Show how Journeys become an accumulated gamer profile, public/private
     Journey or build pages, recaps, and active browser-source overlays.
   - Do not link to the unfinished Twitch panel.
   - CreatorOS, LearningOS, QuestLink, and Stream Arena Labs interfaces are not
     promoted here.
8. **Trust and final conversion**
   - State the actual privacy and product commitments: private by default where
     implemented, selective public sharing, free use, no ads, and player-owned
     progress.
   - End with one conversion action after the product has been explained. The
     game picker remains the contextual registration handoff and is not
     duplicated.
9. **No raw people or directory inventory on the landing page**
   - Gamer cards, open LFG records, creator cards, community cards, and activity
     counts do not render on the marketing landing.
   - Generic “start with what you need” and duplicated game-hub directories do
     not render. This prohibition does not remove the product explanation of
     Game Hubs, Play Together, connected communities, profiles, or overlays.
   - Player and community discovery remain available contextually and on their
     focused Community/Discover surfaces.

### Owner decisions recorded 2026-10-02

- A visitor begins on the public product page. Successful login defaults to My
  QuestLog, and an already authenticated request to the product root redirects
  to My QuestLog.
- The public product proof uses a curated presentation of a real, live,
  explicitly public Journey and build. “Curated” controls layout and selected
  safe fields; it does not authorize fake data or disclosure of private state.
- The owner-approved initial showcase is the public Journey at
  `/soulslike/runs/OqGgwrpBLk99gcNZHfzvOw/`. Its public token is the safe
  application default and may be replaced through
  `QUESTLOG_LANDING_JOURNEY_TOKEN`; database visibility remains authoritative.
- Owner review rejected the later multi-message hero. The previously approved
  “Track what you did…” headline is restored, the hero has one Journey-focused
  supporting paragraph, and the redundant “See how Journeys work” hero action
  is removed because the Journey proof is already visible beside the copy.
- The owner subsequently clarified that Journey is the connective tissue, not
  the only product. The hero and connected loop now name the three promises:
  track the Journey, keep the build, and find the right group. The audience is
  stated as players in long RPGs, MMOs, survival games, and co-op campaigns.
  “Crew” is not used as a product noun.

### Content disposition

Remain unchanged in capability:

- game search and local/IGDB fallback;
- contextual destination actions;
- safe registration handoff;
- member library-add behavior;
- stream overlays as an active product;
- public profile, LFG, community, and game-hub destinations.

Move or reduce:

- gamer/creator/LFG/community inventories move off the marketing landing and
  remain available on focused discovery surfaces;
- general creator-profile promotion becomes contextual to community/streaming;
- repeated lifestyle statements become supporting copy, not separate sections;
- detailed feature inventories stay inside Game Hubs and Getting Started.

Hide from this landing surface:

- Indie Heroes pending its individual Labs/strategy audit;
- Palworld promotion during controlled sunset;
- CreatorOS, LearningOS, Stream Arena, and QuestLink experimental interfaces;
- unfinished Twitch panel promotion;
- duplicated “go somewhere useful” sections;
- duplicated bottom game-picker/account CTA;
- the misleading “See supported games” link until a true Game Hubs directory
  exists;
- empty promotional sections.

Explicit non-goals:

- no Journey tracker replacement in this phase; the separately approved,
  additive generic Journey-state foundation may be consumed after its own
  validation gate passes;
- no rebuild of LFG, Posts, profiles, communities, or game search;
- no removal of FFXIV tools or Game Hubs;
- no Desktop Tracker 2.0 protocol change;
- no game-data import or new copyrighted asset;
- no Palworld code/data deletion in the landing-page phase.

### Approved promoted-game set and capability rule

The initial picker presents Elden Ring/Reforged, Mortal Shell II, Remnant II,
No Rest for the Wicked, Enshrouded, Final Fantasy XIV, and Crimson Desert.
Palworld is not replaced by another game's claims; it remains in controlled
sunset. Each replacement receives its own audited actions:

- Journey-first actions only for games with a working Journey adapter;
- builder actions only where the correct game-specific builder is working;
- FFXIV links to its established utility hub rather than implying Journey
  parity;
- Enshrouded links to its current server/community surfaces until world-state
  tracking exists;
- Crimson Desert links only to its currently working destination and is not
  described as automatically tracked before that capability exists.

## 5. Change surface

Expected initial files:

- `questlog_web/templates/questlog_web/landing.html`;
- `questlog_web/templates/questlog_web/partials/guest_home.html`;
- `app/views.py`, `questlog_web/views_pages.py`, and `landing_context.py` for
  Journey-first Continue routing;
- `questlog_web/templates/questlog_web/partials/member_home.html` for canonical
  active-Journey game labels;
- focused landing/onboarding tests;
- possibly `landing_context.py` only for verified privacy/performance corrections.

Compatibility requirements:

- `/`, named routes, registration query parameters, API URLs, and saved links
  remain stable;
- public Discover behavior must be covered separately because it shares the
  partial;
- no database migration or backfill is expected;
- existing uncommitted landing work is preserved or deliberately superseded
  with its behavior retained and tested.

## 6. Acceptance, validation, and rollback

### Functional acceptance

- A guest can explain what a Journey records from the first viewport.
- The first viewport shows a concrete product artifact rather than a list of
  platform categories.
- Game selection still routes to correct supported capabilities.
- Registration retains selected-game context.
- A signed-in member requesting the product root is redirected to My QuestLog;
  successful login continues there through the existing safe-next handling.
- Stream overlays are described as active; Labs products are not promoted.
- Palworld and Indie Heroes are not promoted by the public landing page.
- Empty discovery collections do not produce empty promotional sections.
- public Discover retains its separately intended behavior.

### Security and accessibility acceptance

- POST requests remain CSRF protected and server authorized.
- Guest, member, unverified, verified, owner/non-owner where applicable, and
  direct-endpoint cases are exercised.
- Dynamic text and URLs remain safely encoded and destination URLs stay local
  where required.
- Autocomplete supports keyboard operation and announced states.
- Inline script/style retains CSP nonces and no inline event handlers are added.
- Public discovery consent and creator verification behavior are covered by
  tests before any privacy finding is marked resolved.

### Baseline evidence

Command executed before redesign code:

`./chwebsiteprj/bin/python manage.py test app.test_onboarding app.test_member_home app.my_questlog_routing_tests --verbosity 1`

Result: 39 tests discovered; 38 passed; one pre-existing error in
`test_my_questlog_uses_the_personal_workspace_renderer`. The test directly
calls the unwrapped view without setting `request.web_user`, and the current
view reads that attribute. This failure is recorded and must not be hidden or
misattributed to landing changes.

The Django system check also reports the existing `admin_tools.W001` template
loader warning.

### Required completion evidence

- targeted landing, onboarding, context/privacy, and shared Discover tests;
- focused tests for each corrected security observation;
- `python manage.py check` with pre-existing warnings distinguished from new
  failures;
- desktop and mobile manual rendering for guest and signed-in states;
- keyboard-only game search and focus verification;
- `git diff --check` and review of the exact changed files;
- recorded rollback: restore the affected template/test/context diffs as one
  coherent phase without touching unrelated pending work.

### Implementation evidence: revised product-page pass

Implemented in the first coherent slice:

- concrete Journey definition and outcome-led metadata;
- guest Journey contract without fabricated game/build facts;
- always-visible game capability picker rather than an empty desktop column;
- Journey-first Soulslike destination action, with builds attachable before or
  later;
- Palworld quick-promotion removal without deleting its code or data;
- Indie Heroes suppression on the public landing while preserving Discover;
- one concrete before/during/after Journey lifecycle showing when goals,
  builds, tracked progress, next actions, sharing, and LFG context become useful;
- concise Soulslike, FFXIV, and Enshrouded/survival capability lanes that
  explain Game Hubs without recreating a directory;
- player matching and LFG remain contextual Journey outcomes rather than
  separate promises; community administration, gamer-profile promotion, and
  overlay promotion no longer compete with the primary player story;
- public gamer/LFG/creator/community inventories removed from landing while
  preserving their focused discovery pages;
- authenticated root requests redirected to My QuestLog in both root handlers;
- configuration-selected public Journey proof that requires an explicitly
  public, non-archived Journey owned by a verified, discoverable, enabled user;
- linked build proof rendered only when that build is independently public and
  its share token passes the local token contract;
- safe factual fallback when the public proof cannot be loaded, with no private
  member-home data or fabricated run facts;
- Journey-first Continue routing, including a Mortal Shell II hub fallback
  instead of generic LFG;
- generic recent-game fallback changed from LFG to the searched game-discovery
  result, keeping Play Together explicit and contextual;
- combobox/listbox semantics, result state, and arrow/Enter/Escape operation;
- existing game selection, analytics, registration handoff, member library
  add, CSP nonce, CSRF wrapper, and Discover behavior retained.
- literal CTA behavior: “Choose your game” scrolls to the picker, and “Start a
  Journey” appears after supported-game selection and enters My Journeys;
- duplicated “go somewhere useful,” hub-directory, and community-promotion
  sections removed from the landing render;
- unfinished Twitch panel and creator-registration CTAs removed from landing;
- active overlays remain supported product capabilities but are no longer a
  standalone landing-page pitch.

Validation executed after the slice:

`./chwebsiteprj/bin/python manage.py test app.test_onboarding app.test_member_home app.my_questlog_routing_tests app.test_primary_navigation app.test_game_discovery_regressions app.test_soulslike_run_sections app.test_soulslike_hub_game_filter --verbosity 1`

Initial result: 64 tests passed. After owner-review corrections for live
Journey data, Mortal Shell II routing, people-inventory removal, literal CTA
behavior, duplicate-section consolidation, Journey quick-start routing, the
public/authenticated split, and fail-closed public product proof: 91 focused
tests passed.

`./chwebsiteprj/bin/python manage.py check`

Result: no errors; the pre-existing `admin_tools.W001` warning remains.

`git diff --check` on the exact documentation, template, and test surface
completed without errors.

The earlier routing-test fixture error was corrected by supplying the signed-in
`request.web_user` state that the test intended to exercise. No production view
behavior was changed to accommodate that test.

Remaining before the complete landing phase can be declared:

- verify the owner-approved Journey and its linked build remain public in the
  deployment database; the showcase must fall back when either is not public;
- manual desktop and mobile visual/interaction review of the public page;
- manual confirmation that authenticated root and login flows reach My
  QuestLog;
- external media URL policy review;
- IGDB query length and trusted rate-limit identity review;
- final visual hierarchy refinement after guest and member screenshots.

### Implementation evidence: audited promoted-game actions

The landing picker now receives its promoted-game actions from a server-owned
capability registry. The approved set is Elden Ring, Elden Ring Reforged,
Mortal Shell II, Remnant II, No Rest for the Wicked, Enshrouded, Final Fantasy
XIV, and Crimson Desert. At the time of that implementation Soulframe and
Palworld were not promoted. The later approved direction retains Soulframe as
a separately labeled planned game; Palworld remains sunset.

The registry treats Remnant II as part of the Soulslike product family and
represents all three parts of its existing product: Journeys, the build planner,
and the game hub. Its Journey action currently opens the safe shared Community
Journeys view because the personal Remnant II Journey manager and write APIs
remain behind their separate release gate; the landing page does not link to a
disabled creation route. FFXIV links to its utility and Free Company surfaces.
Enshrouded links to survival/server/player surfaces. Crimson Desert links to
its current hub, builder, and database without claiming automatic Journey
tracking. Journey creation actions remain limited to routes currently enabled
for that game.

Every configured action path resolved to a registered URL during automated
testing. The registry is rendered through Django's JSON-script encoder, game
names interpolated into player links are URL-encoded, and account-required
Journey actions preserve the existing safe registration handoff.

### Implementation evidence: Journey lifecycle reduction

Owner visual review showed that the first implementation still repeated the
same promise across a benefit strip, a connected-feature grid, separate player
and community cards, a profile/overlay card, and a second account CTA. Those
sections made the page longer without making the product easier to explain.

The landing render now follows one sequence:

1. one Journey-led hero and explanation;
2. a real public Journey proof, including only explicitly shared generic
   current-goal and next-action fields;
3. the game capability picker;
4. one connected Track the Journey / Keep the Build / Find a Group loop;
5. three honest capability lanes for Soulslike, FFXIV, and
   Enshrouded/survival support.

The duplicate benefit strip, standalone player-matching promise, community
administration pitch, profile/overlay recap, and bottom game/account CTA were
removed from the marketing render. Their underlying product routes and
mechanics were not removed. Enshrouded no longer claims world-progress support.

### Implementation evidence: game-responsive Journey proof

The Journey proof now answers the concrete return-use question rather than
showing only a name, death count, and build. It displays deaths, items collected,
items remaining, bosses defeated, total tracked bosses, the last defeated boss,
and any explicitly shared current goal and next action. Selecting a promoted
game replaces the proof with that game's card.

For Elden Ring, Elden Ring Reforged, Mortal Shell II, and No Rest for the Wicked,
the server selects the newest eligible public Journey, while prioritizing the
owner-approved configured Journey token. Eligibility requires a public,
non-archived record owned by a verified, discoverable, enabled, non-hidden, and
non-banned user. Linked builds must be independently public.

When no eligible public Journey exists, the card uses game-specific illustrative
values and is explicitly labeled `Example Journey · not live data`. Games
without full Journey support use the stronger label
`Journey concept · not live data` and link only to capabilities currently
available for that game. Arbitrary game-search results receive the same honest
concept treatment. Example cards never receive a fabricated owner or public
Journey URL.

Read-only validation against the configured deployment database confirmed that
the aggregate query matches the deployed schema. At validation time, the
owner-approved Elden Ring Reforged Journey resolved as real with 1,834 deaths,
87 tracked items, 297 tracked bosses, last-boss data, and an independently
public linked build. Mortal Shell II also resolved to a real public Journey
with 16 deaths, 52 tracked bosses, last-boss data, and a public linked build.
Elden Ring and No Rest for the Wicked correctly used examples because no
eligible public Journey was found. The remaining capability-gated games used
their declared example or concept state.

Focused validation after this pass ran 111 onboarding, landing, routing,
navigation, game-discovery, Soulslike, and Journey-state tests successfully.
`git diff --check` also completed without errors. The existing
`admin_tools.W001` system-check warning remains unchanged.

### Integrated validation after the connected-product pass

The hero now names the intended players and presents the product as three
connected promises: track the Journey, keep the build, and find a group around
the same objective. The proof card uses **Current Objective** and **Up Next**,
and a public-but-inactive Journey is labeled **Ongoing**, not Active. The
three-card explanation now follows the connected product model rather than
repeating before/during/after marketing language. FFXIV and Enshrouded copy
explicitly states where full Journey tracking is not currently available.

The final cross-slice run completed 93 tests successfully. A render against the
configured database returned HTTP 200 for both the guest landing page and the
approved public Journey. The guest Journey output contained neither the owner
planning form nor private owner notes. Visual desktop/mobile/keyboard review,
deployment verification, and the five-second human comprehension test are still
release gates; this document does not mark them complete.

### Corrective implementation: Journey, supported games, then product story

The owner clarified that the public product page must use this exact order:

1. the existing Journey-led hero and authentic Journey proof;
2. a visual directory of supported games with cover art and direct Hub links;
3. the explanation of Journey, Build, and Find a Group as one connected loop.

The prior chip picker and the separate three-card “different games” section
were two incomplete versions of the same handoff. The product landing now uses
one server-rendered cover grid for Elden Ring, Elden Ring Reforged, Mortal Shell
II, Remnant II, No Rest for the Wicked, Crimson Desert, Final Fantasy XIV, and
Enshrouded. Each card shows an honest support badge, current capability copy,
two small capability links, and one canonical Game Hub action. Soulframe is
shown separately as planned and has no false live-product action. Palworld and
ESO are not promoted.

This borrows the useful game-selection flow from QuestLog.gg without copying
its visual design, assets, markup, or copy. The cards use QuestLog's existing
dark panels, indigo/emerald accents, typography, spacing, and button language.
Steam artwork remains externally hosted rather than copied into the repository;
Crimson Desert and Soulframe use the existing server-side cover resolver.

The public catalogue search remains below the supported grid as a secondary
path. It no longer replaces the authentic Journey proof with mock data. The
shared Discover render retains its existing chip picker conditionally, avoiding
a regression outside the product landing page.

Validation for this corrective pass completed 108 landing, onboarding,
navigation, My QuestLog routing, Journey-state, build-publishing, and contextual
activity tests successfully. `manage.py check` retains only the pre-existing
`admin_tools.W001` warning. Python compilation and `git diff --check` passed.
The real request path rendered HTTP 200 with the Journey proof before the game
grid, eight live/growing Game Hub cards, Soulframe in the planned lane, and the
connected-product explanation afterward. Browser visual review and production
process reload remain release gates.

Owner visual review found that the first cover grid still read as oversized
feature cards. The directory now scales from two compact columns on mobile to
six on wide desktops, with reduced panel padding, type, link spacing, and CTA
size. Elden Ring Reforged and Mortal Shell II now use QuestLog's existing IGDB
cover resolver by exact title instead of inheriting Elden Ring artwork or
depending on a missing Steam portrait.

### Final 90% landing pass: truth, proof, and conversion

The owner accepted a 90% landing-page threshold so product work can move to My
QuestLog and authenticated navigation. This pass keeps the approved three-part
page structure and corrects the remaining claims rather than redesigning it.

Implemented corrections:

- the hero now starts with the concrete problem of forgetting where a game was
  left and names Journey, build, and group value in one paragraph;
- the authentic Journey proof retains collected and remaining item counts in
  one compact tile, can display a privacy-safe freshness label, and explicitly
  states when the owner has not shared an objective;
- controlled player-facing labels are `Live Tracking`, `Journey + Build`,
  `Preview`, `Utility Suite`, `Community / Server`, and `Planned`; `Full Journey` was
  retired because all promoted Soulslike/RPG games support Journeys and builds,
  while ER/ERR differ through tracker automation rather than Journey validity;
- each supported-game card renders its server-owned capability list and uses
  larger keyboard-focusable action targets;
- card actions no longer duplicate the canonical Game Hub action for FFXIV,
  Enshrouded, or the Journey-capable games;
- arbitrary catalogue search explicitly distinguishes community discovery
  from dedicated Journey and build support;
- automatic tracker copy is scoped to ER and ERR instead of implied for every
  promoted game;
- Find a Group copy no longer claims objective, platform, and schedule handoff.
  The existing creator currently preselects only the game;
- one closing account action now follows the connected-product explanation;
- guest account CTAs use `Create QuestLog`, and the shared footer uses
  `Help & FAQ` rather than the store-oriented `Returns & FAQ`;
- the unused client-side example-Journey payload and switching implementation
  were removed from the landing response.

The owner must still enter a genuine public Current Objective and Up Next
through the existing Journey Planner before the featured Journey can prove
that behavior. The application does not invent those values. A dedicated
social-share image is deferred until an approved original asset exists; the
existing logo remains in place rather than copying third-party artwork.

The objective-to-LFG handoff is also deferred to the authenticated product
phase. Its implementation must extend the existing verified group creator and
must preserve current authorization, verification, community, bot, and webhook
contracts. Synthetic groups are prohibited.

Final validation for the 90% pass completed 188 Django tests across landing,
onboarding, primary navigation, game discovery, Journey state, anonymous
Journey persistence, builder-to-Journey entry, Soulslike write security,
publishing controls, community activity, contextual game activity, and Crimson
Desert release behavior. Python compilation, rendered inline JavaScript syntax,
`manage.py check`, template duplicate-ID inspection, and `git diff --check`
also passed. The only system-check result remains the pre-existing
`admin_tools.W001` warning.

A read-only render against the configured deployment database resolved
**Flamelost Radahn - STR/ARC** as the real featured Journey, produced the
freshness label **Jul 2, 2026**, rendered the capability list and closing CTA,
and contained no deprecated mock-Journey payload. The Journey currently has no
public Current Objective or Up Next; the rendered page therefore shows the
truthful owner-privacy message instead of fabricated progress copy.

This establishes the accepted code-level 90% threshold. Production process
reload and a final browser check remain operational gates, while publishing a
genuine objective and next action remains an owner content gate. Neither gate
blocks beginning the separately audited My QuestLog and authenticated
navigation phase, but neither may be reported as completed until verified.

The public hostname was checked after validation and still served the previous
worker state: legacy support badges and account labels, the broader unverified
Journey-to-LFG promise, separate item tiles, and the deprecated mock-Journey
JSON were still present. This confirms that a production worker reload is
required. The governing change-control record already documents that this host
requires interactive administrator authentication for that reload; no bypass
was attempted. Post-reload desktop/mobile/keyboard verification remains open.

After the owner rebooted the service, a cache-busted direct request confirmed
the final landing corrections in production: the pain-led hero, controlled
support tiers, truthful game-only LFG handoff, unshared-objective state, and
standardized `Create QuestLog` language were served. The owner then approved
Home for authenticated members as well as guests. The redirect was removed from
both Home entry views; the brand logo and navigation item labeled Home now link
to `/`, while My QuestLog remains separate. Signed-in landing conversion copy
opens My QuestLog and never asks an existing member to register.

That authenticated-Home correction passed 58 focused routing/navigation tests
and the 189-test landing, Journey, builder, publishing, and activity regression
gate. Python compilation, Django system checks, and `git diff --check` passed;
the pre-existing `admin_tools.W001` warning is unchanged. A read-only render
using a real configured-database member returned HTTP 200 with the product
hero, Home logo link, and My QuestLog CTA, and without the registration CTA.
Because this route-code correction was made after the owner's reboot, it still
requires the next authorized worker reload and authenticated browser check.

The capability-label correction then passed the 39-test landing/member-home
suite, Python compilation, and `git diff --check`. A regression assertion now
locks the exact badge mapping and prevents the retired `Full Journey` wording
from returning to the landing registry.

The owner established a permanent no-em-dash rule for QuestLog copy. The hero
support sentence now uses two direct sentences: QuestLog keeps the objective,
progress, and build together. It also helps the player find a group when one is
needed. The active QuestLog template and application-message audit replaced
the same punctuation elsewhere with meaning-appropriate prose or explicit
`N/A` empty states.

The no-em-dash correction passed 145 landing, builder, Soulslike, shop, and
Stream Arena tests, followed by Python compilation and `git diff --check`. An
automated test now scans both QuestLog template roots and fails if the Unicode
em dash is introduced into user-facing template copy.

### External final-audit reconciliation

The final independent audit correctly identified that the server-rendered
Enshrouded and FFXIV player links had exposed the client-side `{game}`
placeholder in the deployed worker version. The reviewed source already uses
the final encoded game values, and exact registry assertions protect both
links. The audit also correctly identified that `Ongoing` implied recent
activity despite the visible older freshness date. An unfinished real card is
now labeled `Public`; completed records remain `Completed`.

The phrase `A real Journey on QuestLog` and the `Create QuestLog` button were
also already corrected in the reviewed source but had not reached the worker
version examined by the external audit. Palworld remains intentionally absent
because it is being sunset. Crimson Desert uses `Preview` for its release
state while its capability chips continue to name builds and manual Journeys.
Synthetic Journeys and groups remain prohibited. More member proof, authentic
scheduled groups, approved screenshots, a dedicated social image,
asset-hosting review, LFG terminology, and funnel
measurement move to the post-landing product/content backlog rather than
another hero redesign.

The existing tracker proof now explicitly says `Windows tracker for ER and
ERR`, resolving the platform-label issue without adding another landing
section. Asset hosting, LFG terminology, and full-funnel measurement remain in
the post-landing backlog.

The reconciled final-audit corrections passed the 19-test landing and
onboarding suite, the no-em-dash scan, and `git diff --check`.

### Production objective proof verification, 2026-10-03

Following the authorized worker restart, the owner saved a genuine public
Current Objective and Up Next for the featured Journey. Production access
evidence recorded an HTTP 200 Journey-state POST, followed by a fresh landing
request. The authentic Journey card rendered both persisted values alongside
its build and tracked progress. The reload, persistence, and genuine objective
content gates for the accepted 90% landing pass are now closed.
