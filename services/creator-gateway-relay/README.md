# QuestLog creator gateway relay

This service is an intentionally stateless WebSocket edge relay. It does not
evaluate rules, charge Hero Points, grant subscription entitlements, generate
game actions, or settle execution receipts.

The QuestLog authority issues a short-lived daemon access token after the
desktop client authenticates with its rotating, hashed device credential. The
daemon presents that token in the `Authorization` header when opening
`/ws/daemon`. The relay introspects the token with QuestLog and maintains one
active socket per creator/device pair.

QuestLog may POST only two message classes to `/internal/dispatch`:

- an existing signed QuestLink ticket;
- a signed, monotonically-versioned `REVOKE_ALL_MODS` control envelope.

The local daemon still verifies every signature, capability, adapter version,
game build, expiry, and idempotency key. Execution receipts are submitted
directly to QuestLog; an ACK observed by this relay never charges a viewer.

TLS must terminate at the edge proxy. `AUTHORITY_URL` must use HTTPS, and
`INTERNAL_RELAY_SECRET` must be a separately rotated service credential of at
least 32 characters.
