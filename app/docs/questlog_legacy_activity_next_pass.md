# QuestLog Legacy gate and activity-event next pass

Status: implementation decision and next-pass design, August 13, 2026.

## Community creation decision

Creating a public community is a community-building action. It affects discovery,
invitations, LFG, events, and other real players, so it should not be available
to a brand-new account by default.

The first rule is:

- the QuestLog account must be verified;
- the account must have at least 100 Legacy;
- administrators and moderators have a support bypass;
- existing communities remain manageable through their management endpoints;
- the API is authoritative and returns the member's score, requirement, and
  remaining amount when creation is locked.

The threshold is configured by `COMMUNITY_CREATION_MIN_LEGACY` and defaults to
100. This is intentionally below Ranger (500). At the time of the decision, the
aggregate live distribution was:

- 46 active accounts;
- 8 at 10+ Legacy;
- 7 at 25+;
- 4 at 50+;
- 2 at 100+;
- 1 at 250+;
- 0 at 500+;
- maximum score: 405.

Both existing community owners were already above 100. Setting the first gate
at Ranger/500 would have made the feature impossible for every current member,
including established owners. The 100-point threshold is strict today and
attainable through real participation. Revisit it after Legacy earning is fully
inventoried and members have had a fair chance to build history.

This is an honest progression unlock, not paid access, a hidden moderation
score, or manufactured scarcity. The Legacy page and Communities UI must always
state the rule and show progress toward it.

## Phase 3 implementation completed in this pass

1. The XP and Legacy call sites were inventoried. Four live calls that were
   silently configured as unknown actions were restored: Remnant 2 build save,
   Remnant 2 run complete, FFXIV guide publish, and FFXIV guide comment.
2. Award writes now serialize on the member row before duplicate and daily-cap
   checks. Steam achievements, Steam hours, Steam launches, and QuestChat use
   durable evidence references so retries do not create another award.
3. Historical action names now map to a canonical, player-readable activity
   taxonomy without requiring a destructive ledger migration.
4. XP destination delivery to Discord/Fluxer is a best-effort adapter outside
   the authoritative award transaction. A delivery failure cannot erase XP.
5. The Legacy page includes a private "Why you earned it" ledger showing the
   readable reason, source, amount, and time without exposing provider payloads
   or internal reference IDs.
6. Administrators have an audited, one-time XP/Legacy reversal endpoint. A
   read-only `audit_activity_events` management command reports unconfigured
   literal calls, calls without an explicit reference, missing refs in existing
   ledgers, and duplicate evidence groups.

The first live repair preserved the historical 1,193 unreferenced XP rows,
reversed only seven proven duplicate daily visits, installed a daily integrity
check, and recorded the dynamic provider contract inventory. The post-repair
check passes with zero active duplicate groups.

The configured-action list remains larger than the directly called web list by
design: game server, Discord, Fluxer, and dynamically mapped FFXIV/7DTD events
arrive through adapters. The audit identifies these for human review; it does
not incorrectly delete them merely because static analysis cannot see a literal
call.

## Reward decisions completed in this pass

- Paid subscriptions no longer multiply earned XP or award subscription XP.
- Normal XP-to-HP conversion and level-up HP remain.
- Levels 5, 10, 25, 50, 75, and 99 now have meaningful one-time HP bonuses.
- Legacy milestones at 100, 500, 2,000, 7,500, and 25,000 now pay 100, 500,
  1,500, 5,000, and 15,000 Hero Points. Established members receive any
  missing milestone payout, including increases to a prior payout,
  idempotently on their next legitimate Legacy event.
- Legacy now unlocks transparent, enforced benefits: one public community at
  100 Legacy, larger Hero Point payouts, visible Legacy marks, public Legacy
  Hall recognition, and longer posts at later milestones.
- Administrators/moderators retain a support bypass for community slots.
- Regular members never unlock extra community slots. One well-kept community
  is more valuable than rewarding members for opening several abandoned ones.
- Existing paid publishing convenience is retained, but it does not multiply
  XP or Legacy.
- Flair ownership, flair awards, Flair Shop behavior, and flair presentation
  were deliberately left unchanged.

These are useful rewards rather than purchased reputation. They follow the
handoff's rule that XP reflects activity and Legacy reflects durable impact.

## What the strategic handoff says comes next

The completed onboarding/repositioning and first Connected Accounts pass move
the roadmap to Phase 3: formalize activity and events. The community unlock is
a useful first consumer of that work, but it does not settle the overall
reputation model; the handoff explicitly leaves that model open.

The implemented sequence was:

1. Inventory every XP and Legacy trigger across web, Discord, Fluxer, game
   servers, scheduled jobs, and manual/admin actions.
2. Record which triggers are live, duplicated, unreachable, spoofable, or
   missing an idempotency key.
3. Define canonical domain events such as `lfg.completed`, `post.liked`,
   `community.member_joined`, `run.completed`, and `build.published`.
4. Separate event creation from delivery. Discord, Fluxer, web notifications,
   feeds, analytics, XP, and Legacy become subscribers/adapters rather than each
   feature inventing the activity independently.
5. Give members a readable "why I earned this" history with source, action,
   amount, and time. Do not expose private payloads or secret provider data.
6. Add idempotency, daily caps, reversal/audit behavior, and aggregate tests
   before expanding the list of rewards or unlocks.

After that foundation, Phase 4 can make LFG the flagship portable object and
Phase 5 can strengthen XP and Legacy with trustworthy attribution and permanent
milestones. This order follows the handoff without freezing it: implementation
evidence should continue to be written down whenever it changes the best path.
