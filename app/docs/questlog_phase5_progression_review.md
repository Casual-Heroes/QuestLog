# QuestLog Phase 5  -  trustworthy XP and permanent Legacy

Status: Complete, August 15, 2026.

Phase 5 strengthens the meaning and provenance of progression. It does not
recalculate existing member balances, turn paid features into progression, or
replace the existing flair system.

## Source-of-truth rules

- QuestLog owns unified XP, levels, Hero Points, Legacy, caps, milestones,
  duplicate detection, reversals, and member-facing history.
- External adapters report evidence. They never submit an authoritative XP,
  HP, level, or Legacy balance.
- Every new external event identifies the provider, linked provider identity,
  event type, provider community/server, and stable evidence ID.
- QuestLog resolves the linked account and the community's progression opt-in.
- One evidence ID can affect one member/action only once. Transport retries are
  also protected by an idempotency key.
- Provider payloads, message content, raw tokens, and private metadata are not
  written to the member-facing ledger.
- Existing historical events remain intact. Proven mistakes are corrected by
  immutable reversal entries, never by rewriting history.

## Authoritative provider matrix

| Source | Identity authority | Accepted evidence | Award authority | Caps/retry owner | Status |
| --- | --- | --- | --- | --- | --- |
| QuestLog web/social | Verified QuestLog session and domain object owner | Post, comment, follow, share, guide, build, run, LFG, referral, or moderation record ID | QuestLog | QuestLog | Live and authoritative |
| Steam | Linked Steam ID | Monotonic achievement/hour total or launch time bucket | QuestLog | QuestLog poller and ledger | Live; new events use durable evidence |
| Discord/Warden | Linked `web_users.discord_id`, approved opted-in Discord community, and scoped service token | Discord snowflake/event-derived evidence ID; no message content | QuestLog | Warden observes cooldowns; QuestLog owns award amount, dedupe, caps, levels, HP, and milestones | Canonical API and Warden adapter implemented behind a controlled cutover flag |
| QuestChat | Verified QuestLog session/internal gateway identity | User and 60-second activity bucket; no message content | QuestLog | QuestLog | Live and authoritative |
| FFXIV/Lodestone | Linked Lodestone character | Character ID plus verified collection, job, or achievement milestone | QuestLog | QuestLog sync | Live verified subset; undetected configured actions stay dormant |
| 7 Days to Die | Signed game-server endpoint and mapped QuestLog identity | Server, entity, event, and provider timestamp | QuestLog | Endpoint and QuestLog | Live dynamic mapping; retain dedicated contract audit |
| Discord progress import | Verified Discord SSO link | Existing guild progression snapshot and one-time migration refs | QuestLog | QuestLog SSO merge | Live one-time merge; never repeatedly additive |
| Admin/moderation | Authenticated authorized QuestLog administrator | Target ledger event and written reason | QuestLog | QuestLog audit log | Live; reversal only |
| Fluxer migration | Linked historical Fluxer identity | One-time migration evidence | QuestLog | QuestLog | Historical compatibility only |
| Fluxer activity | Bot identity and cooldowns | Message/reaction/voice evidence | None for new Phase 5 work | N/A | Dormant; preserve history, do not expand |
| Future PlayStation/Xbox | Future verified console account | Provider achievement/trophy identifier | QuestLog | Not defined | Research only; must not award progression yet |

## Discord/Warden audit findings

The pre-Phase 5 Warden implementation directly inserted into
`web_xp_events`, changed `web_users.web_xp`, recalculated levels, and granted
Hero Points. That was not an acceptable unified-progression boundary because:

1. It bypassed QuestLog's member lock, daily caps, milestone HP, duplicate
   checks, and reversal contract.
2. Evidence used the current second rather than the Discord event's stable ID.
3. An unknown Warden source silently became `discord_message`.
4. Server-configured XP boosts could alter the unified QuestLog balance.
5. The bot and website separately implemented level and HP calculations.

The canonical contract is now `/api/v1/progression/events/` with a dedicated
`progression:write` scope. Warden reports an allowlisted XP or Legacy activity
and stable Discord evidence. QuestLog verifies the linked Discord identity,
verifies the community opted into unified progression, selects the ledger, and
calls the authoritative award service.

Local Discord server XP may remain configurable. It is presentation and
server-specific progression; it does not determine unified QuestLog XP.

## Discord event contract

Required request fields:

- `provider`: `discord`
- `provider_user_id`: the Discord member ID
- `provider_guild_id`: the Discord server ID
- `event_type`: one of `discord_message`, `discord_media`,
  `discord_reaction`, `discord_voice`, `discord_gaming`, `comment_helpful`,
  `clean_record_30d`, `clean_record_60d`, or `clean_record_90d`
- `evidence_id`: stable Discord/provider evidence, unique for that activity
- `occurred_at`: provider observation time in Unix seconds

The API rejects arbitrary XP amounts, levels, Hero Points, Legacy points,
message content, and unknown event types.

## Step 1–3 acceptance checklist

- [x] Live Legacy milestone rewards and documentation agree.
- [x] Fluxer is explicitly dormant and excluded from Phase 5 acceptance.
- [x] Every current provider family has an authority/evidence/status record.
- [x] A scoped, idempotent Discord progression API contract exists.
- [x] QuestLog resolves the linked Discord identity and opted-in community.
- [x] QuestLog alone calculates unified XP, levels, HP, and milestones.
- [x] Warden's adapter reports stable evidence and disables its old direct
      unified-database write whenever canonical progression mode is enabled.
- [x] Install Warden's dedicated `progression:write` token, enable the cutover
      flag, and restart QuestLog/Warden.
- [x] A live Discord message smoke test reached the canonical API after the
      restart and wrote one hashed evidence reference. Focused integration tests
      cover message, media, reaction, voice, gaming, and Discord Legacy events.

Phase 5 steps 1–3 are deployed. The post-cutover integrity audit reported zero
duplicate XP reference groups and zero duplicate Legacy reference groups.
Permanent Legacy objects are the next Phase 5 slice.

## Permanent Legacy history (steps 4–5)

QuestLog now keeps a durable, evidence-backed record of what a member leaves
behind. These records are profile receipts, not a second reward ledger:

- the existing XP, Hero Point, and Legacy ledgers remain the only balance
  authorities;
- a Legacy record cannot award or alter any points;
- one member/source/evidence identity can create only one record, so retries and
  repeated saves update the same receipt;
- the record stores a small display snapshot while retaining a link to the
  canonical QuestLog object;
- owner views include private receipts, while public views include only records
  whose source was public;
- future scheduled events do not appear until their start time.

The first canonical record types are rank milestones, communities, hosted
events, completed LFGs, ER/ERR builds, and completed SoulsLike runs. A completed
LFG creates one receipt for every active participant; the creator's receipt is
identified as the group they led. Build saves refresh the same receipt, and a
build's public/private state follows its current source record.

The additive `web_legacy_records` table is managed by:

```bash
python manage.py ensure_legacy_history --backfill
```

The initial production backfill created 30 receipts from existing evidence: 2
milestones, 1 community, 6 hosted events, 1 completed LFG participation record,
4 builds, and 16 completed runs. Public history contained 13 records; private
receipts remain visible only to their owner.

The member-facing view is on the existing Legacy profile pages under “What you
left behind.” The raw XP/Legacy activity ledger remains separate and stays at
the bottom of the owner page because it answers a different question: why a
balance changed.

## Step 5 closure: lifecycle integrity

Permanent history now follows the lifecycle of its canonical source without
becoming a second progression ledger:

- editing or rescheduling an event refreshes its receipt, including the date;
- every recurring event occurrence receives its own receipt, but future
  occurrences stay hidden until their start time;
- cancelling one event or an entire series removes the corresponding receipts
  because an activity that never happened is not Legacy;
- removing a community or deleting an ER/ERR build retains the owner's private
  snapshot while removing its public visibility and broken source link;
- both website and desktop build deletion use the same archival behavior;
- source reconciliation repairs older rows without altering XP, Hero Points,
  Legacy balances, milestones, or flair.

Run the additive repair after a backfill or lifecycle migration with:

```bash
python manage.py ensure_legacy_history --backfill --reconcile
python manage.py audit_activity_events --json --check
```

The August 15 production closure pass contains 51 receipts: 34 public and 17
private. Twenty-two future recurring-event receipts are hidden until their
start time. The integrity check reports zero duplicate evidence groups, zero
cancelled-event receipts, zero active events missing receipts, and zero receipt
rows carrying Legacy points. The XP and Legacy ledgers also report zero active
duplicate reference groups.

## Phase 5 acceptance checklist

- [x] Every provider family has a documented identity/evidence/authority rule.
- [x] Discord/Warden reports evidence through the scoped progression API.
- [x] QuestLog alone calculates unified XP, levels, Hero Points, and Legacy.
- [x] Members can see why balance-changing XP and Legacy events were recorded.
- [x] Rank, community, event, LFG, ER/ERR build, and completed-run history has
      durable, idempotent profile receipts.
- [x] Receipt visibility and cancellation/deletion lifecycles are enforced.
- [x] Reconciliation and integrity checks cover missing, cancelled, duplicate,
      future, and nonzero-point receipt states.
- [x] Existing flair behavior remains unchanged.

Phase 5 is closed. Phase 6 begins with the deterministic Elden Ring/ERR
QuestLog Intelligence comparison proof described in the strategic handoff.
