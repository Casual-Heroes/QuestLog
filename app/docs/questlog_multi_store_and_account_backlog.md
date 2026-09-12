# QuestLog gaming-account backlog and reviewed sale-tracker source

Status: reviewed source and scoped for later work on August 13, 2026. This is
not an implementation commitment for the current pass.

## What the supplied sale-tracker actually contains

The reviewed `steam-sale-tracker-main.zip` is a Node/Express Steam sale tracker.
It combines:

- Steam owned games, wishlist data, and Steam app metadata
- IsThereAnyDeal price lookups across authorized stores, including GOG
- GG.deals official-store and optional keyshop price data
- Price history, alert decisions, Discord notifications, and a browser UI

GOG and other stores in this project are **price sources**. They are not linked
GOG, Epic, Xbox, or PlayStation player identities. The project's use of the word
"profile" refers to a tracker configuration containing API keys and a Steam ID,
not a QuestLog-style connected gaming account.

## Product decision: do not build sales tracking

Decision recorded August 13, 2026: QuestLog does libraries and connected gaming
identity. It will not become a game-sale, deal, price-history, or wishlist-alert
product. Those features would widen the product without strengthening the core
identity → activity → people → Legacy path.

The supplied archive remains useful only as research into provider shapes and
JavaScript-to-Python adapter patterns. None of its sales modules are scheduled
for conversion.

## What the source could teach a future Python adapter

Only the server-side JavaScript needs a Python/Django replacement. The browser
UI can remain JavaScript where it is the correct client-side tool.

| Current module | Later QuestLog responsibility |
| --- | --- |
| `src/steam.js` | Provider-adapter patterns for the existing Steam library connection |
| Express API routes | Patterns for authenticated Django endpoints if a real identity provider is added |
| Discord alert sender | A reminder to keep provider events separate from destination delivery |

Future work should instead audit GOG, Epic, Xbox, and PlayStation identity APIs,
authorization flows, permissions, terms, and data availability before adding
them to Gaming Accounts.

## Connected-account boundary

A store may appear in a price comparison without appearing in Connected Gaming
Accounts. A Gaming Account badge must mean the user deliberately authorized or
verified that identity. Never infer an account connection from a store offer.

Any future identity provider must define:

- the stable provider user ID QuestLog stores
- the exact OAuth/API scopes requested
- which data is public, private, or opt-in
- token encryption, refresh, revocation, and deletion behavior
- rate limits and background-sync frequency
- a graceful disconnected state when the provider is unavailable

## Future console identity research

### PlayStation / PSNAWP

PSNAWP can read PlayStation profiles, trophies, game data, title statistics,
and playtime, but it is an unofficial reverse-engineered wrapper and uses an
NPSSO token rather than a QuestLog-owned official OAuth integration. Its own
documentation warns that excessive use can lead to a PSN account ban. It is a
research lead, not an approved production connection. QuestLog must not ask
members to paste long-lived NPSSO secrets until security, terms, revocation,
rate limits, and the lack of an official user-consent flow are deliberately
accepted.

### Xbox / OpenXBL

OpenXBL exposes profiles, achievements, friends, clips, presence, and title
history and presents an OAuth path. It is still a third-party, unofficial Xbox
gateway with its own request limits and dependency on Microsoft availability.
It is the more plausible console prototype, but still needs a terms, privacy,
scope, token-lifecycle, cost, deletion, and failure-mode review before code.

For either console provider, verified achievements and play history may produce
canonical QuestLog events only after attribution and idempotency are defined.
They must never invent missing telemetry or block the member's local QuestLog
when the provider is down.
