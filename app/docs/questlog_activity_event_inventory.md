# QuestLog activity, XP, and Legacy inventory

Status: Phase 3 baseline recorded August 13, 2026.

## Current shape

QuestLog has one authoritative XP ledger (`web_xp_events`), one authoritative
Legacy ledger (`web_legacy_events`), and derived Hero Points. Historical action
names remain in those ledgers so existing history is preserved. The presentation
layer maps them to stable domain language such as `run.completed`,
`build.created`, `lfg.completed`, and `identity.game_connected`.

There are currently 66 configured XP actions and 49 configured Legacy actions.
Static inspection finds 45 direct calls with literal action names. No direct
literal call is unconfigured and every direct literal call supplies a durable
`ref_id`. Dynamic provider mappings are intentionally reviewed separately.

## Producers

| Producer | Evidence | Progression |
| --- | --- | --- |
| QuestLog web/social | Post, comment, like, follow, share, guide, build, run, LFG, and referral IDs | XP and/or Legacy with action-specific caps |
| Steam polling | Monotonic achievement/hour totals and app/time launch buckets | XP; provider state is advanced after award attempts |
| FFXIV | Lodestone character plus named collection/job milestone | XP and prestige Legacy |
| 7 Days to Die | Signed/mod-origin game event reference | XP plus cooperative/prestige Legacy |
| QuestChat | User plus 60-second delivery bucket; no message content in ledger | XP |
| Discord/Fluxer | Bot-side activity evidence and cooldowns | Unified XP; existing provider adapters require a later contract-by-contract audit |
| Moderation/recognition | Nomination month/category or moderation record | Positive/negative Legacy |

## Findings fixed

- Four live calls earned nothing because the configured action was missing:
  Remnant 2 build creation, Remnant 2 run completion, FFXIV guide publication,
  and FFXIV guide comments.
- Award duplicate and cap checks could race. XP and Legacy now lock the member
  row before checking and writing.
- Steam achievement events had no evidence reference; Steam hour evidence used
  the size of the latest delta and could collide. Both now use monotonic totals.
- Steam launch and QuestChat activity had cooldowns but no durable delivery
  evidence. Both now include stable time buckets.
- Subscription status multiplied XP and granted subscription XP. That behavior
  was removed because participation and reputation cannot be purchased.
- The XP ledger could record one amount while the account received a boosted
  amount. The ledger and balance now record the exact same award.
- Destination writes could be coupled to the authoritative XP transaction.
  Discord/Fluxer delivery is now best effort after the ledger commits.

## Integrity rules

1. A provider or feature supplies a stable evidence reference.
2. The member row is locked before duplicate/cap checks.
3. The QuestLog ledger and balance commit together.
4. Derived HP is recorded in its own ledger.
5. Destination delivery happens afterward and cannot roll back the award.
6. A bad positive award is reversed with a negative ledger event; history is
   never rewritten or silently deleted.
7. Reversals require an administrator, a written reason, and an admin audit log.
8. Member history shows reason, source, amount, and time, but not internal refs
   or private provider payloads.

Run the read-only audit with:

```text
python manage.py audit_activity_events
python manage.py audit_activity_events --json
```

The database section reports missing references and duplicate reference groups
in existing history. Historical rows without evidence are not deleted; review
them before deciding whether a reversal or backfill is justified.

### Live baseline: August 13, 2026

- Legacy: 187 events, 917 net Legacy, no missing references, and no duplicate
  evidence groups.
- After repair, XP has no active duplicate evidence groups. Seven later
  daily-visit events were reversed through immutable ledger entries and seven
  administrator audit records; the earliest valid daily visit was preserved.
- Historical XP without evidence refs: 561 Steam launches, 556 Steam
  achievements, and 76 daily visits. These predate the new evidence contract;
  they remain history and are not automatically treated as invalid.
- The repair covered seven daily-visit evidence groups and 14 XP of invalid
  source events. Balance and derived HP adjustments were reconciled without
  allowing an account to fall below zero.

Current direct call sites have no missing evidence refs, so the historical
missing-ref count should not grow from the audited web/Steam/QuestChat paths.
The daily integrity monitor runs at 4:12 AM using
`audit_activity_events --check`. It exits non-zero if an active duplicate group
returns or the accepted historical missing-ref baseline grows. Output is kept
in `logs/activity_integrity.log`.

## Reward policy

XP measures what a member does. Legacy measures lasting impact, verified gaming
milestones, and community building. Neither may be purchased or multiplied
by a subscription.

- XP continues to create normal Hero Points and now pays larger one-time HP
  bonuses at levels 5, 10, 25, 50, 75, and 99.
- Legacy pays 100, 500, 1,500, 5,000, and 15,000 Hero Points at 100, 500,
  2,000, 7,500, and 25,000 Legacy so the reward matters even to members who
  never want to run a public community. These values match the live reward
  policy in `legacy_rewards.py`.
- Legacy unlocks one public community at 100. Higher ranks do not add
  more community slots; the product should reward one healthy community rather
  than encourage members to create several neglected ones.
- Legacy expands post length from 1,000 to 1,500, 2,500, 4,000, and 6,000
  characters as a member establishes a history of contribution.
- Existing flair awards, owned flair, equipped flair, and Flair Shop behavior
  are unchanged.

## Remaining provider work

The dynamic Discord, FFXIV, and game-server maps cannot all be proven by literal
static calls. Each adapter needs a contract recording its accepted event names,
authentication, evidence key, retry policy, cap ownership, and whether QuestLog
or the provider is authoritative. Discord now has that contract; FFXIV and game
servers retain provider-specific audits. Fluxer is dormant.

Future PlayStation and Xbox work belongs here as provider research. It is not a
sales/deals feature. No console achievement should earn progression until the
account link, telemetry source, evidence ID, rate limits, revocation, and terms
are trustworthy.

### Dynamic provider contract inventory

| Provider/path | Current authority and evidence | Status |
| --- | --- | --- |
| 7 Days to Die mod endpoint | LAN allowlist plus constant-time shared-secret check; event evidence combines event, server, entity, and provider timestamp | Live dynamic mapping; current kill, revive, bloodmoon, quest, and trade actions are covered |
| FFXIV/Lodestone sync | Linked Lodestone character plus stored one-time achievement key; collection/job evidence is checked before award | Live subset; configured prestige actions that have no sync detector remain dormant, not silently awarded |
| Fluxer migration | Connected Fluxer identity plus one-time `migrate_<provider id>` evidence | Historical one-time import retained |
| Fluxer activity | Bot-owned message/reaction/voice cooldown and evidence contract | Dormant. Preserve existing history, but do not expand or treat Fluxer as a Phase 5 requirement. |
| Discord activity | Linked Discord ID, opted-in approved server, scoped `progression:write` client, allowlisted activity, and stable provider evidence | Canonical `/api/v1/progression/events/` contract and Warden adapter implemented behind a controlled cutover flag; QuestLog owns award calculation |
| Clean-record/helpful/community milestone actions | No live producer found in this repository | Reserved/dormant; do not advertise or award until a transparent detector exists |

This inventory deliberately distinguishes “dynamic/external” from “dormant.”
The audit must not delete an action merely because Python static analysis cannot
see a literal call, but new rewards cannot rely on it until its producer and
evidence contract are verified.
