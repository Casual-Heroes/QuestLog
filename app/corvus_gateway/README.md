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
GET /api/v1/corvus/games/{game}/categories/
GET /api/v1/corvus/games/{game}/records/?category=&limit=100&offset=0&q=
GET /api/v1/corvus/games/{game}/records/{record_id}/
GET /api/v1/corvus/games/{game}/search/?category=&q=term&limit=20
```

The active game registry currently includes Elden Ring, Elden Ring Reforged,
Mortal Shell II, No Rest for the Wicked, Remnant II, Dragon's Dogma 2,
Enshrouded, Final Fantasy XIV, Crimson Desert, and Helldivers 2. Catalogs use
their existing QuestLog release adapters; the gateway does not read arbitrary
handoff or regulation files.

Every result has a stable gateway `record_id`, normalized game and category,
player-facing name and summary, bounded JSON-safe source data, and a canonical
QuestLog URL. Category discovery provides counts and links back to both the API
and the matching QuestLog database view.

`location_evidence` normalizes acquisition summaries, acquisition records,
named locations, encounter placements, and an evidence-backed map deep link
when QuestLog has them. Empty fields mean that the active QuestLog release does
not currently expose that evidence; clients must not infer or invent a region.
ER and ERR weapon records use the same acquisition resolver as their public
weapon-detail pages, including map pickups, enemy drops, shops, Roundtable Hold
events, and explicit false-placement overrides.

## Opening records on Windows

QuestLog does not launch programs on the Corvus computer. A public record may
include this declarative action:

```json
{
  "action": "open_default_browser",
  "url": "https://questlog.casual-heroes.com/...",
  "allowed_host": "questlog.casual-heroes.com",
  "requires_user_action": true
}
```

The Corvus controller must accept this action only from an authenticated
QuestLog response, require an explicit player action, parse the URL, require
HTTPS, and verify the exact `questlog.casual-heroes.com` host before launching
it. It must never open a URL copied from model text or user-supplied record
fields.

For a .NET Windows controller, the final launch step is:

```csharp
Process.Start(new ProcessStartInfo(validatedUrl) { UseShellExecute = true });
```

For a Python Windows controller, use `webbrowser.open(validated_url)` only
after the same scheme and host validation. The operating system then opens the
player's configured default browser.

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
