# Tracker gameplay SSE sidecar — source candidate, not deployed

No route registration, database installation, scope changes, service activation
or production latency acceptance is supplied by this component.

## Fixed interface

Native GET `/api/v1/alfador-tracker/gameplay/stream/{journey_id}/`, opaque
22–80-character Journey ID. Required headers: `Authorization: Bearer <qata access
token>`, `X-App-Version: <semver>`, `X-QuestLog-Protocol: 1`. Optional
`Last-Event-ID` is a lowercase 64-hex revision. No query parameters, request body,
cookies, Origin, owner selectors, legacy credentials or CORS grants.

The only provider is synchronous
`app.alfador_tracker.gameplay.stream_frame(raw_token, app_version, protocol,
journey_id, after_revision)`, returning exactly `revision` (64 hex), `state`
(authoritative JSON object) and `owner_key` (opaque hash, never emitted).
It raises `protocol.TrackerError`. The provider is supplied by the gameplay
implementation, not this transport. Missing provider fails closed with 503.

Provider responsibilities on EVERY call: authenticate access token/client/app
version/protocol/scopes, check revocation, owner/Journey/binding authority and
feature policy; perform a consistent read-only snapshot; project authoritative
clocks and freshness/observed times without activating or heartbeating gameplay;
exclude credentials/private service fields from state; close thread-local DB
resources and enforce bounded DB execution/lock timeouts. `after_revision` is
a comparison hint, never authority or a promise of historical replay. Return
the complete current state even when the revision is unchanged. No provider
exceptions, tokens or owner hashes appear in response bodies/logs.

## Delivery

SSE event types: `snapshot` initially, `resync` initially on reconnect with
Last-Event-ID, then `revision` when changed and `tick` when unchanged. Each has
`id: <revision>` and JSON `data: {"revision": ..., "state": ...}`. Every tick
comes from a newly authorized provider snapshot, not a locally animated clock.
Reconnect always supplies full current state; intermediate coalesced revisions
may be skipped. Client replaces its state; it must not replay ticks as events.
No monotonic ordering is inferred from hashes.

Provider checks every 0.5s after completion with a 0.4s deadline (healthy cadence
at most 0.9s, subject to scheduler delay). Errors, revocation, owner changes,
oversized/invalid JSON or unavailable provider terminate delivery; reconnect
must reauthorize. Before headers, bounded generic JSON errors use 400/401/403/
404/409/426/429/503. After headers the socket closes without sensitive errors.
Desktop must mark disconnected data stale and resync; no offline clock or
replay guarantee is implied. Latency/freshness are UNACCEPTED targets until
real ingestion-to-display, independent clock advancement and revoke/reconnect
tests are measured with the complete gameplay provider and Desktop.

One sidecar process: 32 connections globally, 2 per authenticated owner; 4
concurrent synchronous provider calls via bounded `asyncio.to_thread` admission.
No waiting request queue for provider capacity. Initial connections count before
auth; owner limit is charged only after provider validation. Timed-out threads
retain their capacity until finished, so a stuck provider fails closed rather
than launching unbounded replacement threads. Threads cannot be forcibly killed;
provider DB timeouts are a deployment prerequisite.

Each connection retains one in-flight and one coalesced latest frame (maximum
128 KiB each); no event backlog. Socket writes time out after 3s. Independent
auth task closes slow writers on failed authorization rather than waiting for
their write timeout. Transport high watermark is 16 KiB; kernel/proxy buffers
are finite but not included in the JSON frame bound. Shutdown cancels streams;
the service manager must bound shutdown if a provider thread is stuck.

## Operator prerequisites (not executed)

Review `gameplay-stream.service` placeholders, effective service user/group,
approved configuration boundary, database/cache access and nginx socket access.
It is intentionally NOT installable unchanged. Run a single aiohttp process on
`/run/questlog-tracker/tracker.sock`; do not add this route to synchronous
Gunicorn, or multiply workers and inadvertently multiply in-process limits.
No uvicorn/Redis dependency. Requires site's installed Django and aiohttp.
Use only the fixed production provider, never client-selected adapters.

Review/include `gameplay-stream.nginx.conf` under HTTPS only. No access logging
for this location, no raw-query error logging, buffering/cache/CORS wildcard.
Global/default-vhost/HTTP redirect logging must already redact query/referrer
and credentials, including malformed requests rejected BEFORE location routing.
The existing redaction verifier and operator review remain required; this
snippet alone does not prove effective deployment. Inspect inherited CORS and
logging directives. Systemd stdout/stderr are disabled to prevent framework
tracebacks leaking secrets; transport failures intentionally reveal no details.
Main/provider security audits must use structured, redacted event fields only.

Tests: `chwebsiteprj/bin/python -m unittest app.alfador_tracker.test_gameplay_stream`.
These fake-provider tests prove transport invariants, not database authorization,
new gameplay capabilities, production load or real end-to-end latency.

Source acceptance, 2026-11-08: **22 tests passed**, including all 32 global
slots across distinct authenticated owners, two-owner-slot enforcement,
disconnect cleanup, provider timeout/cancellation slot retention, four-call
concurrency ceiling, authorization failure during a stalled writer, 3-second
write-deadline logic (shortened test clock), reconnect/full resync, exact 128 KiB
frame boundary and SSE escaping. Test listeners were ephemeral loopback-only;
no database, scope registration or production services were touched. The
systemd/nginx artifacts are uninstalled templates, not runtime-verified config.
