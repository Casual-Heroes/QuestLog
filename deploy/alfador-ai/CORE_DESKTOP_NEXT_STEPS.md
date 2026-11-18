# Core/Desktop next steps — verified Server A pilot

Server A discovery is live and enabled for the operator-approved owner-only
pilot. This packet confirms Server A transport/registration, NOT a completed
AI sign-in, Core actor, Desktop release or private-research permission.

## Core on Server B

1. Install the public signed client certificate permanently as
   `/etc/alfador-core/mtls/client.crt`, readable by the actual Core service user.
   `/tmp/core-server-b.crt` was a manual test location, not a deployment path;
   PrivateTmp and normal cleanup can make it unavailable to a service.
   Preserve the existing service-only private key at
   `/etc/alfador-core/mtls/client.key`. Never send that key to Server A,
   Desktop, renderers, logs or the model. Inspect the effective service user,
   ownership, modes and ACLs rather than assuming them.
2. Expected signed certificate file SHA256:
   `fba1d6dfe4c8dac50be54f1d88c393a1dac338e9f5d0daa1cba3bb20383bfad0`.
   Valid until 2026-12-10 14:45:12 UTC. Arrange reviewed certificate/CRL renewal
   before expiry; do not disable validity or revocation checks to avoid renewal.
3. Retain this exact introspection URL:
   `https://questlog.casual-heroes.com/api/v1/alfador-ai/introspect/`.
   For THIS operation only, use an operator-configured direct-origin connector
   to `192.168.1.154:443`. Keep TLS SNI/hostname verification against
   `questlog.casual-heroes.com`, normal server CA verification, the service
   client certificate/key and the fixed POST path/audience. There must be no
   caller/model-selectable destination, proxy, URL or TLS-verification switch.
   Use the platform's normal server certificate trust. The bundled private
   **client CA** is not a replacement trust root for QuestLog's public HTTPS
   server certificate.
4. Do not use Cloudflare DNS routing for origin mTLS, downgrade to HTTP, use
   `verify=False`/curl `-k`, accept identity headers from callers, or fall back
   to Corvus/Tracker credentials. Avoid a machine-wide hosts-file override:
   other QuestLog/Tracker/browser calls should retain their intended routing.
   Native browser/PKCE routes remain normal public HTTPS routes.
5. The confirmed direct probe returned HTTP 200, request ID
   `_1oLqXHeJl28F8enV0ZxtQdx4ZZoFpRqVlSIyw3eJE4`. Server A's matching
   audit decision was deny because the token was intentionally fake, not
   because the certificate failed. A real AI actor still needs an actual
   owner-approved AI access token and fresh introspection on protected work.
6. Keep the supplied Core contract's two-second recheck, operation/output
   checks, bounded timeouts, cancellation, owner/device isolation and receipt
   validation. New native access tokens establish new connections/receipts.
   Use the installed `alfador-promote-release` workflow for reviewed Server B
   changes; Server A has not changed Server B code or configuration.

The non-secret public certificate bundle contains ca.crt, core-server-b.crt and
ca.crl. It contains no service key, CA key, account access/refresh token or device
credential. It is suitable for integrity checking and public-cert installation.

## Desktop

Use the supplied OpenAPI, live discovery and independent AI client
`alfador-ai-windows`; keep Tracker registration/credentials separate. Follow
SERVER_A_HANDOFF.md for exact JSON authorization, PKCE callback, exchange,
renewal and revocation fields. AI conversation and observation sharing remain
off until their explicit consent and local opt-in requirements are met.

This version grants only ai:conversation and optional ai:observations.
`resources` is empty; selected private QuestLog research and AI build/Journey
writes are unsupported. Never substitute an existing shared Corvus service
key to expand the AI connection's authority.

## Remaining end-to-end acceptance

Test real owner approval/denial, unchecked observations, fresh Core receipt and
conversation, optional local sharing, access renewal/new connection, revocation
during protected work/speech, offline disconnect, and Tracker-only/AI-only/both/
neither. Confirm no Tracker counters, save bindings or grants change when AI
disconnects. The verified dummy-token mTLS probe does not prove these behaviors.
