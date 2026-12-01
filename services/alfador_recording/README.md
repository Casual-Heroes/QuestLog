# Alfador recording client — review candidate, not deployed

This bundle targets only the exact controller supplied for review. It adds
manual, fixed-phrase voice markers to the QuestLog recording contract. It does
not install itself, contact Server B during tests, start providers, run a model,
provision credentials, or modify the running QuestLog service.

## What was found

The uploaded controller has local- and remote-brain modes, existing wake/mute
controls, native Meld clip requests, and optional event sinks used by Core.
It has no CreatorOS recording adapter, recording token, recording scope
discovery, or recording-event handler.

The candidate intercepts exact recording phrases after existing speech consent
checks, before model processing. The Windows remote body does not make the site
write: the local brain's Controller instance owns it. Existing `clip that` native
Meld behavior is unchanged. `mark clip` creates an editing marker only, not a
media clip. No model tool is granted recording access.

## Safety boundaries

- Off by default; a separate recording-only token is required. Do not reuse the
  read-only QuestLog game-data token or broad CreatorOS token.
- HTTPS origin is fixed to QuestLog; redirects, environment proxy credentials,
  arbitrary URLs, cookie auth, compressed response bombs and oversized responses
  are not accepted.
- Each explicit command fetches current routing metadata, checks browser arming,
  and binds the POST to the exact ID/revision. No cached authority, background
  scanning, death detection or persistent/offline write queue.
- Before sending or retrying a write, recheck mode, mute and controller version.
  An already-sent request cannot be guaranteed to be cancelled by later mute;
  uncertain outcomes must be checked on the site, never reported as unsaved.
- At most one in-flight capture, eight seconds overall, three seconds per HTTP
  attempt, and one same-key/body/session retry for a transport failure. No retry
  or retarget on conflict. Authentication/scope failure suspends capture until
  operator intervention/restart; 429 backs off. No secrets or server error text
  are sent to the model, logs or Desktop.
- QuestLog still enforces owner, approved client identity, exact scope, grant
  expiry, revision, freshness, rate budgets and fixed allowed operations.
- The callback is scheduled separately so recording HTTP does not block the
  socket's mode/mute handler. No requests run while idle.

## Review on Server B — do not restart anything yet

Use Python 3.11 or newer and the controller's existing virtual environment with
aiohttp installed. These commands only produce/review a patch and run tests.
They do not import the full controller or run its provider code.

From the extracted bundle directory:

```sh
python build_controller_patch.py /srv/alfador-core/current/cc_controller_service.py
```

If it says the source differs, stop and provide the current source for review.
The guard permits CRLF/LF differences only. Do not force a fuzzy patch onto an
unreviewed release. The generated unified diff is also included as
`cc_controller_service.recording.patch` for inspection.

Optional: create a separate candidate file for review without touching the live
controller (refuses to overwrite an existing destination):

```sh
python build_controller_patch.py /srv/alfador-core/current/cc_controller_service.py \
  --candidate-output /tmp/cc_controller_service.recording-candidate.py
```

Do not start that candidate as a service until the remaining integration gates
below are complete.

Run the offline tests against the actual controller file:

```sh
ALFADOR_REVIEW_CONTROLLER_SOURCE=/srv/alfador-core/current/cc_controller_service.py \
  python -m unittest discover -s tests -v
```

## Still required before installation

The uploaded file alone does not prove which Core launcher imports Controller or
how Core passes device events and results through its allowlist. Please supply
the Core entrypoint and its authenticated device-event/transport handler, with
credentials removed. No remote access is requested.

Before enabling capture:

1. Verify the actual Core entrypoint uses this Controller and calls
   `close_recording_capture()` on shutdown. Standalone main is patched; an
   importing Core service needs its own shutdown hook.
   Also verify authenticated propagation of Desktop mute/Standby/Off and
   disconnects to the brain's version/permission state. In the supplied file,
   set_mode()/set_muted() change local state, while core.hello requests ACTIVE;
   this file alone does not establish remote cancellation of pending writes.
   Do not activate remote-mode capture until this boundary is tested.
2. Verify Core's existing event routing can forward `RECORDING_CAPTURE_RESULT`
   receipts. The candidate sends only `{code, uncertain}`, not private history.
   A UI must not claim a saved marker for an unknown outcome.
3. Implement/test authenticated Meld recording-state events and Stream Deck
   commands in the actual Core/Desktop protocol. They are deliberately NOT
   invented by this bundle; no new unauthenticated HTTP control route is added.
4. Finish the QuestLog staging MySQL concurrency tests and schema/outbox rollout
   described in `deploy/creatoros-recording.md` in the site repository.
5. Install the reviewed controller changes plus `creatoros_recording.py` through
   the normal release process, not by overwriting an unbacked-up current symlink.
6. Provision the dedicated recording token with an explicit 1–365 day expiry on
   QuestLog (never-expiring credentials are not allowed) and approve its
   non-secret client key. Put the secret only in Server B's approved restricted
   service environment, never in source or a browser. Keep capture disabled until
   both ends are ready. `.env.example` intentionally contains empty values.
7. Enable `CC_CREATOROS_RECORDING_ENABLED` explicitly, then perform a controlled
   service restart. Test no-session, unarmed, pause, end, revoked-token, conflict,
   lost-response and offline cases with the real service before normal use.

## Files

- `creatoros_recording.py`: isolated recording client and exact phrase parser.
- `cc_controller_service.recording.patch`: narrow controller integration diff.
- `build_controller_patch.py`: reviewed-source guard and reproducible patch output.
- `tests/`: offline client and AST-only controller integration tests.

No deployment, token rotation, service restart, Core protocol integration, or
MySQL validation is implied by passing these offline checks.
