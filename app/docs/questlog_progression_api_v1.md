# QuestLog progression provider API v1

`POST /api/v1/progression/events/` accepts evidence from trusted first-party
adapters. QuestLog calculates the award; clients cannot submit XP, Hero Points,
levels, Legacy, message content, or account balances.

## Authentication

Use a bearer token with `progression:write` and a unique `Idempotency-Key` on
every request. Create a dedicated Warden token rather than expanding the LFG
token:

```text
python manage.py manage_api_client create warden-progression \
  --owner-user-id <service-owner-id> \
  --scopes "progression:write"
```

Store only the one-time `qlp_...` token in Warden. Do not include the displayed
`qlc_...` client ID or a `client:` prefix.

Warden configuration:

```text
QUESTLOG_PROGRESSION_API_TOKEN=qlp_<one-time-token>
QUESTLOG_PROGRESSION_API_ENABLED=true
```

Keep the switch false until the QuestLog deployment exposes this endpoint and
the scoped token has been installed. When true, Warden does not execute its
older direct unified-database write, preventing double credit.

## Discord request

```json
{
  "provider": "discord",
  "provider_user_id": "123456789012345678",
  "provider_guild_id": "234567890123456789",
  "event_type": "discord_message",
  "evidence_id": "message:345678901234567890",
  "occurred_at": 1786737600
}
```

Accepted event types are `discord_message`, `discord_media`,
`discord_reaction`, `discord_voice`, `discord_gaming`, `comment_helpful`,
`clean_record_30d`, `clean_record_60d`, and `clean_record_90d`. The first five
are XP activity. Helpful recognition and clean-record milestones are Legacy.
QuestLog selects the ledger and amount from the allowlisted action.

The Discord account must be linked to a QuestLog user. The Discord server must
be an active approved QuestLog community with unified XP enabled. An unlinked
identity is accepted with HTTP 202 and receives no unified XP; existing Warden
local progress remains available to the one-time SSO merge.

## Stable evidence examples

- Message/media: `message:<discord_message_id>`
- Reaction: `reaction:<message_id>:<user_id>:<emoji_key>`
- Voice: `voice:<guild_id>:<user_id>:<joined_at>:<left_at>`
- Gaming: `gaming:<guild_id>:<user_id>:<game_key>:<started_at>:<ended_at>`

Retries reuse both the same evidence ID and the same `Idempotency-Key`.
