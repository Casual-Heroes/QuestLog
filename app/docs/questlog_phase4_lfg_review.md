# QuestLog Phase 4  -  LFG portability review

Status: Complete August 14, 2026. Root is explicitly deferred and Fluxer is a
dormant best-effort adapter rather than an acceptance requirement.

This review follows the Phase 4 direction in the strategic handoff: make LFG
the flagship portable QuestLog object without turning Discord, Fluxer, Root,
or a web template into the source of truth.

## Product contract

The question QuestLog LFG answers is still:

> Who wants to play this game with me?

QuestLog owns the group, roster, schedule, role selections, status, history,
and public link. Delivery platforms show or interact with that object; they do
not become the authoritative copy.

Local community delivery and QuestLog Network delivery are different actions:

- A normal LFG stays on QuestLog.
- A community-scoped LFG appears on that community's LFG tab and is delivered
  to that community's configured local destination.
- A Network broadcast remains an explicit creator opt-in and may fan out to
  subscribed communities.

## What existed before this pass

- Web create, browse, detail, join, leave, edit, roster roles, calendar, wall,
  community filtering, and stale-group archiving.
- Discord and Fluxer bot delivery queues.
- Rich LFG embed creation and tracked bot message/thread updates.
- Separate Fluxer post and guild-group tables merged into browse responses.
- Community Discord and Fluxer webhook fields used only for Game Nights.
- No explicit web-LFG completion operation; cancellation could incorrectly
  earn the `lfg_completed` Legacy event.
- No QuestLog API capability scopes such as `lfg:read` or `lfg:write`.
- No durable retry queue or owner-readable delivery health.

## Changes in the first pass

### Community page reliability

The community template contained duplicate LFG, Members, and Network tab DOM
trees. Duplicate loader IDs caused the visible LFG spinner to continue after
the request completed. Each tab now has one loader and one result target, with
a regression test enforcing that invariant.

### Canonical community association

The LFG create flow can now select one of the member's communities. Opening
Create LFG from a community preselects that community. The canonical
`WebLFGGroup.community_id` is written and community browse prefers that direct
association while retaining the older creator-membership lookup for existing
records.

### Correct delivery boundary

Creating an LFG no longer invokes the old unconditional global bot fan-out.
Community-local delivery and the explicit Network broadcast endpoint now have
separate responsibilities.

For local delivery:

1. A saved platform webhook is an explicit no-bot override for that platform.
2. Without a saved webhook, QuestLog uses the installed bot's configured LFG
   channel when available.
3. Without either destination, the LFG remains valid and visible on QuestLog.

Webhook URLs are strictly host/path validated and Fernet-encrypted at rest.
Previously saved plaintext values remain readable and are encrypted the next
time the owner saves the integration settings.

### Threads and embeds

Warden remains the richest Discord adapter. It can create a public thread in a
normal text channel, post and pin the embed, and edit that embed as the roster
changes.

A botless Discord webhook can create a thread only when its destination is a
Forum or Media channel. QuestLog sends `thread_name` for that path. If the
destination rejects thread creation, QuestLog retries the same safe embed as a
normal channel message. The UI explains this instead of promising behavior the
Discord API cannot provide.

Tracked webhook messages are edited after joins, leaves, member updates,
group edits, kicks, co-leader changes, completion, and cancellation.

### LFG and scheduled activities are separate products

An LFG is immediate and game-specific: for example, "Space Marine 2 chill
co-op." A scheduled community activity may be a game night, movie night,
watch party, raid, tournament, meetup, workshop, or another planned event.

The owner delivery UI and stored destinations now keep those paths separate:

- LFG destinations receive LFG embeds and roster/status updates.
- Event-announcement destinations receive scheduled-activity cards.
- A scheduled activity can additionally become a native Discord Scheduled
  Event through the installed QuestLog bot, so it appears in Discord's Events
  panel rather than only as a channel message.
- Editing or cancelling the QuestLog activity updates or removes its linked
  Discord event. Discord failures are recorded on the QuestLog activity and
  do not roll back the QuestLog event.

Discord Forum/Media webhooks can start one thread per LFG. Webhooks cannot
create native server Scheduled Events; that action requires a bot token and
the `CREATE_EVENTS` permission.

### Honest lifecycle semantics

The web LFG API now has an explicit lifecycle operation for `started`,
`completed`, and `cancelled`. Completion records `completed_at`; cancellation
does not masquerade as completion and does not grant completion Legacy.
Completion Legacy remains idempotent through the existing reference ID and is
only eligible when the group plausibly ran.

### Canonical links

Touched LFG surfaces and delivery embeds now use the current
`questlog.casual-heroes.com/lfg/` paths rather than historical
`casual-heroes.com/ql/lfg/` links.

### Canonical service and versioned API

LFG validation and lifecycle operations now live in
`questlog_web/lfg_service.py`. Website views call this service instead of
reimplementing create, join, leave, member update, edit, completion, and
cancellation rules.

`/api/v1/lfg/` provides stable serializers, cursor pagination, one error
envelope, scoped Bearer clients, and required idempotency keys for writes.
The first-party scopes are `lfg:read`, `lfg:write`, and the trusted adapter
scope `lfg:act-as`.

The API contract and adapter migration guide live in
`app/docs/questlog_lfg_api_v1.md`.

### Canonical platform creation

New Fluxer dashboard groups create a canonical `WebLFGGroup` in the same
transaction and store their Fluxer origin identifiers on that record. The
Fluxer-specific row remains temporarily for compatibility with the current
dashboard and bot. Browse suppresses that row when the canonical group exists,
so players do not see two groups.

The Discord bot repository is separate from this website repository. Warden
now calls `/api/v1/lfg/` with a scoped client token for canonical create,
join, leave, member updates, lifecycle changes, and deletion. New Discord LFG
business logic must not be copied back into the bot.

Canonical Discord cards expose persistent Join, Leave, Change Class, and
Delete controls. Member actions resolve the linked Discord user to a QuestLog
actor and mutate the canonical group only. Delete is creator-authorized by
QuestLog, cancels the active group, and queues removal of every bound
Discord/Fluxer copy. Warden restores these controls after a restart and adds
them to active cards created before the controls shipped.

### One game-aware LFG configuration

QuestLog now owns a versioned LFG schema for every game. The schema keeps three
different ideas separate so a survival game is never forced into MMO language:

- `member_fields` are questions each player answers about their own setup, such
  as platform, experience, class, job, build, or specialization.
- `group_fields` describe the whole group once, such as activity, server type,
  server information, or party-finder notes.
- `roster_slots` are optional capacity buckets. Palworld can use Combat,
  Gatherer, Breeder, and Builder while V Rising can have no role buckets at all.

Defaults are curated when a game's own mechanics make generic questions
misleading. Remnant II, for example, asks for primary and secondary archetypes
and platform; stores activity, difficulty, and session notes as group details;
and starts from a flexible three-player Damage, Support, and Flexible roster.

QuestLog defaults are the base. A community owner can create a game-specific
override from the community's **LFG Setup** tab without installing Warden.
Warden and future clients consume the resolved QuestLog schema; they do not
invent their own copy of the questions.

Every group freezes the resolved schema at creation. Later community edits only
affect new groups, so old rosters and answers remain understandable. Unknown
legacy values are retained rather than silently dropped.

The Warden migration is additive and reversible:

- `audit_lfg_templates` inventories built-ins, legacy duplicates, table state,
  and groups missing a snapshot without writing.
- `migrate_lfg_templates` previews by default and imports only with `--apply`.
  It never overwrites a community-owner schema. Replaced QuestLog/Warden-owned
  versions are copied to the revision ledger first.
- `backfill_lfg_schema_snapshots` previews by default and freezes historical
  groups only with `--apply`.
- Warden's export contains configuration only - never group members, webhook
  secrets, tokens, or user data.

Production migration result on August 14, 2026: 10 QuestLog defaults, 12
community schemas, 34 frozen group snapshots, no group left without a snapshot,
and 3 archived revisions. One Warden configuration for guild
`1344148178655514718` has no matching QuestLog community; it was reported and
left untouched in Warden rather than guessed or discarded.

### Durable delivery and owner health

Local Discord and Fluxer delivery now goes through an outbox with idempotent
jobs, exponential backoff, stale-worker recovery, and dead-letter status.
Community owners can see recent delivery attempts in Integrations, including
Queued for bot, Delivered, Retrying, Permission missing, and destination
failures, and can retry a failed job. Bot handoff is not reported as Delivered;
the bot must acknowledge the delivery after Discord or Fluxer accepts it.

The supplied systemd timer runs the delivery worker every minute. It must be
installed on the server before automatic retries are operational.

## Phase 4 acceptance review

| Handoff requirement | Status | Evidence / gap |
| --- | --- | --- |
| Stabilize LFG API | Complete | `/api/v1/lfg/` has stable serializers, cursor pagination, consistent errors, idempotent writes, and versioned routes. |
| Clean create/browse/join/update/complete domain operations | Complete for canonical groups | Website and v1 API operations use one service. Legacy Fluxer compatibility routes remain during migration. |
| Separate templates from core LFG logic | Complete | The service resolves a versioned global/community schema and freezes it per group. Website and Warden controls consume that resolved schema. |
| Expose `lfg:read` / `lfg:write` scopes | Complete | First-party token clients and `lfg:act-as` for trusted adapters are implemented. |
| Build Root-native proof of concept | Deferred by product decision | Root is not Phase 4. Its future TypeScript client will call this API rather than porting Python business logic. |
| Keep Discord/Fluxer delivery | Complete | Durable bot/webhook destinations remain. Fluxer dashboard creation is canonical and Warden uses the canonical adapter with persistent message controls. |
| Keep LFG and scheduled-event delivery distinct | Working | Owners configure separate LFG and event webhooks. Scheduled activities can also sync to native Discord Events through the bot. |
| Reliable retry and owner-visible health | Complete | Outbox, retry/backoff, dead-letter state, stale claim recovery, owner status, manual retry, Warden deduplication, and delivery acknowledgements are implemented. The delivery timer is installed and enabled. |

## Phase 4 closure

The canonical API, Discord controls, delivery acknowledgement/deduplication,
retry timer, bot-first/webhook-fallback routing, network delivery, dynamic game
schemas, and owner-visible delivery health are deployed and tested. The focused
Phase 4 suite passes.

Fluxer is no longer a Phase 4 acceptance requirement. Existing compatibility
paths remain available without further investment. Retirement of old
browse-time merges and bot-owned Fluxer tables is post-phase cleanup and must
not block the QuestLog roadmap.

## Required QuestLog bot tightening phase

The bot is an adapter for QuestLog, not a second product with a second copy of
the rules. Before expanding its surface area further:

1. Inventory every Discord command, listener, scheduler, queue consumer, and
   database write. Mark each as canonical, redundant, broken, or obsolete.
2. Route LFG create/join/leave/update/complete operations through the future
   QuestLog LFG service instead of maintaining bot-owned lifecycle logic.
3. Keep only platform work in the bot: Discord permissions, threads, native
   scheduled events, message interaction handling, and presentation.
4. Consolidate duplicate announcements and disable overlapping legacy jobs
   behind feature flags before removal.
5. Add structured delivery results, retry/backoff, idempotency, permission
   diagnostics, and a dead-letter view for owners/admins.
6. Test bot-not-installed, missing-permission, deleted-channel, rate-limit,
   expired interaction, duplicate-delivery, edit, and cancellation cases.

The domain contract is now fixed enough for this separate repository phase to
begin. It is not a Root phase and does not require TypeScript work.

## Tests added or extended

- Unique community-tab loader/result IDs.
- Community ID carried from community page through canonical LFG creation.
- No implicit Network fan-out during normal creation.
- Strict platform webhook validation.
- Encrypted webhook storage contract.
- Forum-thread payload plus text-channel fallback.
- Explicit completion separate from cancellation.
- Independent LFG and event delivery contracts.
- Non-game community activity types and native Discord Scheduled Event payloads.
