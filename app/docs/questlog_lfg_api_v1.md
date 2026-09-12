# QuestLog LFG API v1

QuestLog owns each LFG group, its roster, schedule, lifecycle, and public link.
Discord, Fluxer, the website, and future clients are adapters around the same
record. They should not maintain a second LFG database and merge it later.

Root is intentionally not part of Phase 4. When Root development is ready, its
TypeScript client should call this API. QuestLog's Python domain logic should
not be copied or converted into Root.

## Authorization

Public browse and detail reads do not require a token. First-party clients use
a Bearer token with one or more of these scopes:

- `lfg:read`: browse and open LFG groups.
- `lfg:write`: create, edit, join, leave, and change status for the token owner.
- `lfg:act-as`: set a linked QuestLog actor and platform origin. This is for a
  trusted QuestLog bot adapter, not an ordinary third-party client.
- `lfg:*`: administrative superset.

Create a client token from the server. The command prints the secret once:

```bash
python manage.py manage_lfg_api_client create \
  "QuestLog Discord bot" \
  --owner-user-id 1 \
  --scopes "lfg:read lfg:write lfg:act-as"
```

Do not store the plaintext token in source control or database fields. Put it
in the bot's secret manager or environment.

The command prints both `Client: qlc_...` and `Token: qlp_...`. The `qlc_`
value is only a non-secret identifier for listing and revoking the client. The
Bearer credential is the one-time `qlp_...` value. Store only that value,
without a `client:` or `Token:` label, quotes, or spaces.

## Write requirements

Every write requires:

```text
Authorization: Bearer <token>
Idempotency-Key: <unique operation key>
Content-Type: application/json
```

A trusted bot using `lfg:act-as` may also send:

```text
X-QuestLog-Actor-User: <linked QuestLog user ID>
```

Reusing an idempotency key with the same request returns the saved response and
`Idempotent-Replay: true`. Reusing it for a different request returns `409`.

## Endpoints

| Method | Path | Scope | Purpose |
| --- | --- | --- | --- |
| GET | `/api/v1/lfg/` | public or `lfg:read` | Browse open canonical groups |
| POST | `/api/v1/lfg/` | `lfg:write` | Create one canonical group |
| GET | `/api/v1/lfg/{id-or-token}/` | public or `lfg:read` | Open a group and roster |
| PATCH | `/api/v1/lfg/{id-or-token}/` | `lfg:write` | Edit the creator's group |
| POST | `/api/v1/lfg/{id-or-token}/join/` | `lfg:write` | Join the group |
| POST | `/api/v1/lfg/{id-or-token}/leave/` | `lfg:write` | Leave the group |
| PATCH | `/api/v1/lfg/{id-or-token}/member/` | `lfg:write` | Update the actor's role and selections |
| POST | `/api/v1/lfg/{id-or-token}/status/` | `lfg:write` | Start, complete, or cancel |
| POST | `/api/v1/lfg/deliveries/{job-id}/` | `lfg:write` + `lfg:act-as` | Trusted bot delivery acknowledgement |

Browse supports `game`, `community_id`, `mine=true`, `limit`, and `cursor`.
The response returns an opaque `next_cursor`; clients must not build their own
cursor from database IDs.

## Create example

```json
{
  "title": "Chill co-op runs",
  "description": "Learning the new operation. No speedrun pressure.",
  "game_name": "Warhammer 40,000: Space Marine II",
  "game_id": "191103",
  "game_image_url": "https://images.igdb.com/...",
  "group_size": 3,
  "scheduled_time": 1786680000,
  "community_id": 12,
  "allow_network_discovery": false,
  "selected_role": "member",
  "selections": {},
  "origin": {
    "platform": "discord",
    "group_id": 845,
    "guild_id": "123456789",
    "guild_name": "Example Community"
  }
}
```

Only clients with `lfg:act-as` may set `origin`. The returned QuestLog `id` and
`share_token` become the only LFG identifiers the adapter needs for future
join, leave, edit, and status operations.

## Lifecycle

Valid creator transitions are:

```text
open/full -> started -> completed
open/full/started -> cancelled
```

Capacity changes `open` to `full`; a member leaving a full group reopens it.
Completion and cancellation are different. A cancelled group never receives a
completion reward.

## Error envelope

All v1 errors use the same shape:

```json
{
  "error": {
    "code": "lfg_full",
    "message": "Group is full",
    "details": {}
  }
}
```

Clients should branch on `code`, not the human message.

## Discord and Fluxer adapter migration

1. Resolve the platform user to a verified QuestLog user.
2. Call `POST /api/v1/lfg/` with an actor header and platform origin.
3. Store the returned QuestLog group ID beside the platform message/thread ID.
4. Send every interaction back to the v1 group endpoint.
5. Keep only platform work in the bot: permissions, interactions, threads,
   embeds, scheduled events, and display.
6. Stop writing new bot-owned LFG rows after a compatibility period.

Fluxer dashboard creation already follows this contract internally. Existing
Fluxer rows remain temporarily so the current bot/dashboard can continue to
operate, but browse suppresses the compatibility row when its canonical group
exists.

## Delivery worker

The LFG record commits before any Discord or Fluxer attempt. Delivery jobs then
move through `pending`, `processing`, `queued`, `delivered`, `retrying`, or
`dead_letter`. `queued` means QuestLog handed the work to a bot but the bot has
not yet confirmed that the platform accepted it. Community owners can see and
retry failures from Community Integrations.

Bot queue payloads contain `delivery_job_id` and `delivery_callback_url`. After
the platform request finishes, the bot posts one of these statuses to the
callback with its scoped Bearer token and a fresh idempotency key:

- `delivered`
- `retrying`
- `permission_missing`
- `destination_missing`
- `failed`

The bot must not acknowledge `delivered` when it merely reads or deletes a
queue row. It acknowledges only after Discord or Fluxer accepts the message.
QuestLog returns an unacknowledged bot job to the retry queue after ten minutes.
Bot adapters must therefore deduplicate sends by `delivery_job_id`; delivery is
at-least-once until the platform acknowledgement is recorded.

Install the provided timer after reviewing its user and paths:

```bash
sudo cp deploy/systemd/questlog-lfg-delivery.service /etc/systemd/system/
sudo cp deploy/systemd/questlog-lfg-delivery.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now questlog-lfg-delivery.timer
```

The worker retries transient failures with exponential backoff, marks missing
permissions or destinations for owner attention, and recovers jobs left in
`processing` by an interrupted worker or left `queued` without a bot callback.
