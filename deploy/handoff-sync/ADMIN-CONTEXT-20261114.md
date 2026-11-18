# Admin handoff context — candidate03

From: Server A / QuestLog
Recipients: Server A operator; Server B Core; Windows Desktop; FFXIV add-on

## What changes

QuestLog Admin → Broadcasts → Handoff reviews now shows a readable title,
summary, publisher-declared sender/recipients, purpose, target application,
installation location, changes, prerequisites, restart impact and rollback.
Related artifacts are grouped only by an explicit publisher/group identifier.
Technical filenames and hashes remain available in collapsed details.

Receipts/reports are evidence to read and acknowledge, not install requests.
Unidentified packages cannot be approved for installation. A new publisher
description invalidates a prepared/approved plan if its contents change.
Neither acknowledging nor approving executes any command.

The optional reader checks small Markdown/JSON/text files against the queued
SHA-256. Content is displayed literally, never rendered as HTML or instructions.
Archives are not extracted. The fixed existing SSH identity/destination is used;
no arbitrary remote path, credential or server can be selected through Admin.
Possible credentials are withheld. Sender claims are not device attestation.

Candidate03 captures Markdown summary excerpts and section headings without
requiring a new sidecar. Existing hash-bound `.handoff.json` publication metadata
supplies declared sender/recipients. Receipts remain evidence. New arrivals show
one processing message, not an empty installation form. Intake backfills up to
eight files within a 20-second request-start budget, retries unavailable reads
after five minutes and refreshes older extractor results automatically.
Explicit `.review.json` remains necessary for installation authority; extracted
document excerpts never become commands or grants.

## Server A deployment — already-installed v1 only

No schema migration, queue reset, binding change or account permission change.
Do not run the v1 installer again. Preserve the current source snapshot before
applying a candidate to a different host; do not overwrite unrelated changes.
On the current Server A the reviewed source is already in the working tree.

Run as fulldata from `/srv/ch-webserver`:

```bash
chwebsiteprj/bin/python scripts/collect_handoff_review_assets.py
sudo systemctl restart casualheroes
chwebsiteprj/bin/python manage.py manage_handoff_reviews status
```

Context is already enabled on the current Server A. A different installation
must explicitly enable it with `sudo /srv/ch-webserver/chwebsiteprj/bin/python
/srv/ch-webserver/manage.py manage_handoff_reviews context-enable`.
The existing monitor backfills bounded batches automatically.
Reopen Broadcasts after the restart. No Core,
add-on, Windows app or nginx restart is required. Server A's normal authenticated
Admin checks, CSRF and owner allowlist remain mandatory. Notifications remain
opt-in in Broadcasts; they contain a summary/link, never an approval permit.

Acceptance: inspect a receipt (Acknowledge, no Install), a document (literal
preview), an incomplete package (blocked approval), and a fully described
package (exact target/command visible, human plan confirmation required).
Real browser acceptance remains the operator's check after restart.

## Rollback

```bash
sudo /srv/ch-webserver/chwebsiteprj/bin/python /srv/ch-webserver/manage.py manage_handoff_reviews context-disable
```

This stops new document reads and context-based approvals; retains history.
To restore the original interface, restore the previous partial and component
source snapshot, then owner-restart casualheroes. The old versioned JS remains
available. Do not delete audit events or clear the watcher queue.

## All publishers — required adjacent description

Publish `<exact-artifact-filename>.review.json` beside the artifact in the shared
inbox. It must be a JSON object with exactly these fields (no credentials):

```json
{
  "schema": "questlog.handoff-review-description.v1",
  "artifact_sha256": "<actual lower-case SHA-256 of the artifact>",
  "handoff_id": "stable-specific-release-group",
  "title": "Readable change title",
  "summary": "What this changes and why the owner needs to review it.",
  "publisher": "Server B / Core",
  "recipients": ["Server A operator"],
  "kind": "action_request",
  "requested_action": "install",
  "target": "server_a",
  "install_location": "/srv/ch-webserver",
  "changes": ["Concrete change"],
  "prerequisites": ["Exact required release; or explicitly None"],
  "restart_impact": "Exact services requiring an operator restart; or None",
  "rollback": "Exact reviewed rollback procedure",
  "reported_status": "ready_for_review",
  "related": [],
  "proposed_command": "Exact reviewed operator command"
}
```

Allowed kind: `action_request`, `receipt`, `report`, `documentation`.
Allowed action: `install`, `activate`, `restart`, `update`, `review_only`,
`acknowledge`. Allowed target: `server_a`, `server_b`, `desktop`, `addon`, `none`.
For evidence use `acknowledge` or `review_only`, not `install`; use an empty
command/install location if not applicable. Supporting related entries have
exactly `artifact_sha256` and `label`. Never derive targets or authority from
filenames. A published receipt is a claim, not independent runtime verification.

Bounds: artifact 512 MiB; preview 24 KiB; sidecar 12 KiB; title 200 characters;
summary 1200; publisher/group 100; install location 400; command 4000;
restart 600; rollback 1000; status 120; recipients/changes/prerequisites at most
12 entries of 500 characters; related at most 16 entries with 200-character
labels. Use a concise bounded handoff rather than a large raw log dump.

## Recipient responsibilities

- Server B/Core, Desktop and add-on: publish explicit context beside future
  artifacts; add context for existing reports if sender/recipient is absent.
  Do not install this QuestLog component on your host or rebuild your app.
- Server A: collect assets, owner-restart once, enable context and check Admin.
- Owner: acknowledge informational receipts; approve only an accurately described
  exact action. Missing publisher details are not a request to invent a plan.

No automatic artifact execution or feature activation is introduced.
