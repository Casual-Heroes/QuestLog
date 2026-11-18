# Independent AI Steam activity — implemented Server A contract 1.0.1

Date: 2026-11-11. This supersedes the activity proposal as a source contract.
Implementation and additive schema installation are complete. **The activity
transport has not been installed/reloaded; activity and v2 issuance are off.**
Existing v1 AI authority remains enabled for owner 1, with unchanged grants.
No credentials were issued. This is not Core/Desktop or live owner acceptance.

## Exact discovery and wire

- GET `/api/v1/alfador-ai/activity-manifest/`: `activity-manifest-disabled.json`
  is its expected disabled shape after the operator reload. `implemented`
  describes source support; `enabled` reports the effective registration gate.
- GET `/api/v1/alfador-ai/manifest/`: existing v1 discovery plus
  `activity_manifest_endpoint` and `consent_versions_supported`. Until enabled,
  the latter contains only `alfador-ai-connect-v1`; existing scopes stay intact.
- GET `/api/v1/alfador-ai/openapi/`: authorization API **1.1.0** containing
  unchanged v1 schemas plus explicit v2 alternatives and activity contract
  **1.0.1**. Packet `openapi.json` is that combined document.
- POST `/api/v1/alfador-ai/steam-activity/`: fixed mTLS Core workload and body
  exactly `{token, device_id, audience}`. Audience is `alfador.core.ai.v1`.
  Scope `ai:activity:read` requires conversation and v2 explicit consent.
  `activity.openapi.json` is the standalone contract. Public Django denies
  even forged mTLS headers; only the private origin listener serves the read.

Same issuer, client `alfador-ai-windows`, access/refresh lifetimes, PKCE, callback
policy and workload certificate as existing independent AI. V1 pending requests,
token responses, refresh and introspection retain their previous shapes.
V2 native authorization explicitly adds `consent_version=alfador-ai-connect-v2`.
Browser consent cannot change the bound version or add unrequested scopes.
Activity and local observations are separate, unchecked options. Declining
activity may yield a conversation-only v2 grant; it still uses v2 receipts.

The subject/grant/device/scopes/token epochs in an activity receipt match that
request's verified grant. No SteamID, owner database ID, key, library or profile
is returned. Neither Tracker nor Corvus credentials are accepted. There are no
Journey writes, automatic relinking, private research or local observations.

## Timing and state

- Healthy requests start every **15 seconds**, request-start to request-start.
- Shared upstream refresh becomes eligible at **30 seconds** observation age.
- Hard freshness deadline is original observation +60 seconds, clipped to access
  expiry. Cached receipts never renew it. Failure/staleness clears game state;
  missing gameid means unknown, not confirmed offline or exit.
- HTTP budget: 24 combined reads/owner/rolling minute; 6 AI reads/grant/minute;
  existing Corvus cap remains 6/owner/minute. Upstream is shared: at most two
  attempts/owner/rolling minute, spaced at least 30 seconds. Link changes and
  cache eviction do not reset these durable InnoDB budgets or failure cooldowns.
- Shared cache holds observations only, keyed by a durable link generation.
  Every normal Steam link/unlink changes that generation, including same-ID
  unlink/relink. Cache never grants authorization. Initial and final owner,
  grant, link and preference checks fence in-flight results. No account/grant
  row lock survives across upstream network I/O.
- Errors are bounded and private/no-store. Healthy 200 has no Retry-After header;
  honor error Retry-After. Core must clear stale evidence and reject old actor
  generations, cancel its own worker on disconnect/revoke, and keep independent
  introspection running. Steam errors do not confer authority or prove exit.
- Steam app 1245620 remains ambiguous. Distinguishing Reforged from vanilla
  requires independently consented, fresh complete local module evidence.

Activity uses a separate Unix socket, two workers, backlog 32 and 10-second
worker timeout. Origin proxy read timeout is 8 seconds; Core uses HTTP 8/wrapper
9 seconds. Introspection stays on its existing separate 5-second workers.
Cloudflare cannot forward the Core client certificate: use the existing
operator-configured origin transport to 192.168.1.154, retaining the fixed HTTPS
hostname, SNI, normal server-certificate verification and the client certificate.
Never disable TLS verification, borrow another credential or accept identity
headers from a public caller. No Server B files were changed by this work.

## Server A installation, without issuing v2

Additive schema already installed after a CRC-verified private full backup:
`/srv/ch-webserver/backups/alfador-tracker/20261111T141925596004Z`.
The new policy row is disabled. No existing client/grant was elevated.

Owner-run transport install (root is needed; the installer never reloads):

```bash
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/install_alfador_ai_activity.py --install
```

It validates current trust and service identity, checks the existing error-log
receiver, backs up exact files, adds a separate location/unit, validates nginx
and systemd, and rolls back candidate files if validation fails. Review its
receipt, then execute its printed operator commands:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now questlog-ai-activity.service
sudo systemctl restart questlog-ai-introspection
sudo systemctl restart casualheroes
sudo systemctl reload nginx
```

After workers have drained, verify the effective logging controls and public
site smoke with the existing `scripts/security/verify_tracker_logging.py
--verify-active`. Verify discovery reports activity disabled and v1 still works.
A certificate-authenticated invalid synthetic token must return JSON 403
`activity_not_enabled` while the gate is off. No-certificate access stays 403.
Do not test with another person's credential or paste any real token in logs.

## Compatibility and explicit pilot activation

**Core r53 is v1-only. Do not enable v2 with r53.** Core/Desktop first implement
strict v1/v2 grants and `alfador.ai-connection-receipt.v2`, with the independently
granted `capabilities.steam_activity_read`. Verify their compatibility and
actor-isolation/lifecycle tests using the packet's synthetic fixtures.

Only after those builds and effective transport/logging are verified, the owner
may run `manage_alfador_ai configure-activity` with the actual
`--verified-core-release` and `--verified-desktop-version`, and explicit
`--confirm-v1-v2-compatibility --confirm-activity-transport --confirm-log-redaction`.
This does not change the existing owner allowlist, upgrade old grants, issue
tokens or restart services. No guessed release values are supplied here.

Fresh v2 browser consent is then required. Verify real owner-only Steam activity
and optional module evidence end-to-end. A successful HTTP GET alone is not
acceptance. Revoke during lookup, preference off, unlink/relink, stale data,
sharing disabled, renewal/reconnect and delayed old results must all be checked.

Rollback: `manage_alfador_ai disable-activity` disables v2 and revokes v2 families
only; v1 remains intact. Never roll back by changing an existing v1 grant into
v2 or by removing private data checks. Transport backups contain exact previous
files; restoration/reload is an owner operation. Leave additive tables in place.

## Evidence

See `acceptance-state.json` for exact test and installation states. InnoDB tests
use disposable negative-owner fixtures, preserve legacy keys and real account
rows, and emit no fixture tokens. Isolated nginx TLS tests use ephemeral local
certificates, not production credentials. Synthetic receipts/fixtures are not
live evidence. No claim of OWASP certification is made.
