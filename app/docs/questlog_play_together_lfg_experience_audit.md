# Play Together and LFG experience audit

Status: current-state audit and target-design proposal, 2026-10-03. This audit
does not authorize replacement of the canonical LFG domain, API, delivery, or
permission rules.

Parent controls:

- `questlog_redesign_audit_and_change_control.md`
- `questlog_phase4_lfg_review.md`
- `questlog_lfg_api_v1.md`
- `questlog_my_questlog_and_navigation_audit.md`

## Independent verdict

QuestLog's LFG foundation is substantially stronger than its current player
experience. The product already owns a canonical group, roster, schedule,
lifecycle, frozen game-specific schema, public link, community delivery, and
explicit QuestLog Network broadcast. Those mechanics should be preserved.

The interface still presents LFG as a collection of older utility pages. Browse
is dense, creation exposes almost every advanced choice at once, group detail
mixes the core decision with a large discussion system, and My Groups is
organized around database ownership rather than what the player needs to do.
The result is capable but hard to scan.

The next redesign phase should make **Play Together** the product surface and
LFG groups its primary working object.

## Product job

Play Together should answer four questions quickly:

1. What are we doing?
2. When are we playing?
3. Who is the group for and what is still needed?
4. What should I do next?

The default path is game-first and goal-first. Advanced roster, community,
delivery, and voice settings remain available when they matter.

## Working mechanics that must remain intact

- `WebLFGGroup` remains the canonical QuestLog group.
- `lfg_service.py` remains the owner of validation and lifecycle changes.
- The versioned game schema remains the source of member questions, group
  questions, and optional roster slots.
- Public browse and detail remain readable without an account.
- Creating, joining, leaving, editing, and lifecycle mutations retain their
  current authentication, verification, ownership, CSRF, and rate limits.
- Open, full, started, completed, and cancelled remain distinct states.
- A community destination and QuestLog Network broadcast remain separate
  choices. Network broadcast is always explicit.
- Discord and Fluxer remain delivery adapters rather than alternate sources of
  truth.
- Existing share tokens, delivery jobs, retry behavior, and schema snapshots
  remain valid.
- LFG and scheduled community activities remain separate products.

## Current experience findings

### 1. Play Together is still fragmented

Browse Groups, My Groups, Calendar, Find Players, and Create Group behave as
separate utilities. The approved navigation direction says Play Together owns
Groups, Players, Schedule, and My Activity, but the page family does not yet
share that shell or hierarchy.

Target:

- one Play Together header and shallow local navigation;
- `Groups` for finding an active or upcoming group;
- `Players` for finding people before a group exists;
- `Schedule` for chronological plans;
- `My Activity` for groups the member created, joined, or completed;
- one contextual `Start a Group` action.

### 2. Browse cards expose too much implementation detail

The current browse template is more than two thousand lines and renders full
member and role structures, management controls, source-specific instructions,
and compatibility behavior directly in each result. This makes a result card
behave like a condensed detail page.

A browse card should prioritize:

- game cover and canonical game name;
- objective or activity;
- now, starting time, and viewer-local timezone;
- platform and communication expectation;
- open seats and any truly required roster slot;
- creator or home community;
- one primary action: `Open Group` or `Join Group` when joining is simple.

Full rosters, co-leader tools, edits, delivery status, discussions, and source
adapter controls belong on group detail or My Activity.

### 3. Discovery is global-first instead of relevance-first

The normal browser loads a recent global set and performs several filters in
the client. A relevant group can therefore fall outside the initial result
limit. The page also merges canonical groups with legacy adapter records, which
adds presentation branches that players should not need to understand.

Target browse lanes:

1. `For Your Games`, using explicit favorites, Play Together games, current
   Journey, and recent play context;
2. `Starting Soon`;
3. `Active Now`;
4. `Your Communities`;
5. `All Groups` with server-side filters and pagination.

Every personalized lane must have an evidenced match. Global fallback results
remain useful, but must be labelled as broader discovery. Legacy adapter rows
may remain behind the API compatibility layer without changing the visual card
contract.

### 4. Group creation is capable but front-loads complexity

The form exposes game selection, title, description, game-specific fields,
group size, timing, roles, voice, invite links, home community, and Network
broadcast as one long page. The current Journey handoff carries only a game
query. It does not carry the Journey, objective, platform, time, or group need.

Target creation sequence:

1. **Goal**: game, activity or objective, and a generated editable title.
2. **Time and platform**: play now or schedule, viewer timezone, duration,
   gaming platform, and communication preference.
3. **Group needs**: size and only the fields or roster slots required by the
   resolved game schema.
4. **Visibility**: QuestLog, optional home community, and explicit optional
   Network broadcast.
5. **Review**: a compact preview of the exact group card before creation.

Advanced voice links, server invites, role composition, and delivery choices
should use progressive disclosure. They are not removed.

### 5. Journey-to-group needs an explicit contract

Creating a group from a Journey should be additive and permission-aware. The
handoff should carry:

- canonical game identity;
- Journey ID owned by the member;
- the selected public-safe objective or an explicitly approved text snapshot;
- platform when known;
- proposed schedule and duration when chosen;
- a return link to the Journey for its owner.

Private objective text must never become public merely because the member
opened group creation. The creator must preview and approve the public group
text. The group remains independently useful if the Journey is later private,
completed, or deleted.

This requires an audited association or snapshot contract before database
changes. Query-string text alone is not sufficient authority.

### 6. Group detail does not lead with the decision

The detail page contains the necessary group information, roster, join flow,
management, and discussion, but the main decision is diluted.

Target detail hierarchy:

- game, objective, status, time, platform, and seats;
- one state-aware primary action;
- roster and required slots;
- description and expectations;
- discussion;
- creator management and delivery health in a secondary owner area.

On mobile, the state-aware primary action should remain easy to reach without
duplicating conflicting actions.

### 7. My Groups is ownership-first instead of action-first

`Groups I Created` and `Groups I Joined` reflect storage relationships, not the
member's next action.

Target My Activity lanes:

- `Needs Your Attention`;
- `Playing Now`;
- `Upcoming`;
- `Created by You`;
- `History` for completed and cancelled groups.

Creator and joined status remain visible inside each card and available as
filters.

### 8. Terminology and copy need consolidation

- `Play Together` is the product area.
- `Group` is the player-facing object.
- `LFG` may remain in technical, API, bot, or compact gaming contexts, but it
  should not force new visitors to translate the interface.
- `Group` replaces `crew` throughout this surface.
- Copy should describe a real group or honest empty state. It must not imply
  activity, personal matching, or delivery that did not occur.

## Recommended implementation order

1. Document and test one Play Together information architecture.
2. Create a shared Play Together shell for Groups, Players, Schedule, and My
   Activity without changing routes or permissions.
3. Define one compact canonical group-card view model across web and adapter
   sources.
4. Redesign Browse around relevance lanes, server-side filtering, and the new
   card.
5. Redesign Create Group as the five-step progressive flow while submitting to
   the existing canonical service.
6. Define and implement the audited Journey/objective association contract.
7. Redesign group detail around the join decision, roster, and discussion.
8. Replace ownership tabs in My Groups with action-oriented My Activity lanes.
9. Align Calendar with the shared shell while preserving the distinction
   between groups and community activities.
10. Validate guest, unverified, verified, creator, joined-member, co-leader,
    community-owner, moderator, and adapter-origin cases on desktop and mobile.

## Acceptance measures

- group browse to detail open rate;
- detail to join conversion;
- creation completion and abandonment by step;
- time from Create Group entry to successful creation;
- groups created from a Journey or objective;
- groups that reach two or more members;
- scheduled groups that reach `started` and `completed` honestly;
- repeat Play Together use within seven days;
- delivery failure rate kept separate from valid QuestLog group creation.

## Release boundary

This experience overhaul must not require replacement of the canonical LFG
service, v1 API, frozen schema snapshots, delivery outbox, or adapter bindings.
Any new Journey association requires its own migration, privacy review,
ownership tests, and rollback plan before implementation.

## Implementation checkpoint: 2026-10-03

The owner approved the experience overhaul while preserving the canonical LFG
service, routes, schemas, permissions, lifecycle transitions, community
delivery, Network broadcasting, and Discord and Fluxer adapters.

Implemented in this phase:

- one shared Play Together shell with Groups, Players, Schedule, and My
  Activity;
- one global Play Together navigation entry, with deeper destinations kept in
  local navigation;
- compact group cards and honest For Your Games, Starting Soon, Active Now,
  Your Communities, and All Groups lanes;
- a five-step creation flow for Goal, Time, Needs, Visibility, and Review;
- explicit duration and timezone capture through the existing canonical
  creation endpoint;
- action-oriented My Activity lanes;
- a decision-first group detail summary with activity, origin, time, duration,
  platform, seats, and a state-aware action;
- a privacy-safe Journey handoff that verifies Journey ownership, preselects
  the canonical game, and offers objective text for explicit review and copy;
- player-facing use of Group instead of crew across the redesigned surface.

The Journey handoff intentionally does not persist a Journey foreign key on a
group. That association remains behind the documented migration, privacy,
ownership-test, and rollback boundary. No private objective is copied or
published merely by opening group creation.

Automated validation completed on 2026-10-03:

- Django system check completed with only the existing admin-tools template
  loader warning;
- 142 focused Play Together, LFG lifecycle, LFG schema, community, My
  QuestLog, and shared-navigation tests passed;
- Python compilation and `git diff --check` passed;
- redesigned player-facing templates contain no use of `crew` and no newly
  added em dash characters.

Live browser review remains required after the authorized application reload,
including desktop, mobile, keyboard, guest, member, creator, joined-member,
co-leader, community-owner, and adapter-origin flows.

## P1 discovery and creation correction: 2026-10-03

The owner approved the four P1 corrections identified in the usage review.

Implemented decisions:

- the primary Groups browser now requests canonical QuestLog groups through a
  server-filtered and server-ranked discovery mode;
- game, status, time, community, sort, relevance lane, count, and pagination
  are resolved before records are returned to the browser;
- discovery uses 24-card pages with an explicit next-page control, so relevant
  groups are no longer limited to the newest 100 records;
- legacy adapter aggregation remains available through the compatibility API,
  but does not cap or reshape canonical Play Together discovery;
- `Needs Your Attention` is renamed `Action Needed`, because membership or
  ownership alone is not an action;
- `Action Needed` requires a concrete reason, currently an overdue lifecycle
  decision, a start within two hours, a full roster ready to start, or open
  seats within 24 hours of the scheduled start;
- gaming platform, voice service, and communication preference are validated
  independently and stored in the canonical frozen group configuration;
- `voice_platform` remains a compatibility mirror for existing clients and
  delivery adapters;
- browse cards, review, and group detail present gaming platform separately
  from the voice and communication expectation;
- create-flow validation and server errors use an accessible inline summary
  and field messages instead of browser alerts;
- successful creation with a delivery warning remains a successful canonical
  group creation and announces the warning before opening the group.

The existing group, roster, lifecycle, permission, community delivery,
QuestLog Network, schema snapshot, and adapter contracts remain unchanged.

P1 validation completed with 97 focused Play Together, schema, lifecycle, and
community regression tests passing. The discovery list bulk-loads frozen
group configuration so the new platform fields do not add a query per card.

## Usability and comprehension follow-up: 2026-10-03

This review traced the public browse, Players, Schedule, group creation, group
detail, and My Activity paths against the approved product job. The shared
Play Together shell and compact card hierarchy are a clear improvement, but
the interface is not yet fully trustworthy as a task system.

### What a member can understand now

- Groups, Players, Schedule, and My Activity are presented as one product area.
- Browse cards answer game, goal, time, openings, source, and primary action
  without reproducing the full detail page.
- Creation delays role, delivery, and visibility choices until after the goal.
- Group detail leads with the join or management decision before discussion.
- My Activity separates present, upcoming, created, and historical work.

### Priority behavior gaps

Items 1 through 3 below are the source findings resolved by the P1 correction
above. Item 4 remains the next data-model improvement, and item 5 is already
resolved by the Schedule correction documented in this audit.

1. Browse requests only the newest 100 canonical groups, then calculates
   personalized lanes and most filters in the browser. A relevant group can be
   omitted before matching occurs. Game, community, time, status, lane, and
   pagination must move into a server-side discovery contract.
2. `Needs Your Attention` currently includes every active group created by the
   member. It does not yet prove that an action is required. Attention must be
   based on explicit evidence such as a pending request, roster gap near start,
   full group awaiting start, delivery failure, or overdue lifecycle action.
3. Gaming platform is not a universal group field. For some games it is a
   schema answer, while the compact card may fall back to a voice provider.
   Gaming platform and communication method must be separate canonical display
   values.
4. The card activity summary is inferred from member answers or the free-form
   description. A stable group-level objective or activity snapshot is needed
   so browse does not depend on arbitrary roster order.
5. The public Schedule correctly includes Network groups and discoverable
   community events, but previously omitted a signed-in member's own local
   groups. The first correction now includes scheduled groups the member
   created or joined without exposing those groups to other viewers.

### Comprehension and accessibility gaps

- Players still contained the legacy label `Browse Gamers`; it now uses
  `Browse Players`, and the game panel is named `Find Players by Game`.
- The creation review previously hid the Network broadcast decision. It now
  distinguishes the home destination, voice requirement, and explicit Network
  broadcast state.
- Dynamic browse and My Activity results now expose polite loading state to
  assistive technology. My Activity lanes and creation progress now expose
  their selected or current step state.
- Browser alerts were replaced by inline errors tied to their fields and a
  page-level error summary in the P1 correction above.
- Browse, detail, and My Activity still depend on post-render API requests for
  primary content. Server-rendered initial results should be evaluated after
  the server-side discovery contract is defined.

### Approved next implementation order

1. Define server-side lane, filter, count, and cursor semantics without
   replacing the canonical LFG service.
2. Define evidence-backed attention reasons and show the reason on each My
   Activity card.
3. Add canonical gaming-platform and group-objective display fields with a
   compatibility adapter for existing groups and frozen schemas.
4. Make Players default to evidenced matches for signed-in members while
   keeping broader discovery available and honestly labelled.
5. Replace creation alerts with accessible inline validation and preserve
   focus through each step.
6. Measure browse-to-detail, detail-to-join, creation completion, and repeat
   seven-day use after the behavior changes are live.

## Getting Started reconciliation: 2026-10-03

The guide now teaches the current product model instead of the older utility
list. My QuestLog is the return point, a Journey owns the current objective and
next step, a Build is optional supporting work, Game Hubs expose only ready
game-specific tools, and Play Together owns Groups, Players, Schedule, and My
Activity. Group creation explains its five decisions and the independent home
community and QuestLog Network choices. Labs is documented as a separate,
access-controlled experimental workspace rather than a normal onboarding path.
