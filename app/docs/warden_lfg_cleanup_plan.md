# Warden LFG adapter cleanup plan

This is the dedicated bot-tightening work that follows the QuestLog canonical
LFG service. It is not Root work. The Warden repository remains a separate
deployment and should be changed there, not copied into this website project.

## Audit findings

The current Warden LFG implementation still owns a second copy of the product:

- `cogs/lfg_cog.py` maintains bot-local `lfg_groups` and `lfg_members` rows.
- `_sync_web_lfg_mirror` and several create/join/leave paths write QuestLog web
  tables directly instead of calling the canonical API.
- Creation writes both bot-local records and raw `web_lfg_groups` /
  `web_lfg_members` records.
- Join, leave, delete, component callbacks, and slash commands repeat lifecycle
  rules in multiple places.
- `cogs/network_broadcasts.py` polls pending rows every ten seconds and selects
  rows for deletion before the asynchronous platform send is proven successful.
  A process or platform failure can therefore lose a delivery.
- Old Premium/PRO wording remains in the LFG cog even though the Warden project
  states that bot features are free and premium gates are bugs.
- The command surface contains overlapping LFG, discovery, roster, setup,
  calendar, ranking, and compatibility commands that need an owner decision.

## Target boundary

QuestLog owns:

- LFG identity and public share token
- creation and validation
- roster, roles, and capacity
- schedule and lifecycle
- idempotency and authorization
- delivery job state and owner-visible health

Warden owns only Discord-specific work:

- resolving a Discord account to a linked QuestLog user
- Discord permissions and interaction acknowledgements
- threads, embeds, buttons, and native Scheduled Events
- translating Discord failures into the QuestLog delivery callback

## Migration sequence

1. Create one Warden API client with `lfg:read lfg:write lfg:act-as` and store
   the one-time token only in Warden's secret environment.
2. Add a small typed HTTP adapter in Warden for create, browse, detail, join,
   leave, member update, lifecycle transition, and delivery acknowledgement.
3. Put every new Discord-created LFG through `POST /api/v1/lfg/`. Store the
   returned canonical ID/share token beside the Discord message and thread IDs.
4. Route all button and slash-command mutations through the canonical ID. Use
   unique idempotency keys derived from the Discord interaction ID.
5. Change the queue consumer so it claims work, sends it, then calls the
   supplied `delivery_callback_url`. Never delete or acknowledge a row before
   the Discord request succeeds. Deduplicate by `delivery_job_id` because a
   missing acknowledgement is returned to the QuestLog retry queue.
6. Report `permission_missing`, `destination_missing`, `retrying`, or `failed`
   precisely so community owners see a useful status in QuestLog.
7. Put legacy local writes behind a temporary compatibility flag. Read old
   records only when they have no canonical QuestLog ID.
8. Observe create/join/leave/edit/complete traffic, then stop new bot-local LFG
   writes and remove browse-time merging.
9. Remove Premium/PRO gates and inventory each command as keep, merge, retire,
   or admin-only before deleting any command.

## Required test matrix

- bot not installed
- user not linked to QuestLog
- missing channel or thread
- missing Send Messages, Create Public Threads, or Manage Messages permission
- platform rate limit and transient network failure
- duplicate component interaction and duplicate queue delivery
- bot restart after claiming work
- full group, member leave and automatic reopen
- edit, start, complete, cancel, and delete-channel behavior
- canonical record visible consistently on website, Discord, and Fluxer

The compatibility tables should not be removed until the controlled migration
and observation window proves that no active command still depends on them.
