# QuestLog Corvus read gateway

The Corvus gateway is an owner-bound, read-only API for QuestLog game data.
It does not expose arbitrary SQL, filesystem access, admin records, moderation
records, credentials, or another member's private resources.

## Authentication

Every request requires a dedicated token:

```http
Authorization: Bearer qlp_...
```

The token must have exactly `corvus:read:self`. Tokens with wildcard, write,
act-as, or unrelated scopes are rejected. `X-QuestLog-Actor-User` is always
rejected, and only `GET` and `HEAD` are accepted.

## Discovery and public game data

```text
GET /api/v1/corvus/manifest/
GET /api/v1/corvus/games/
GET /api/v1/corvus/games/{game}/records/?limit=100&offset=0&q=
GET /api/v1/corvus/games/{game}/search/?q=term&limit=20
```

The active game registry currently includes Elden Ring, Elden Ring Reforged,
Mortal Shell II, No Rest for the Wicked, Remnant II, Dragon's Dogma 2,
Enshrouded, Final Fantasy XIV, Crimson Desert, and Helldivers 2. Catalogs use
their existing QuestLog release adapters; the gateway does not read arbitrary
handoff or regulation files.

## Owner resources

```text
GET /api/v1/corvus/me/
GET /api/v1/corvus/me/builds/
GET /api/v1/corvus/me/journeys/
GET /api/v1/corvus/me/live-sessions/
GET /api/v1/corvus/me/characters/
GET /api/v1/corvus/me/collections/
GET /api/v1/corvus/me/objectives/
GET /api/v1/corvus/me/inventories/
GET /api/v1/corvus/me/realms/
GET /api/v1/corvus/me/ffxiv/
```

Private queries derive the owner from the token and include that owner in each
database query. Tables, columns, joins, and ordering are explicit allowlists.
Missing optional game tables are reported under `unavailable_sources` rather
than discovered dynamically.

Pagination is bounded to 250 records per source per request. Responses are
`no-store` and use the `questlog.corvus.v1` schema identifier.

## Token creation

An administrator creates the credential into a new file outside the repository:

```bash
python manage.py manage_corvus_token create \
  --owner-user-id USER_ID \
  --expires-days 90 \
  --output-env /secure/path/corvus.env
```

The command never prints the token. It writes a mode `0600` file containing
`QUESTLOG_BASE_URL` and `QUESTLOG_API_TOKEN`; QuestLog stores only the token
hash. Use `manage_corvus_token revoke CLIENT_KEY` to revoke it.
