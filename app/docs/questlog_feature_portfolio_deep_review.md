# QuestLog Feature Portfolio Review

## Executive decision

SteamQuest should not be sunset. Its current traffic cannot distinguish weak demand from weak eligibility and discovery: only 6 of 76 active, non-disabled accounts currently have Steam linked, while the feature requires a linked Steam account to do its main job. The right decision is **keep, clarify, instrument, and run a bounded discovery test**.

“Games We Play,” “Hosted Games,” and “Survival Hub” should not remain three peer destinations that repeat similar game and server cards. They serve three related but distinct jobs:

- community identity: what Casual Heroes members are playing;
- server utility: live status, connection details, and rotation voting;
- vertical navigation: survival-game tools and communities.

The public experience should make those jobs explicit. Keep Hosted Games as the canonical server-detail utility. Keep Survival Hub only as the survival vertical. Fold Games We Play into a broader Casual Heroes “Play Together” or community-games experience rather than presenting it as another general game catalogue.

No reviewed surface has enough outcome instrumentation to justify deletion. Page views show exposure, not whether somebody loaded a library, accepted a pick, launched a game, copied a server address, joined a community, or created a group.

## Scope and decision standard

This review covers:

- SteamQuest;
- Games We Play;
- Hosted Games;
- Survival Hub where it overlaps the preceding directory;
- their relationship to My Games/Library, Games We Found, LFG, and communities.

The assessment uses five questions:

1. Does the feature solve a recognizable user job?
2. Is that job differentiated or connected to QuestLog's core journey?
3. Do observed users reach and repeat the useful action?
4. Is the implementation reliable and proportionate to its value?
5. Can a short, instrumented test resolve the remaining uncertainty?

Low traffic alone is not a sunset criterion. A feature should be hidden or retired only after eligible-user exposure, completion, repeat use, maintenance cost, links, data ownership, and redirect obligations are known.

## Evidence quality and limits

The production analytics observation window runs from June 22 through September 8, 2026. Although some queries used a 90-day boundary, the tracking table contains no earlier page records. The data therefore represents roughly 79 days, not a complete 90-day cohort.^1

The tracker records successful HTML page loads, an anonymous IP hash, an optional signed-in user ID, referrer, and campaign fields. It does not presently record SteamQuest's primary actions or the primary actions on the community/server pages.^2 Page-level counts are useful for reach and rough repeat behavior, but they cannot establish feature success.

Anonymous visitors can open SteamQuest and see the Steam-link prompt. Accordingly, 74 unique visitor hashes do not represent 74 people who could use the picker. IP hashes are also an imperfect proxy for people, while signed-in user IDs disappear whenever a member visits logged out.

## Portfolio findings at a glance

| Surface | Observed views / unique hashes | Signed-in members observed | Distinct job | Decision |
|---|---:|---:|---|---|
| SteamQuest | 89 / 74 | 6 | Decide what owned game to play next | Keep; reposition and instrument |
| Games We Play | 135 / 121 | 3 | See the games active in the CH community | Merge into community/play-together navigation |
| Hosted Games | 155 / 138 | 3 | Get live server and connection information | Keep as canonical operational page |
| Survival Hub | 142 / 123 | 2 | Enter the survival vertical and find tools/servers | Keep lightweight; remove duplicated implementation |

The low signed-in counts matter. SteamQuest is intrinsically personal and should be evaluated primarily among Steam-linked members. Games We Play, Hosted Games, and Survival Hub are publicly useful but currently behave more like occasional reference pages than recurring member products.

## SteamQuest

### The feature is more substantial than its name communicates

SteamQuest is not merely a dice button. It currently provides:

- an owned-library search;
- playtime filters, with “never played” as the default;
- random and alphabetical selection;
- presets for backlog, solo, couch co-op, achievements, and controller use;
- genre, theme, and platform-feature filtering;
- one-result and ten-result modes;
- store metadata, review summaries, achievements, screenshots, and trailers;
- an “Open in Steam” action;
- shared ownership and an LFG handoff for multiplayer/co-op results.

That combination has a coherent job: **reduce choice paralysis and turn an owned game into a next action**. The connection from an accepted multiplayer pick to people who own it and a prefilled LFG flow is more aligned with QuestLog than a generic randomizer.

The present label hides that job. “SteamQuest” is memorable after somebody knows it, but it does not explain itself in navigation. The product should preserve SteamQuest as the feature name while leading with the shorter, conversational outcome: “What Should I Play?”

### Traffic does not support a sunset decision

There are 76 active, non-disabled accounts, 6 with a Steam account currently linked, and 4 opted into library sharing.^1 That makes Steam eligibility approximately 7.9% of the account base and shared-library eligibility approximately 5.3%.

During the observed window, SteamQuest received 89 page views from 74 visitor hashes. Six signed-in member IDs appeared, accounting for 12 views. Five visitor hashes opened the page more than once; one identified member accounted for seven of the signed-in views.^1 This is weak evidence of recurring use, but it is not evidence that the idea failed. The eligible population is tiny, the main action is untracked, and most page visitors may have encountered only the account-link gate.

The stronger present diagnosis is **activation failure before feature failure**.

### Competitive position

Steam itself already offers dynamic collections, library filtering, friend activity, and game pages that combine achievements and community information. Valve also moved its “Play Next” experiment into the Steam client library.^4 A simple random picker is therefore not defensible on its own.

Broader backlog products also import Steam libraries, organize playing/backlog/completed states, and connect them to community lists or timelines.^5 QuestLog should not compete by rebuilding every shelf and catalogue function.

SteamQuest becomes strategically useful when it closes a QuestLog-specific loop:

> owned library → constrained choice → accepted game → QuestLog status or journey → friends/group/community → later return

Today it handles most of the choice step and begins the group step, but it does not preserve acceptance. A user can open a result in Steam, yet QuestLog does not learn “I chose this,” “play tonight,” “add to backlog,” “set as currently playing,” or “start a journey.” The feature produces a recommendation without creating durable QuestLog context.

### Implementation risks found in the audit

Implementation update (September 8, 2026): the first three defects below are
now addressed. SteamQuest records an allowlisted outcome funnel, refreshes tags
through a bounded page-load request and corrected shared-library command, emits
the local multiplayer contract, and lets a member save a pick as Playing or
Backlog. The remaining scale and external-dependency risks still apply.

1. **No outcome analytics.** There are no events for library load success/failure, link-Steam CTA, picker use, filter use, accepted result, Steam launch, shared-owner reveal, or LFG handoff. The feature cannot currently prove its own usefulness.

2. **A broken synchronization path.** The page comments say tag synchronization runs on page load, but the template never calls the sync endpoint. The management command references `WebUser.steam_library`, which is not present on the current model or production table. The production tag table contains 2,081 apps and 41,050 tag rows, but its newest synchronization timestamp is May 23, 2026; at least one row has an epoch-zero timestamp.^1 Genre/theme coverage can therefore become stale without a visible failure.

3. **An impossible local-multiplayer filter.** The client checks `has_local_multiplayer`, but the game-detail API does not emit that property. “Local Multiplayer” cannot match through the audited contract.

4. **Expensive social lookup.** “Who owns this?” can iterate through as many as 100 opted-in members and fetch uncached libraries serially. The community ownership endpoint can do the same for 200 members. This is acceptable at today's scale but becomes slow and API-heavy if adoption succeeds.

5. **No focused automated coverage.** The audit found no tests naming SteamQuest or its endpoints. The central template is 1,183 lines and combines interface, state, filtering, network calls, and result rendering, raising regression cost.

6. **External dependency boundaries.** Owned-game results are available only when a user's game details are visible. Valve requires disclosure and careful handling of stored Steam data, caps API use, and reserves the right to change or discontinue access.^6 QuestLog's existing private/no-store response headers and explicit library-sharing opt-in are good foundations, but the privacy disclosure and failure-path tests should be verified before promoting the feature.

### Recommended SteamQuest product shape

Keep the full page for advanced use, but give it two entry modes:

- **Quick pick:** one tap from My QuestLog/My Games; defaults to unplayed, shows one result, and offers “Pick this.”
- **Narrow it down:** the existing filters and ten-result view for deliberate exploration.

After “Pick this,” offer durable, optional actions:

- set as “Want to Play” or “Playing”;
- start or resume a lightweight game journey;
- find owners or create LFG when multiplayer applies;
- dismiss for this session;
- open in Steam.

This connects the feature to My QuestLog without making it a core navigation pillar. It can remain a useful tool for the owner and earn broader placement through measured use.

### SteamQuest proof test

Run a four-week test only after analytics and the known data-contract issues are fixed.

Track this funnel:

| Step | Event | What it answers |
|---|---|---|
| Entry | `steamquest_viewed` with source | Which placements create qualified visits? |
| Eligibility | `steam_library_link_prompted` / `steam_library_loaded` | Is Steam linking the primary bottleneck? |
| Intent | `steamquest_pick_requested` with active filters | Which job is being attempted? |
| Result | `steamquest_result_shown` | Did data and filtering produce an answer? |
| Acceptance | `steamquest_result_accepted` | Did the recommendation matter? |
| Continuity | `game_status_set`, `journey_started`, `lfg_started`, `steam_opened` | Did it lead into a useful QuestLog or play action? |
| Return | another accepted result on a later day | Is this recurring rather than novelty use? |

Decision gate after the test:

- **Keep/promote:** linked users repeatedly request and accept picks, with some accepted picks becoming durable QuestLog actions.
- **Keep tucked into My Games:** picks are useful but infrequent and do not justify global navigation.
- **Hide/archive:** eligible users reach the feature, complete the flow, and still do not accept or repeat it after qualitative follow-up.

Do not set percentage targets until at least 20 independent eligible users have had a real opportunity to try it; report counts before rates at this scale.

## Games We Play, Hosted Games, and Survival Hub

### They are conceptually distinct but experientially blurry

The production inventory currently contains three active non-hosted community games under Games We Play and four active AMP-backed servers under Hosted Games. The administrative `display_on` field separates the sets.^1

Games We Play is a community roster. It shows Final Fantasy XIV, Nioh 3, and No Rest for the Wicked, with Fluxer activity and join links. Despite its page copy promising “Hosted servers and community games,” the query deliberately excludes rows classified as hosted.

Hosted Games is an operational server page. It exposes live status, player counts, address/password data, join/store links, and server-rotation voting.

Survival Hub is a vertical landing page. It repeats a summary of hosted servers, then points to Palworld, LFG, and communities.

These are different jobs, but the names force visitors to infer the difference. “Games We Play” sounds broader than “Games We Found,” while “Hosted Games” and “Survival & Hosted Games” sound nearly interchangeable. The same database and similar card construction are implemented independently in three views/templates.

### Usage pattern

Across the observed window:

- Games We Play: 135 views from 121 hashes; five hashes repeated, including three with five visits.
- Hosted Games: 155 views from 138 hashes; three hashes repeated, with one at 16 visits.
- Survival Hub: 142 views from 123 hashes; three hashes repeated, with one at 15 visits.^1

Much of the repeated activity is concentrated in the owner account. Most anonymous hashes visited once. Hosted Games has the clearest external utility, but none of the pages records the actions needed to distinguish players copying connection details from people merely landing and leaving.

Internal referrers show some flow from Discover to all three and from Survival Hub to Hosted Games, but same-path referrers and trailing-slash redirects make raw internal-referrer totals unsuitable as click-through rates.^1

### Recommendation

Adopt the following information architecture:

| User intent | Canonical destination | Content |
|---|---|---|
| “What does this community play?” | Casual Heroes / Play Together | Community games, active groups, upcoming sessions, join-community actions |
| “How do I join a server right now?” | Hosted Games | Live status, address/password, copy action, rules, wipes, polls |
| “What survival tools does QuestLog have?” | Survival Hub | Game-specific tools and a compact hosted-server status summary |

Games We Play should become a section of the community/play-together experience, not a peer catalogue beside Games We Found and SteamQuest. Preserve `/gamesweplay/` with a redirect once a replacement is ready because it has inbound links and a long-standing Casual Heroes identity.

Hosted Games should remain reachable directly and from each relevant game/community page. It should not duplicate general game discovery. Survival Hub can show status, but it should render the same shared server-summary component and use the same server-loading service as Hosted Games.

### Engineering consolidation

The three surfaces currently build overlapping game dictionaries and cards independently. Consolidate them behind:

- one active-game repository keyed by `display_on`;
- one cached/batched hosted-status service;
- one reusable compact game/server card;
- one reusable full server-detail card;
- explicit analytics callbacks for join, copy, vote, and LFG actions.

This is a maintainability change, not a demand to erase the distinct pages. It reduces the chance that status, links, labels, or privacy behavior diverge between them.

The per-request creation of new asyncio event loops in Games We Play and Hosted Games should also be replaced by a shared service with defined timeout, caching, and fallback behavior. The current views create loops but do not visibly close them.

## Priority plan

### First: establish observability and repair contracts

1. Add allowlisted interaction events for SteamQuest, Games We Play, Hosted Games, and Survival Hub.
2. Fix the Steam tag synchronization contract and local-multiplayer field mismatch.
3. Add endpoint and browser-level tests for linked, unlinked, private-library, stale-cache, upstream-failure, empty-library, filter, pick, and LFG paths.
4. Verify Steam-data language in the privacy policy against the current storage/cache implementation.
5. Record copy-server, join-community, vote, open-game, and LFG actions.

### Second: improve discoverability without expanding scope

1. Place “What Should I Play?” inside My QuestLog/My Games as a visible quick action.
2. Preserve “SteamQuest” as the branded name underneath the plain-language job.
3. Let an accepted pick update Want to Play/Playing or begin a lightweight journey.
4. Rename or reposition Games We Play so it cannot be mistaken for a generic discovery catalogue.
5. Make Hosted Games the one full server-detail destination and reuse its status summary elsewhere.

### Third: run bounded tests

1. Invite at least 20 members with public Steam game details to link Steam and try a real pick.
2. Observe unaided completion and ask what decision they were trying to make.
3. Review accepted picks and later-day repeats after four weeks.
4. Separately measure server-address copies, external joins, votes, and group creation.
5. Revisit keep/merge/hide decisions using outcome counts and maintenance cost.

## Final portfolio decisions

### SteamQuest  -  keep and prove

Keep it. Fix the two known contract defects, add outcome instrumentation, lead with “What Should I Play?”, and connect accepted choices to My QuestLog. Do not invest in a larger recommendation engine until the current loop proves repeated value.

### Games We Play  -  merge the destination, preserve the identity

The community identity is useful; the standalone catalogue is not sufficiently distinct. Move the content into a Play Together/community context, preserve the legacy route, and stop duplicating hosted-server promises in its copy.

### Hosted Games  -  keep as utility

This has a clear operational job. Keep it as the canonical source for server status and connection details. Instrument the actual utility actions and share its rendering/data service with the Survival Hub.

### Survival Hub  -  keep lightweight

Keep it as a vertical entrance only while survival tools and active servers exist. It should route to canonical utilities rather than grow into a third version of the server directory.

### Portfolio rule

Discovery is not a result. Every retained surface must lead to a durable or observable user outcome: choose, save, start, join, copy, vote, return, or share. Evaluate that outcome among eligible users before calling a feature successful or disposable.

## Sources

1. QuestLog production database. `web_page_views`, `web_users`, `site_activity_games`, and `web_steam_app_tags`; read-only queries run September 8, 2026. Private operational source.
2. QuestLog source. `app/pageview_middleware.py`; `app/questlog_web/views_pages.py`; `app/questlog_web/templates/questlog_web/steamquest.html`; `app/templates/gamesweplay.html`; `app/questlog_web/templates/questlog_web/gameservers.html`; `app/questlog_web/templates/questlog_web/survival_hub.html`. Repository inspection on September 8, 2026.
3. QuestLog source. `app/questlog_web/templates/questlog_web/partials/library_content.html`; `app/questlog_web/templates/questlog_web/games.html`; `app/questlog_web/templates/questlog_web/getting_started.html`. Repository inspection on September 8, 2026.
4. Valve. “[The New Steam Library](https://store.steampowered.com/libraryupdate/?l=english).” Accessed September 8, 2026; Valve. “[Steam Labs](https://store.steampowered.com/labs/).” Accessed September 8, 2026.
5. Grouvee. “[Your games. Your shelves. Your community.](https://www.grouvee.com/)” Accessed September 8, 2026.
6. Valve. “[IPlayerService Interface](https://partner.steamgames.com/doc/webapi/IPlayerService?language=english).” Accessed September 8, 2026; Valve. “[Steam Web API Terms of Use](https://steamcommunity.com/dev/apiterms).” Accessed September 8, 2026.
