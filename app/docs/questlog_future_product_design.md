# QuestLog future product design

Status: living product direction. Each section identifies whether it is an
implemented standard, an active direction, or a proposal still under review.

## Product focus and feature lifecycle

Status: active product direction as of 2026-09-08.

QuestLog's primary product is a memory and working space for a player's gaming
journey. The first vertical is Soulslikes, with Elden Ring, Elden Ring Reforged,
and EldenTracker 2.0 proving the complete loop:

```text
open or adapt a build
        -> play and capture trustworthy changes
        -> return to a useful session recap
        -> continue the journey or share a meaningful result
```

The global experience must lead with **My QuestLog** and **SoulsLike Hub**.
Builds, revisions, sessions, collections, boss progress, notes, intelligence,
and creator outputs are connected parts of that journey; they are not separate
feature families competing for equal navigation weight.

`/` remains the public product landing page. **My QuestLog** resolves to the
authenticated `/my-questlog/` workspace, which reuses the personalized member
home state rather than sending a signed-in member to the public landing page.
Guests who request that route are sent through sign-in with the destination
preserved.

### Lifecycle classes

- **Deepen:** My QuestLog, ER/ERR builds and matchups, journeys, collections,
  EldenTracker 2.0, reliable session recovery, useful recaps, and sharing with
  the exact build/session context preserved.
- **Complete selectively:** Mortal Shell 2, Remnant 2, NRFTW, and future
  Soulslike integrations. Capability level and data boundaries must be shown;
  these games do not receive automatic parity work without demand.
- **Maintain and measure:** FFXIV tools and other working game tools with
  meaningful direct or search traffic. They remain reachable and supported,
  but do not compete with the core journey in primary navigation.
- **Contextual support:** LFG, communities, posts, and creator discovery. These
  should attach to a game, build, journey, milestone, or real production task
  wherever possible rather than act as a generic social-network prerequisite.
- **Approved future pillar:** CreatorOS, the journey-to-content operating layer
  connecting sessions, build revisions, creator markers, VODs, ideas, projects,
  publishing, and later performance intelligence. Its activation gates,
  development layers, and free/paid hypothesis are defined in
  `questlog_creatoros_product_roadmap.md`.
- **Hidden and paused:** Indie Heroes is removed from global navigation while
  its routes and existing content remain intact. No major indie-developer,
  survival, or unrelated game-tool expansion proceeds without usage, revenue,
  or a necessary connection to the core journey.
- **Defer:** ARPG Hub, universal telemetry, a full video editor, a generic AI
  chatbot, and every-platform publishing. Grim Dawn or PoE2 may become a later
  vertical only after the Soulslike journey model demonstrates repeat use.

Hidden is not deleted. Before any feature is sunset, QuestLog must review
existing users and content, inbound links, data export/retention, operational
cost, contractual expectations, and redirects. Visibility changes should be
reversible until that review is complete.

### Evidence snapshot behind the first navigation change

Privacy-safe page analytics for the 30 days ending 2026-09-08 recorded 22,582
Soulslike views, compared with 1,503 FFXIV Tools views, 465 LFG views, 226
community views, 77 Indie Heroes views, 66 creator-directory views, and 58
survival views. These are page views rather than retained-user or revenue
figures, but the difference is large enough to stop presenting all areas as
equal product pillars. FFXIV's meaningful search traffic is why it is being
maintained rather than treated as an immediate sunset candidate.

### Development gate

A proposed feature family must do at least one of the following before major
implementation begins:

- remove friction from the core journey loop;
- improve accuracy, continuity, recovery, accessibility, or interpretation;
- produce an observed creator workflow benefit people repeatedly use;
- demonstrate material usage or revenue that justifies its maintenance cost.

The default response to weak return use is investigation, simplification, or
repositioning - not another feature family.

### Global navigation architecture

Status: implemented product standard as of 2026-09-08.

- The desktop top bar is a utility layer: QuestLog identity, current page
  context, global game search, one context-relevant shortcut, notifications,
  creation, and account controls.
- The sidebar is the complete navigation directory. The top bar must not repeat
  its destination tree or add another generic “More” catalogue.
- Page headers own actions unique to that page. High-value cross-page actions
  may appear in the top bar only when they are relevant to the current context.
- Mobile uses a compact current-page title and the five-item bottom navigation;
  the drawer remains the complete directory.
- A retained feature must have an understandable route from the surface where
  its need occurs. For example, “What Should I Play?” is reachable directly
  from My QuestLog and My Games, not only through game discovery.
- “Find a game” means a title/metadata search across QuestLog's complete game
  catalogue. It must not silently default to a social subset such as Play
  Together. People search remains a separate Find Gamers task. Steam and IGDB
  may enrich catalogue records, but the interface must say when a search is
  local rather than implying a live third-party lookup.
- Discovery lanes such as Popular and Play Together are filters over the
  current catalogue results. If a lane preserves a search term, that term must
  remain visible with an obvious way to clear it.

### Sunset review queue

No item in this queue is approved for deletion. Each must first be reviewed for
signed-in and repeat use, content ownership, inbound links, maintenance cost,
storage and export requirements, revenue/community obligations, and redirects.
The available outcomes are keep, merge, hide, archive read-only, redirect, or
delete after those obligations are satisfied.

- SteamQuest is retained as a My Games utility. Low raw traffic is not a
  sunset signal while Steam-link eligibility and outcome events are this
  limited; lead with the compact “What Should I Play?” promise, instrument the full
  funnel, and run the bounded proof test defined in
  `questlog_feature_portfolio_deep_review.md` before reconsidering placement.
- Games We Play is a merge candidate, not a deletion candidate. Preserve its
  Casual Heroes community identity while consolidating it into a clearer
  Play Together/community experience. Keep Hosted Games as the canonical
  server-detail utility and Survival Hub as a lightweight vertical entrance.
- Generic leaderboards and giveaways that are not attached to a journey or an
  active Casual Heroes community obligation.
- Duplicate discovery and feed destinations that perform the same job.
- Generic creator discovery as a promoted product pillar; this is distinct from
  CreatorOS. CreatorOS is an approved future journey-to-content workflow, while
  a standalone directory of social links is not the product strategy.

The next proof cycle is ER/ERR-specific: open or adapt a build, preserve it,
start a journey, capture a trustworthy session, return to a useful recap, and
share the exact result. Instrument first useful action, draft recovery, build
save, journey start, second real session, recap view, and artifact sharing. Test
refresh, authentication return, mobile, keyboard use, restart, and interrupted
synchronization without live coaching before expanding the portfolio.

## Selection controls

Status: implemented product standard.

Searchable comboboxes are the permanent QuestLog pattern for dropdowns with
several choices. A standard single-select control is progressively enhanced
when it contains three or more options, including options populated after page
load. Important smaller controls may opt in with `data-combobox`. A native
select is allowed only as a deliberate exception marked `data-native-select`.

The original select remains the form and application source of truth. Choosing
an item through the combobox must update that select and dispatch its normal
change event so calculators, saved builds, validation, and accessibility do not
develop a second state model. Every combobox must support search, keyboard
navigation, a visible focus state, a no-results state, and viewport-bounded
mobile rendering.

## Canonical builders and matchup inputs

Status: required product standard.

QuestLog must not create one-off builder pages. Every supported game uses the
canonical `/soulslike/builder/?game=<game_key>` entry point and the shared game
selector. A game may render a specialized workspace underneath that entry point,
but it may not introduce a second public builder route or a shortened selector.

Every boss or encounter matchup must offer both input modes on the same page:

- **Manual Mode (No Build)** compares the encounter without silently applying
  saved character, equipment, or conditional bonuses.
- **Saved Build** applies the player's actual supported build inputs and clearly
  identifies which build is active.

Manual mode must remain useful for guests and players who have not saved a
build. Saved-build mode must not overwrite the saved build while testing a
matchup. New game integrations must include both modes and regression coverage
from their first matchup implementation.

Manual mode is an encounter sandbox, not a second full builder. It may expose
the smallest useful inputs, such as a weapon, level, damage lane, or relevant
attributes, and must state which build bonuses are absent. Complete loadout
editing remains in the canonical builder. The matchup page links there when a
player wants calculations based on a full build.

Matchup language must follow the available inputs. Manual mode may describe an
encounter lane as favored, neutral, or resisted and may show a clearly labeled
base projection. It must never label equipment a strong or good *build fit*
when no build is selected. Saved-build recommendations compare a candidate by
replacing its matching slot and reporting the calculated delta against the
equipped baseline. Direct hits, weakspots, criticals, mods, statuses, stagger,
and sustained output remain separate metrics; they are not collapsed into an
invented universal score. Runtime-gated mitigation, proc order, uptime, or boss
mechanics must remain visibly excluded until validated for that game version.

"Saved Build" permanently means the complete deterministic loadout, not just
attributes plus one weapon. A matchup must carry every supported calculation
input from the canonical builder: equipped weapon paths and levels, calculable
armor passives and equipment weight, talismans, active deterministic Physick
effects, and encounter-appropriate progression such as Scadutree Blessing for
Shadow Realm bosses. Game-specific systems - including Reforged Fortunes,
Binding Runes, Enkindling, and Curios - follow the same rule. Any selected system
without a verified deterministic effect contract remains visible as an explicit
calculation boundary; it must never be silently ignored or guessed. Alternative
weapons replace one selected slot, and effects belonging to another weapon slot
must not leak into that candidate.

Saved-build summaries must also expose the equipped armor package even when it
does not increase attack power: every piece, total weight, total poise, combined
armor damage negation by damage type, and summed resistance values. Armor-piece
negation combines multiplicatively rather than being added. Sheet-safe armor
attributes and resources may feed the calculation; conditional, move-specific,
or spell-family passives remain visible and explicitly unscored. Armor damage
negation must not be mislabeled as character flat Defense, which is a separate
level-and-attribute calculation.

Matchup summaries are a player-facing surface, not a regulation-data inspector.
Internal Param names, duplicate per-status resistance fields, raw multiplier
notation, and irrelevant PvP variants must not leak into boss-matchup copy.
Effects use familiar game terms and percentages, while any unresolved activation
condition is labeled conditional and remains outside the calculated hit.
Known role-gated effects are not labeled inactive merely because they affect a
different combat meter. For example, melee stance-damage bonuses appear as
active beside the boss stance threshold. Hits-to-break are shown only when the
selected move has verified base stance damage; weapon attack rating is never
used as a substitute.
The offensive matchup groups stance-break estimates by attack family - normal,
heavy/charged, jumping, skill, and spell - and keeps that section outside the
armor-defense panel. Each row identifies the exact move or hit used. A missing
move-level extraction is shown as unavailable, never replaced with a generic
weapon-class guess.

For Elden Ring weapon attacks, stance damage is a separate regulation-derived
calculation: weapon base stance × the weapon's stance-specific reinforcement
rate × the selected move's stance multiplier, plus any flat move stance value;
the active build's verified stance multiplier is applied after that. Hits to
break are the boss threshold divided by that active per-hit value, rounded up.
Source and calculation versions must be shown when they do not match. Skills
and spells are calculated only after their complete Behavior/Bullet projectile
and multi-contact chain is resolved. A multi-contact result must say that it
assumes every listed contact lands; it cannot be presented as guaranteed output.

## Profile-first journeys

The permanent link people share should identify the person, not one run:

```text
/@ryven
```

Individual public journeys live beneath that profile:

```text
/@ryven/radahn-fantasy
```

Existing internal session identifiers and compatibility routes remain stable.
Public aliases do not replace relational IDs, session tokens, desktop tracker
identifiers, or overlay identifiers.

### Agreed behavior

- A user may intentionally have multiple active runs at the same time, including
  private, practice, challenge, and streaming runs.
- A run appears as the profile's featured journey only after the user explicitly
  selects it. There is no automatic newest-run fallback.
- If no run is featured, the profile has no featured-journey card. Other public
  active runs may still appear under Active Journeys.
- Private runs never appear to visitors and cannot accidentally be featured.
- Selecting a new featured run replaces the previous selection; unfeaturing a
  run leaves the featured area empty.
- The canonical public handle follows the user's current username.
- Previous handles remain reserved to that account and permanently redirect to
  the current handle so old shared links continue to work.
- A run title is separate from its build name. Changing the title does not
  automatically change its established public slug.
- Run slugs are unique per user, not globally.

## Twitch Panel Extension

The long-term Twitch link remains the user's permanent QuestLog profile. A
Twitch Panel Extension can additionally display the explicitly featured public
journey and update while the run is active.

### Panel behavior

- Resolve the QuestLog account using Twitch's stable numeric broadcaster ID,
  never the broadcaster's changeable Twitch username.
- Display only the explicitly featured public journey.
- When nothing is featured, show a neutral "No journey currently featured"
  state and a link to the user's QuestLog profile.
- If a featured run becomes private, stop serving it to the extension
  immediately.
- Distinguish stream state from run state: Live, Journey Active / Stream Offline,
  Paused, and Completed are different conditions.
- Keep version one read-only unless viewer interaction is separately designed,
  threat-modeled, and approved.

### Data flow

```text
EldenTracker / QuestLog web controls
                |
                v
       QuestLog authoritative state
                |
                +-- initial sanitized snapshot
                |
                +-- compact Twitch Extension PubSub updates
                                |
                                v
                       Twitch panel viewers
```

- The Extension Backend Service validates Twitch's signed Extension JWT and
  uses its channel/broadcaster identity to resolve the QuestLog account.
- The panel receives sanitized, read-only state. Session write tokens, listener
  API keys, overlay tokens, and other capabilities are never sent to viewers.
- Load one complete snapshot when the panel opens or becomes visible.
- Push compact updates after deaths, boss changes, collection changes, rage or
  streak changes, session state changes, and featured-run changes.
- Periodically resynchronize a full snapshot to recover from missed events.
- Do not make every viewer poll the normal tracker API.

### Candidate version-one panel content

- Journey title, game, and mode
- Live / active / paused / completed state
- Total and current-session deaths
- Current boss and boss-attributed deaths
- Boss progress
- Current streak and Tarnished Fury state
- Collection progress
- Link to the full public journey/profile

### Delivery stages

1. Ship the permanent profile and public journey aliases.
2. Create a Twitch Hosted Test panel for a Casual Heroes test channel.
3. Add broadcaster configuration and QuestLog account linking.
4. Add initial snapshot loading and real-time PubSub updates.
5. Test with several consenting Casual Heroes streamers.
6. Complete Twitch review materials and submit the public Panel Extension.
7. Consider a separate video-component extension only after the panel is stable.

Official Twitch references:

- https://dev.twitch.tv/docs/extensions/
- https://dev.twitch.tv/docs/extensions/designing/
- https://dev.twitch.tv/docs/extensions/required-technical-background/
- https://dev.twitch.tv/docs/extensions/life-cycle

## Image-optional game builders

Future builders, including a rebuilt Remnant 2 builder and possible Lies of P
support, are text-first and image-optional. The ER/ERR presentation is the safe,
functional baseline: original factual descriptions, statistics, mechanics,
acquisition information, filtering, comparison, and original interface design.

### Media rules

- A builder must remain complete and usable without publisher-owned images.
- Use original generic category artwork or icons that do not reproduce a
  recognizable game asset or item design.
- Do not scrape or extract wiki screenshots, game textures, inventory icons,
  logos, audio, artwork, or promotional assets merely because attribution is
  available.
- A wiki's general content license does not automatically cover files identified
  as publisher copyright or other third-party material.
- Official media-gallery availability is not treated as redistribution
  permission without applicable license language or written authorization.
- Real item images may be added individually only after their rights basis and
  required notices have been reviewed and recorded.

### Image provenance record

An image-capable implementation should track at least:

```text
item_id
image_url or storage_key
rights_holder
source_url
license_identifier
license_notice
permission_reference
captured_by
reviewed_at
rights_status
content_hash
```

Only an approved rights status renders publicly. Missing, pending, rejected, or
expired records fall back to the text-first card and original category artwork.
Publisher-specific permissions can therefore be added later without redesigning
the underlying builder.

Official publisher references reviewed during this design discussion:

- https://www.arcgames.com/en/games/remnant-ii/media
- https://account.arcgames.com/en/about/terms
- https://www.neowiz.com/en/media/press-release-detail/3344

## Survival game hubs and Realm pages

Status: future product design. This is not a current product promise.

The existing Survival Hub remains the parent destination. Every supported
survival game may have its own child hub beneath it, following the current
Survival Hub and Palworld pattern. Games We Play remains the administrative
source that controls which hosted games appear publicly.

Each child hub can use a shared Realm foundation for:

- Live server state and player count
- Uptime, server version, and public connection information
- Last successful world save and save freshness
- Last successful backup and backup health
- Next scheduled backup and restart
- Recent joins, leaves, crashes, restarts, and updates when reliable data exists
- LFG groups, scheduled game nights, community links, and Realm goals
- Game-specific statistics and tools

Palworld keeps its snapshot analytics as a game-specific module. Enshrouded can
add world information, save health, reliable log events, and manually managed
community progression goals when that work is prioritized. Other survival
games can add their own modules without creating a disconnected product.

Public pages may expose server health, player counts, schedules, and community
activity. CPU, memory, filesystem paths, credentials, raw logs, and server
controls remain restricted to authorized administrators.

## Future FFXIV community expansion

Status: product backlog. These ideas are not live features or promised release
items.

QuestLog can expand its existing FFXIV tools by connecting them to the site's
profiles, LFG, calendar, communities, and creator systems. The experience should
remain open to all FFXIV players while allowing the Casual Heroes Free Company
to be featured as one available community.

### Recommended order

1. FFXIV player finder
   - Lodestone character, data center, world, languages, and time zone
   - Playstyle, preferred jobs and content, and typical availability
   - Looking-for intent such as friends, static, Free Company, or casual groups
   - Recruitment availability and preferred contact method
2. FFXIV events and LFG presets
   - Dungeon, trial, raid, alliance raid, savage, ultimate, treasure map, deep
     dungeon, field operation, PvP, crafting, roleplay, and other activities
   - Data center, world, job or role, start time, duration, and recurrence
   - Personal views for listings and registrations
3. Expanded FFXIV community directory
   - Free Companies, cross-world linkshells, statics, social groups, raiding
     groups, roleplay groups, and Discord communities
   - Recruitment status, data center, world, schedule, focus, and application
     requirements
4. Housing showcase
   - Personal homes, apartments, Free Company estates, venues, and photo studios
   - Scheduled venue events connected to the QuestLog calendar
   - Keep this separate from the existing housing availability tool
5. Unified FFXIV discovery page
   - Players, creators, communities, upcoming events, Free Company recruitment,
     job guides, and existing FFXIV tools in one destination

### Product and data boundaries

- Reuse QuestLog profiles, LFG, calendar, communities, feed, and creator tools.
- Do not build a duplicate shoutbox or a second social feed.
- Do not copy third-party prose, visual design, or member data.
- Use public or authorized FFXIV data sources and include required attribution
  and license notices.
- Introduce these features gradually, starting with player discovery and FFXIV
  LFG presets before adding more specialized directories.
