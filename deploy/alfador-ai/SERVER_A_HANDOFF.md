# Independent Alfador AI — Server A implementation 1.0.0

Server A acknowledges `alfador.ai-core-desktop-trust-contract.v1` version
1.0.0 supplied on 2026-11-10. The Core candidate's implementation, promotion
and tests are supplied claims, not independently verified by Server A.

## State

Source implementation, tests and installation evidence are provided here.
The additive AI-only schema is now installed after a verified private backup.
Its registration is now enabled for owner 1 only, following explicit operator
activation. No real owner grants existed at the recorded acceptance check.
Real InnoDB code-exchange, refresh-replay and revoke/refresh races passed using
disposable negative-owner fixtures; fixture rows were removed and legacy keys
were unchanged. See `installation-acceptance.json` for the dated safe receipt.
The operator installed and activated the mTLS ingress, private listener and
retention timer. Direct Server B-to-Server A mTLS reached the application with
HTTP 200; the intentionally synthetic token was correctly inactive. Missing
certificates and forged identity headers were rejected with HTTP 403.
Public discovery returns HTTP 200 and enabled=true. Ordinary home/login pages
remain HTTP 200. See `CORE_DESKTOP_NEXT_STEPS.md`: Cloudflare termination is not
the authenticated origin connection. Server B needs a fixed per-endpoint direct
origin connector while retaining the exact HTTPS hostname and TLS verification.
Existing Tracker, Corvus,
listener keys, grants and save locks remain separate. A reboot alone cannot
install the AI schema or provision mTLS trust. Desktop AI browser integration,
Core actor acceptance and real owner consent remain separate work.

The API implements conversation and optional observations only. Private
QuestLog research, game-data tool authority, build/Journey writes, moderation,
deletion and arbitrary device actions are NOT granted. Existing shared Corvus
credentials are not a fallback. `resources` is always empty.

## Native machine contract

Discover `GET /api/v1/alfador-ai/manifest/` and
`GET /api/v1/alfador-ai/openapi/`. The generated OpenAPI is 3.1, API version
1.0.0; `app/alfador_ai/wire.py` is the canonical source. Discovery is public,
uncached and returns enabled=false when the registration/schema is absent.
Enabled means registered, not proof of transport or owner acceptance.

1. Bind the OS-assigned loopback listener before starting authorization.
2. POST JSON to `/api/v1/alfador-ai/authorize-request/`:
   client_id=alfador-ai-windows, response_type=code, redirect_uri, scope,
   random state, code_challenge, code_challenge_method=S256, device_id.
   No owner override. State is 43–128 base64url characters. Device identity is
   1–128 characters from `[A-Za-z0-9._:-]`. PKCE challenge is 43 base64url chars.
3. Open only the returned fixed-issuer authorization_url in the external browser.
   The browser authenticates the owner, binds its session, shows **Connect
   Alfador AI**, and separately offers unchecked observations when requested.
   Approval grants conversation plus only observations explicitly selected.
   Cancellation returns error=access_denied and state, with no code.
4. Callback is exactly `http://127.0.0.1:<port>/alfador-ai/callback`, canonical
   decimal port 1024–65535. No host aliases, IPv6, query/fragment, userinfo or
   encoded path. Only code/state or error/state appear in the callback.
5. POST JSON to `/api/v1/alfador-ai/token/` with grant_type=authorization_code,
   client_id, code, code_verifier, state, identical redirect_uri and device_id.
   The code is single-use, valid 60 seconds; original authorization lasts
   300 seconds. Exact device/URI/state/PKCE binding is required.
6. Token response contains access_token, refresh_token, token_type=Bearer,
   expires_in (at most 600, clipped to the grant's absolute expiry), issued_at,
   expires_at, granted scope,
   refresh_idle_expires_at and refresh_absolute_expires_at (integer UTC epochs).
   Keep these credentials encrypted outside renderers, model context and logs.
7. Renew at the same token route with grant_type=refresh_token, client_id,
   refresh_token and device_id. Serialize renewal and atomically replace both
   credentials. Refresh rotates once; replay revokes that AI grant family.
   Idle expiry is 30 days, absolute expiry 90 days. Access tokens never extend
   through introspection. A new access token needs a new Core connection/receipt.
8. Revoke through `/api/v1/alfador-ai/revoke/` with client_id, token (refresh),
   token_type_hint=refresh_token, device_id. Success is `{}` even for unknown
   credentials; failure/timeout is not confirmed revocation. Browser revocation
   is independently available at `/alfador-ai/connections/`, owner-filtered and
   CSRF-protected. No Tracker connection is revoked.

All native POSTs are strict JSON objects, max 4096 bytes; unknown/duplicate keys,
non-string fields, nonfinite JSON, cookies, Origin, bearer/legacy/owner headers
and query parameters are rejected. Errors contain only error and request_id.
429 includes Retry-After:60. Native budget: 30 requests/min/IP; introspection:
3600 requests/min/allowlisted workload. Fixed DB pool, 2-second pool/lock bounds
and 3-second DB connection/read/write bounds are inherited as infrastructure,
not as Tracker authority. Core's supplied 4/5-second timeouts remain mandatory.

Lost code-exchange responses are not replayable recovery credentials: restart
browser sign-in, then revoke orphaned connections through the account page.
Never retry a potentially consumed refresh automatically. Start a new explicit
authorization if renewal receipt was lost; replay can revoke the old family.
There is no credential recovery endpoint and no implicit scope elevation.

## Core introspection

Exact fixed route: POST
`https://questlog.casual-heroes.com/api/v1/alfador-ai/introspect/`.
The ordinary public Django route rejects ALL calls, including forged mTLS
headers. Only the dedicated private Unix WSGI listener behind the approved
mTLS terminator serves this operation. It is not a general-purpose API proxy.

The terminator must validate chain, current CRLs, validity and clientAuth use
against an operator-provisioned dedicated private CA. It strips caller identity
headers and forwards only its verified TLS status and escaped leaf certificate
over `/run/questlog-ai/introspect.sock`. The app checks exact URI SAN
`urn:alfador:workload:alfador-core-server-b`, clientAuth EKU and validity again.
It does not accept a CN, API key, Tracker credential, JWT/JWKS, public identity
header or a certificate supplied to the public Django route.

`introspection.gunicorn.py` locks the listener to the fixed Unix socket and
provides a private-process marker. Never launch it on TCP, the public QuestLog
listener, a renderer or Core. Unix directory/socket access must be limited to
the inspected service identity and trusted proxy; choose actual identities
after inspecting existing ownership, groups and ACLs. No assumed chmod/chown
or unreviewed systemd installation is supplied.

Use `app.alfador_ai.introspection_wsgi:application` with that Gunicorn config.
`introspection.nginx.conf` is a prerequisite-dependent location fragment,
NOT an installed TLS configuration. Standard nginx client-certificate policy
is server-level, not path-level: turning on optional mTLS on the shared public
vhost may prompt ordinary browsers. Agree the ingress topology and certificate
trust with the operator before any live change; do not weaken this boundary
to avoid that review. Reuse the existing sanitized access/error logging pipeline.

Request JSON is exactly token, device_id, audience=alfador.core.ai.v1.
Response is exactly the supplied Core contract's active response, or
`{"active":false}`. No owner database ID, username, private record or credential
is returned. Scopes, owner health, device, pilot policy, expiry and revocation
are checked against current DB state on every call; there is no positive cache.
Malformed requests/transport failures are safe 4xx/503, not a guessed active
or offline state. HTTP errors are NOT active receipts.

Private certificate/key provisioning is out of band; service keys stay outside
Git/release archives with service-only access and mode 0600. Root/CRL trust
material is an operator configuration, not a caller-supplied path or URL.
Introspection uses short-lived per-minute request counters plus one append-only
audit event per grant/outcome window, avoiding a permanent row for every watcher
poll. Consent, exchange, renewal, replay and revocation are separate audit events.
The operator-installed hourly `questlog-ai-prune.timer` is active. It prunes
AI security metadata only, not Tracker, Journey, build or player records.

## Operator workflow and completion

1. Review the exact candidate and run source tests.
2. Completed: `manage.py manage_alfador_ai install`: approved full private backup first,
   then additive AI-only schema and a disabled registration. Repeat installation
   preserves existing registration; it never elevates Tracker grants.
3. Completed: private CA, signed Core certificate, CRL and ingress installation.
   The certificate's private key remains on Server B. Provisioning was out of band.
   Test missing/untrusted/expired/revoked certificates, wrong SAN/EKU and forged
   headers at the effective public and private ingress. Verify socket isolation,
   no public direct access and log redaction with non-secret sentinels.
4. Completed: `manage.py manage_alfador_ai verify-mysql` passed real InnoDB
   concurrent code-exchange/refresh/revoke checks against a disposable fixture.
   This does not claim live mTLS or owner/Desktop acceptance.
5. Completed by the operator: `manage.py manage_alfador_ai configure
   --owner-user-id <actual-owner-id> --confirm-mtls-transport
   --confirm-log-redaction`. Supply the complete intended allowlist. This
   operator attestation is not itself a live verification receipt.
6. Completed: owner-controlled service starts/reloads, live discovery, negative
   certificate/header probes, and direct Server B mTLS transport. Remaining:
   real browser consent, code exchange, Core voice, watcher expiry/revocation,
   separate Desktop observation opt-in and Tracker independence.

`manage_alfador_ai status` prints only safe registration state. `disable`
turns off issuance/introspection and revokes AI families so re-enable does not
resurrect them. `prune` retains security audits for 180 days and used refresh
digests until expiry for replay detection. No management action displays tokens.

Required acceptance matrix: neither, Tracker-only, AI-only, both; cross-token
rejection; partial/denied consent; owner/device mismatch; lost receipts; replay;
account disable; revocation during work; restart; forbidden public headers;
live mTLS CRL failures; unchanged legacy credentials and local tracking. Core
must independently stop protected operations/output and clear affected volatile
context as specified by its supplied contract. Server A source tests cannot
prove Server B cancellation or Desktop secure-storage behavior.
