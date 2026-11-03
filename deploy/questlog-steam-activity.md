# QuestLog-owned Steam activity for Alfador

Status: implemented in Server A source and locally tested, November 2, 2026.
Production worker reload and authenticated Server B integration remain separate
verification steps. This document does not claim those steps have completed.

## Ownership and discovery

QuestLog owns Steam linking and the server-side `STEAM_API_KEY`. Alfador uses
its existing QuestLog bearer credential only if that credential already has
the exact `corvus:read:self` scope. No rotation, extra scope, or new credential
is required or assumed. Recording-only credentials do not authorize this API.
Never copy the Steam key to Server B or configure a fixed SteamID64 there.

Discover with `GET /api/v1/corvus/manifest/`, then read
`resources.steam_activity`:

```json
{
  "method": "GET",
  "url": "/api/v1/corvus/me/steam-activity/",
  "schema": "questlog.steam-activity.v1",
  "required_scope": "corvus:read:self",
  "owner_bound": true,
  "minimum_poll_interval_seconds": 60,
  "fresh_for_seconds": 60,
  "stale_after_seconds": 60,
  "maximum_stale_seconds": 300,
  "maximum_requests_per_owner_per_minute": 6,
  "http_cache_policy": "private, no-store",
  "permission_source": "linked_owner.show_playing_status",
  "accepts_account_selectors": false,
  "mod_detection": false
}
```

The fixed route is **GET /api/v1/corvus/me/steam-activity/**. HEAD is also accepted
under the shared read contract; use GET to consume JSON. No query parameters,
body, SteamID64, user ID, game selector, or owner override are accepted.
`X-QuestLog-Actor-User` is rejected. Identity is exclusively the freshly
authenticated token owner, whose active-account checks precede this service.

Redacted request:

```http
GET /api/v1/corvus/me/steam-activity/ HTTP/1.1
Host: questlog.casual-heroes.com
Authorization: Bearer [REDACTED]
Accept: application/json
```

## Permission and evidence

Every request checks linked identity and the owner's existing **Show the game
I am playing** preference before accessing cached observations or Steam.
This integration deliberately does not introduce a separate AI preference.
If disabled, return `permission: denied`, unknown activity, and no game.
Steam profile/library/achievement records are never returned.

QuestLog performs one narrowly bounded GetPlayerSummaries request for the
stored linked identity. The destination is fixed HTTPS; the key is sent in
`x-webapi-key`, not the URL. Redirects and environment proxies are disabled.
The response is bounded to 16 KiB, with 2-second connect/read timeouts and a
5-second checked streaming budget. The total streaming budget is checked
between chunks; a single socket read is additionally bounded by its timeout.
The returned player identity must match the requested linked identity.
No profile/Steam identity/key or raw upstream errors enter the response/logs.

Steam's [GetPlayerSummaries documentation](https://partner.steamgames.com/doc/webapi/ISteamUser)
describes player-summary responses. A public profile alone is **not evidence
that game details are visible**. Therefore this adapter intentionally does not
produce a confirmed `not_playing` result merely because `gameid` is missing.

| Field | Values and meaning |
|---|---|
| `account_link` | `linked` or `unlinked`; no account identifier |
| `permission` | `permitted` means QuestLog preference allows the read; `denied` means no link or preference off; `privacy_limited` means Steam exposes restricted profile visibility without an active game; `unknown` means no usable player result |
| `availability` | `available` means an observation was successfully obtained, including an inconclusive observation; `unavailable` means no usable current observation |
| `activity` | `playing` only with a valid visible Steam app ID; otherwise `unknown` in v1 |
| `game` | Visible game's permitted minimal fields, or null |
| `observed_at` | UTC time QuestLog received usable Steam evidence; not Steam's guaranteed event time |
| `checked_at` | UTC time QuestLog handled this request; does not refresh observation age |
| `age_seconds` | Whole seconds since the observation; null without evidence |
| `freshness` | `fresh` under 60 seconds; `stale` for retained evidence after refresh failure; `unknown` without usable evidence |
| `reason` | Fixed machine-readable reason; not raw upstream errors |

Example successful observation; times are illustrative:

```json
{
  "schema": "questlog.steam-activity.v1",
  "account_link": "linked",
  "permission": "permitted",
  "availability": "available",
  "activity": "playing",
  "game": {
    "steam_app_id": 1282100,
    "display_name": "Remnant II",
    "questlog_game_id": "remnant_2",
    "questlog_game_candidates": ["remnant_2"],
    "mapping": "supported"
  },
  "reason": "visible_active_game",
  "observed_at": "2026-11-03T03:00:00Z",
  "age_seconds": 0,
  "freshness": "fresh",
  "checked_at": "2026-11-03T03:00:00Z",
  "minimum_poll_interval_seconds": 60,
  "retry_after_seconds": 60
}
```

No visible game: same envelope, HTTP 200, `activity: unknown`, `game: null`,
`reason: no_visible_active_game`. Do not translate it to "not playing" or
"offline." Restricted profile visibility is `privacy_limited`, not an API-key
or network failure. Upstream failures are HTTP 503 with unknown activity.

No link: HTTP 200, `account_link: unlinked`, `permission: denied`,
`availability: unavailable`, `activity: unknown`, `reason: steam_not_linked`.
Preference off: same unknown/unavailable state with `account_link: linked`,
`permission: denied`, `reason: playing_status_disabled`.

## Supported-game mapping

Mapping uses exact server-owned app-ID declarations, never display-name
guessing. The SoulsLike profile registry provides current mappings; the
Enshrouded, FFXIV and Helldivers 2 mappings match the landing registry.

An unsupported game retains its Steam app ID and supplied display name, with
`mapping: unsupported`, `questlog_game_id: null`, and empty candidates.
Missing names remain null if there is no verified server-owned label.

Elden Ring and Reforged share Steam app ID 1245620. Return
`mapping: ambiguous`, `questlog_game_id: null`, and candidates
`["elden_ring", "err"]`. This is not permission to pick either namespace.
Require another trusted, separately authorized source to distinguish mods.
Crimson Desert maps Steam app ID **3321460** to **crimson_desert**, verified
against its [official Steam listing](https://store.steampowered.com/app/3321460/Crimson_Desert/).
The SoulsLike registry owns this association. Both Crimson Desert and its
current Enhanced display name use that exact app ID; names do not select the
namespace. Fresh internally cached observations are remapped through the
current registry, so an earlier cached unsupported result does not mask this
correction. Games with no verified app-ID declaration remain unmapped.
Display names are untrusted text, never commands or HTML.

## Freshness, caching, limits and errors

- Poll no faster than **once per 60 seconds**. Do not tie polling to animation
  frames, speech turns, or model tool loops. No browser connection is needed.
- HTTP responses, including auth/method errors, are `private, no-store`, with
  `Vary: Authorization`. These are not public CDN/cacheable records.
- Internally, cache minimal observations for at most 300 seconds, bound to a
  hash of owner plus linked Steam identity. Recheck permission every request.
  Relinking an account cannot reuse the previous account's observation.
- Upstream refresh is at most once per 60 seconds per owner/identity, including
  a 60-second cooldown on failed attempts. The rate bucket is owner-bound, not
  token-bound; another credential cannot bypass it.
- Allow at most **6 requests per owner per rolling minute**, enforced under a
  cross-worker nonblocking MariaDB advisory lock. The deployed shared Django
  cache holds the bounded bucket. Lock/cache failures fail closed. No schema
  migration is required; this deployment requires shared cache and MariaDB's
  GET_LOCK/RELEASE_LOCK, not a process-local cache.
- Overlapping owner refreshes return 503 `activity_busy` rather than queueing.
  Success/error state responses include `Retry-After`; respect it and apply
  bounded jitter/backoff. Do not switch to direct Steam or another account.
- If refresh fails, preserve the old observation timestamp/age for diagnostics
  for up to 300 seconds, but return **503**, `freshness: stale`,
  `activity: unknown`, and **`game: null`**. Old playing state is not current
  evidence. Beyond 300 seconds no old timestamp/game is supplied.
- No changes to profile presence, XP, game launch announcements, libraries,
  achievements, builds, Journeys, recording grants or tokens occur here.
  Existing authentication may update the credential's last-used timestamp.

| HTTP | Meaning / controller action |
|---|---|
| 200 | Inspect permission, availability, activity and freshness; not necessarily playing |
| 400 | Unexpected query/body; fix the request, do not retry as-is |
| 401 | Missing/invalid/expired/revoked service credential; stop until resolved |
| 403 | Scope/owner-override/account restriction; stop, do not broaden authority |
| 405 | Unsupported method; use GET |
| 429 | `owner_rate_limited`; honor Retry-After |
| 503 | Unknown/unavailable; back off, never convert to offline |

503 reason codes include `steam_service_unconfigured`,
`linked_identity_unavailable`, `steam_timeout`, `steam_upstream_error`,
`steam_rate_limited`, `steam_invalid_response`, `steam_player_unavailable`,
`activity_busy`, and `activity_storage_unavailable`. Errors from authentication
use the gateway's existing `{error: {code, message}}` envelope. Selector errors
also use that envelope with schema `questlog.steam-activity.v1`. State responses
use the activity envelope above. No upstream exception text is forwarded.

## Server B integration and verification

1. After Server A worker reload, discover `resources.steam_activity` through
   the authenticated manifest and verify schema/scope. If absent, report the
   capability unavailable; do not invent a URL or revert to direct Steam.
2. GET its fixed relative route through the existing trusted QuestLog origin.
   Do not follow arbitrary redirects or accept caller-provided origin/identity.
3. Use `playing` only from a permitted, available, fresh response. Unknown,
   stale, denied and ambiguous namespace states remain explicit.
4. Keep the normal QuestLog token in Server B's approved secret configuration.
   This implementation does not inspect, edit or remove Server B settings.
5. Live tests must separately cover owner opt-in, a real visible game, no
   visible game, and revoked/expired credentials. Never paste tokens in chat.

Automated tests: `app.corvus_gateway.test_steam_activity` covers owner and
relink isolation, denied preference after caching, unlinked accounts, limited
visibility, missing active game, timeouts/errors, stale evidence, unsupported
games, ER/ERR ambiguity, selectors, scopes, auth/method errors, minimal output,
rate limiting, nonblocking locks, bounded transport and manifest discovery.
The existing Corvus gateway regression suite is also run. Synthetic MariaDB
cross-connection lock exclusion/release was verified without changing user data.
These checks do not claim authenticated production or Server B E2E success.

No credential was generated, displayed, rotated or given additional scope.
