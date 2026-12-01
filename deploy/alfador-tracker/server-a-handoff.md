# Independent Alfador Tracker — Server A handoff

Prepared 2026-11-03; Desktop candidate handoff acknowledged 2026-11-04.
Contract: v1. Client integration is not yet live-acceptance verified.

Manual build-editor extension: see `build-editor-handoff.md` and OpenAPI 1.1.0.
That additive contract requires separate operator registration and fresh explicit
write consent; the original read-only contract recorded here stays unchanged.

This handoff records the original installation snapshot. Its disabled/404
observations below are historical, not statements about current production.
Subsequent operator restarts exposed discovery; later browser tests reached
consent approval. The account display and exact-callback CSP corrections are
included in this candidate. Confirm live status/logging and Desktop completion
separately; no end-to-end success is implied by the installation snapshot.

## Desktop 1.0.18 candidate

The supplied Desktop handoff reports actual version1.0.18 / protocol1 using
`alfador-tracker-windows`, explicit legacy login only, and no automatic fallback.
These are client-reported controls, not independently inspected client evidence.
`desktop-1.0.18-independent-account.md` was referenced but not supplied here.

Live acceptance must cover approve/deny, partial scopes, game-filtered lists,
known detail reads, serialized refresh, atomic credential persistence/restart,
offline logout warning, online revoke with `token_type_hint=refresh_token`,
browser family revoke, and unchanged legacy credential bytes/other devices.
Record only safe status/correlation metadata, never secrets or private payloads.

## Verified state

- Additive production MySQL schema installed after a full, gzip/CRC-verified backup.
- Registration is **disabled**, allowlist contains only Ryven (owner 1).
- Legacy listener keys are unchanged; no legacy/game table schema was changed.
- 77 isolated Tracker, QuestLink and desktop-route tests passed.
- Real MySQL synthetic tests: one successful simultaneous code exchange;
  refresh replay revokes its family; revocation before final read denies output.
  Synthetic fixtures removed; no real-account credentials emitted.
- Owner read projections validated against 5 builds and 15 Journeys.
- Running service has not loaded these routes: live manifest returned 404.
- Real browser sign-in, refresh/logout and Desktop end-to-end remain pending.
- No claim of OWASP certification, formal penetration testing or restore rehearsal.

Backup receipts (operator only):
`backups/alfador-tracker/20261104T044318359283Z/receipt.json` and
`installation.json`. The adjacent SQL archive contains private production data;
do not copy it to Desktop/Core, commit it, or include it in this handoff.

## Boundaries and registration

Public native client: `alfador-tracker-windows`.
Audience: `questlog.alfador-tracker.v1`.
No client secret or hardware/binary attestation is implied by that identifier.

Allowed scopes, independently selectable and explicitly approved:

- `tracker:profile:read`
- `tracker:builds:read`
- `tracker:journeys:read`

No sync/write scope, AI authority, Core forwarding, Corvus credential reuse,
legacy listener-key rotation, QuestLink impersonation or browser-cookie fallback.
Local Tracker remains usable without authentication or AI.

Access token: 600 seconds. Rotating refresh token: 30-day idle / 90-day absolute.
One-use authorization code: 60 seconds; browser transaction: 300 seconds.
Refresh reuse revokes the family. Serialize refreshes; persist the replacement
atomically before reuse. If a successful refresh response is lost, sign in again
rather than repeatedly replaying the old refresh token.

Each approved sign-in creates an independent family, up to 10 active families
per owner. Reusing an installation label cannot replace another family.
Device names/installation IDs are untrusted labels, not authentication proof.
Human recovery/revocation: `/alfador-tracker/devices/` (QL browser login + CSRF).
Operator disable revokes existing client families; re-enable does not revive them.

## Exact routes and machine contract

Source schema: `app/alfador_tracker/openapi.json`.
After service reload, public discovery:

```text
GET /api/v1/alfador-tracker/manifest/
GET /api/v1/alfador-tracker/openapi/
```

Browser authorization:

```text
GET /alfador-tracker/authorize/
POST /alfador-tracker/authorize/
```

GET parameters: `response_type=code`, fixed `client_id`, `redirect_uri`, exact
space-separated scopes, random `state`, `code_challenge`,
`code_challenge_method=S256`, truthful `app_version`, `protocol_version=1`.
State: 43–128 URL-safe characters; S256 challenge: 43 characters.

Registered redirect policy: HTTP, literal `127.0.0.1`, exact
`/alfador-tracker/callback`, port 1–65535. Only port varies; no localhost, LAN,
userinfo, query, fragment or wildcard host/path. Bind loopback before opening
the browser. Verify state locally before exchange and close the listener.
Browser approval is separate from GET and uses the existing QL login + CSRF.
Consent-page and consent-redirect CSP extend `form-action` only with the exact
validated transaction callback, including its port/path. This permits browsers
that enforce form-action on the 303 destination; no site-wide loopback wildcard
or script/connect/frame permission is added. Real-browser handoff still requires
acceptance testing; a successful consent audit alone does not prove code exchange.
The callback has a temporary code/state, never access/refresh tokens. Strip the
query immediately; serve a generic no-referrer page without third-party assets.

Native request headers:

```text
X-App-Version: <truthful released application version>
X-QuestLog-Protocol: 1
Authorization: Bearer <access token>
```

Bearer header applies to private reads, not token issuance. Version floor is
1.0.15, not a claim that Desktop 1.0.15 implements this protocol. Publish the
adapter with its actual version. Native routes reject cookies, Origin headers,
legacy listener keys and owner/actor overrides. Send no browser cookie jar.

```text
POST /api/v1/alfador-tracker/token/
POST /api/v1/alfador-tracker/revoke/
GET  /api/v1/alfador-tracker/me/profile/
GET  /api/v1/alfador-tracker/me/builds/
GET  /api/v1/alfador-tracker/me/builds/{build_id}/
GET  /api/v1/alfador-tracker/me/journeys/
GET  /api/v1/alfador-tracker/me/journeys/{journey_id}/
GET  /api/v1/alfador-tracker/me/journeys/{journey_id}/bosses/
```

All native POSTs are `application/x-www-form-urlencoded`; unknown, repeated,
missing and server-owned fields are rejected. Code exchange fields:
`grant_type=authorization_code`, `client_id`, `code`, `state`, `code_verifier`,
`redirect_uri`, random persisted `installation_id`, bounded `device_name`.
Refresh fields: `grant_type=refresh_token`, `client_id`, `refresh_token`.
Revoke fields (all required): `client_id`, `token` (refresh token), and
`token_type_hint=refresh_token`; idempotent empty HTTP 200. Missing or incorrect
`token_type_hint` returns HTTP 400 without revoking the family.
Logout revokes the family then removes encrypted local credentials. If offline,
clear local credentials and tell the player remote revocation is unconfirmed;
browser device management can finish it.

Token response includes `token_type`, `access_token`, `refresh_token`,
`expires_in`, `scope`, `device_grant_id`, `refresh_idle_expires_at`,
`refresh_absolute_expires_at` (see schema for exact types). Never forward any
credentials to AI/Core, telemetry, URLs or logs. Use OS-protected local storage.

Reads derive owner solely from the credential; resource IDs are opaque,
non-capability identities. Cross-owner and nonexistent IDs return identical 404.
Games: `elden_ring`, `err`. Lists accept `limit` (default25/max50), signed `cursor`
and documented game filters. Cursors bind owner, client, game and filters.
Preserve local save locks: these projections do not authorize importing or
overwriting local saves or site builds. No automatic synchronization.

Builds return curated saved inputs and named equipment, not share tokens,
overlay keys or arbitrary bootstrap data. Unsupported item resolution is explicit.
Journey storage has no authoritative updated timestamp: `updated_at` and
`ng_plus` are null when not stored. Revisions are content digests, not counters.
Saved Great Rune is null with a warning when the source table has no such field.

Errors: `error`, bounded `error_description`, correlation `request_id`.
400 malformed/invalid grant; 401 invalid credential; 403 disabled/scope denied;
404 missing/foreign; 409 family cap; 413 oversized; 415 wrong content type;
426 unsupported application/protocol; 429 rate limited; 503 unavailable.
Browser CSRF rejection can be HTML; do not parse browser responses as native JSON.

## Resource, privacy and operational limits

Private responses: no-store/no-cache, no-referrer, nosniff, Vary Authorization.
Input body 8 KiB; query 4 KiB; response 512 KiB. Minimum polling 30 seconds.
SQL-backed IP limits: 180 reads/minute or 30 discovery/token requests/minute;
per-family reads120/minute, burst20/second; refresh30/minute. Respect Retry-After.
Application budget10 seconds with short DB-operation timeouts, not a hard
real-time execution guarantee. No new background scanning or game-process access.
Audit retention180 days. Hourly pruning template:
`deploy/cron/alfador-tracker-prune` (not installed).

## Operator activation — still required

Issuance must remain disabled until authorization queries/referrers cannot enter
proxy/Gunicorn access logs. Existing logging was not verified safe; sudo requires
the operator password. Source log configuration alone is not deployed protection.

1. Include `deploy/alfador-tracker/nginx-log-format.conf` inside nginx `http {}`.
   Change every relevant existing `access_log` format to `questlog_no_query`.
   Do not add a second logger while leaving an unsafe one enabled.
2. Add `--config /srv/ch-webserver/deploy/gunicorn_security.conf.py` to the
   existing Gunicorn service invocation, preserving all other arguments. Inspect
   existing configuration first; do not replace the whole service unit blindly.
3. Validate nginx, reload it and restart QuestLog with the operator's sudo access.
   Check effective configuration using a benign sentinel query: it and referrers
   must be absent from every relevant log. Never test redaction with a real code.
4. Confirm manifest returns200 with `enabled:false` and OpenAPI returns200.
5. Only after those checks, run from `/srv/ch-webserver`:

```bash
chwebsiteprj/bin/python manage.py manage_alfador_tracker configure --owner-user-id 1 --enable --confirm-log-redaction
chwebsiteprj/bin/python manage.py manage_alfador_tracker status
```

Emergency stop:

```bash
chwebsiteprj/bin/python manage.py manage_alfador_tracker configure --owner-user-id 1 --disable
```

Then test real browser consent/denial, code exchange, reads, serialized refresh,
logout/browser revoke, other-owner denial and unchanged legacy Tracker sign-in.
Record live results before calling the Desktop candidate install-ready. No
credential should appear in chat or test output. Desktop integration remains a
separate candidate and must not silently replace the legacy flow.

## Separate Journey migration proposal — not enabled or approved

Authentication and read-only browsing do not prove that a new opaque Journey ID
is the same identity as an existing Desktop legacy binding. Keep independent
Journey linking disabled until a separately reviewed migration is accepted.
Do not match by display name, game or character name alone.

Preferred proof design, subject to inspection of the exact Desktop hash scheme:

1. Desktop identifies the existing locked binding locally without releasing its
   capability token to the renderer, Core or model. It preserves the original
   save/game/slot/character locks and legacy identity byte-for-byte.
2. A separately designed owner-authenticated verifier resolves the selected
   opaque Journey under that owner and compares an explicitly versioned legacy
   fingerprint using server-held source identity. The fingerprint must never
   authorize reads/writes or be accepted as a bearer credential. Existing native
   routes/scopes remain unchanged; do not add this verifier implicitly.
3. The proof must bind owner, exact old/new identities, game, revision, client,
   expiry and a one-use challenge. Confirm resistance to replay, foreign-owner
   substitution, stale revisions and conflicting mappings before approving it.
4. Desktop presents both identities and existing lock details for deliberate
   human confirmation. Confirmation may add an alias, not silently rewrite,
   weaken or remove the original lock. Conflicting identities fail closed.
5. Validate rollback and retain old data/bindings. Test existing local saves,
   other devices, duplicate names, changed slots and mismatched games.

The exact hash normalization and server source fields have not been verified;
therefore no proof endpoint, mapping or automatic migration is implemented.
Alternative: a separately reviewed human migration UI showing both identities
and all local locks, with explicit confirmation and reversible alias storage.
Do not interpret authentication consent as migration approval.
