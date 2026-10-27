# QuestLog Highlight Hunter

Highlight Hunter is a creator-owned local service plus QuestLog metadata and
public pages. Video remains on the streaming computer until the creator presses
Approve. Only an approved clip can enter the Drive upload lifecycle.

The scoring implementation is intentionally transparent rules plus adjustments
from that creator's prior approvals and rejections. It is not video analysis and
does not claim that an AI model inspected the MP4.

## Components and trust boundaries

- The local service accepts signals, requests a replay clip, watches the Meld
  output directory, hosts the loopback review UI, uploads approved video, checks
  anonymous Drive preview readiness, emits notifications, and performs cleanup.
- QuestLog stores sessions, lifecycle metadata, public permalinks, the active
  latest-five feed, delivery state, pins, and retention audits. Drive OAuth
  credentials and unapproved video never reach QuestLog.
- All service writes use a revocable API client owned by one QuestLog creator
  with only `highlight:write`. Browser pin actions use the existing verified
  session and CSRF protection.

## Server installation

From the deployed QuestLog checkout, run the additive schema command before
enabling the feature:

```bash
python manage.py ensure_highlight_hunter_schema
python manage.py manage_api_client create "Highlight Hunter - CREATOR" \
  --owner-user-id CREATOR_USER_ID --scopes highlight:write
```

The client token is printed once. Store it on the creator's streaming computer,
not in the repository or browser. It can be revoked with:

```bash
python manage.py manage_api_client revoke CLIENT_KEY
```

Deploy/reload the Django application only after the normal route-contract,
repository-contract, test, and staged-secret checks pass.

## Local setup

1. Copy `config.example.json` outside the repository and set `output_dir` to
   Meld's configured clipping output directory. Set `state_path` outside that
   directory. Create both directories first.
2. Set `creator_username` and, optionally, a pre-created Drive root folder ID.
3. Put secrets in process environment variables, not the JSON file:
   `HIGHLIGHT_HUNTER_QUESTLOG_TOKEN`, and either
   `HIGHLIGHT_HUNTER_DRIVE_ACCESS_TOKEN` or the three refresh-token variables
   `HIGHLIGHT_HUNTER_DRIVE_CLIENT_ID`,
   `HIGHLIGHT_HUNTER_DRIVE_CLIENT_SECRET`, and
   `HIGHLIGHT_HUNTER_DRIVE_REFRESH_TOKEN`.
4. Customize `source_scores`, `keyword_scores`, `score_threshold`, and
   `cooldown_seconds`. Phrase rules can add or subtract points. The review page
   always shows the explanation and no score can approve a clip.
5. Start one stream session, then run the daemon:

```bash
python -m services.highlight_hunter --config /secure/path/config.json start-session "Stream title"
python -m services.highlight_hunter --config /secure/path/config.json daemon
```

The daemon does not log the review credential. Retrieve the random loopback URL
explicitly and keep it private:

```bash
python -m services.highlight_hunter --config /secure/path/config.json review-url
```

Complete the session when the stream ends:

```bash
python -m services.highlight_hunter --config /secure/path/config.json end-session
```

The SQLite database uses WAL mode and contains resumable-upload offsets,
decisions, retries, delivery state, and audit records. Back it up like other
creator-owned application state.

## Capture and signal adapters

`manual` capture records a request and waits for a matching completed video in
the watched directory. It is the safe test/fallback path.

For Meld automation, configure a Streamer.bot action that invokes its Meld
Studio **Record Clip** sub-action, set `capture_adapter` to `streamerbot`, and put
that action name in `streamerbot_action`. Highlight Hunter calls Streamer.bot's
loopback `POST /DoAction`; it does not invent or call a Meld HTTP endpoint.

Signals can be submitted by CLI or by a local integration. The authenticated
local endpoint is `POST http://127.0.0.1:8765/signal` with the review token in
`X-Highlight-Review-Token` and JSON such as:

```json
{
  "id": "source-event-id",
  "source": "streamerbot",
  "kind": "chat_burst",
  "occurred_at_ms": 1771977600000,
  "strength": 0.9,
  "title": "Chat went wild",
  "text": "no way",
  "dedupe_key": "platform-event-id"
}
```

Supported rule kinds include `streamer_marker`, `boss_clear`, `achievement`,
`chat_burst`, `game_event`, `transcript`, and `spark`; unknown kinds use the
configured/default fallback. The endpoint is loopback-only and token-protected.

Meld Spark cannot inspect desktop scenes or local MP4s. Open the tokenized local
review or overlay URL once; the daemon exchanges it for an HttpOnly loopback
cookie and redirects to a clean URL. Load `/overlay` as a Spark code overlay to
display the latest published QuestLog permalink. `/overlay-event.json` provides
the same event as JSON for a custom overlay. A QR code is optional overlay presentation work; the
service intentionally does not send the public link to a third-party QR service.

For YouTube chat, configure a Streamer.bot action that receives `message` and
`questlogClipUrl`, then set `streamerbot_notify_action`. Streamer.bot owns the
platform authorization and actual chat action. A failure there does not retract
the published clip and is retried independently.

## Drive readiness and retention

Uploads are resumable and persist their session URL and byte offset. Publication
requires matching size, MD5, app provenance, public-reader permission, Drive
video metadata, and a successful anonymous preview request that did not redirect
to Google sign-in. Drive processing can therefore leave a clip in Processing
until `processing_timeout_seconds`, after which it becomes Unavailable. Public
Drive embeds can still be affected by quota,
organization sharing policy, browser privacy settings, or later permission
changes; this is not CDN-grade delivery.

QuestLog cannot delete files from a creator-owned Google Drive because Drive
credentials remain on the streaming computer. Account deletion first lists
files that may remain and asks the creator to run local cleanup or delete them
in Drive. The creator can explicitly continue anyway; QuestLog then clears all
stored Drive capabilities and deletes its Highlight Hunter rows. Unavailable,
processing, and stale-session clips also require this acknowledgment; every
remaining Drive file is disclosed, and acknowledgment always permits erasure.

The daemon automatically runs retention cleanup no more than once per hour.
It also reconciles moderator takedowns on every worker pass. After QuestLog
removes a clip from public pages, the creator-owned daemon verifies Drive
ownership and provenance, removes anonymous-reader permissions, and marks the
local upload as access-revoked.
Permissions are removed even for trashed files so restoration does not restore
anonymous access. A metadata 404 on a revoked file is reported to QuestLog as
missing; only after the server records that outcome does local cleanup stop
retrying it. A 404 means inaccessible to the service, not proof of deletion.
Each worker pass shares one paginated server snapshot across revocation,
retention and permanent deletion.
Expired, unpinned clips are revalidated with QuestLog and Drive before being
moved to Drive trash. The manual command remains a dry-run inspection tool:

```bash
python -m services.highlight_hunter --config /secure/path/config.json cleanup
```

`cleanup --execute` runs the same cleanup immediately and rechecks retention age, server state, pin, active-session
protection, Drive ownership, provenance, creator/session folder, and obtains a
five-minute QuestLog cleanup lease before trashing. Permanent deletion is off by
default and requires both `permanent_delete_enabled: true` and the configured
trash grace period. The implementation never scans or deletes unrelated Drive
files. Do not enable execute mode until the dry-run audit is reviewed.

## Verification checklist

- Run `python -m unittest services.highlight_hunter.tests.test_local_service -v`.
- Run `python manage.py test app.highlight_hunter.tests.test_highlight_hunter`.
- Start a test session with the manual adapter and submit duplicate signals;
  confirm one candidate and cooldown behavior.
- Place a small test MP4 in the dedicated output directory; confirm it appears
  locally and that Drive is untouched before approval.
- With non-production Drive credentials, approve it and observe Uploading,
  Processing, then Available only after anonymous preview succeeds.
- Confirm the active creator page shows at most five playable clips newest-first,
  session completion clears the feed, and the permalink retains metadata.
- Confirm pinning prevents cleanup, dry-run changes nothing, and notifications
  are sent only after Available.
- Test the creator cards and creator/clip pages with mouse, keyboard, mobile
  viewport, hidden/blocked users, and expired/unavailable states.

## External blockers before claiming a live connection

Repository tests do not prove a particular creator's Meld installation,
Streamer.bot actions, Google OAuth consent/sharing policy, real Drive processing,
YouTube channel authorization, or Spark scene configuration. Those require the
creator's local software and credentials and must be checked with a disposable
test clip. Remote review is deliberately not implemented because unapproved
video is local; it would require a separately secured creator-to-device tunnel.
