# Simple Tracker unlink — Server A

Source implemented; additive audit table installed with a verified backup. No
player binding has been unlinked by installation. No grants, AI permissions,
legacy listener keys, builds or Journey history are changed by installation.

## User flow

**Unlink Tracker → confirm Unlink Tracker → normal Link Journey.**

The site Journey page has a visible owner-only Unlink Tracker button. It opens
`/alfador-tracker/unlink/{source_id}/`; GET never mutates. The owner-signed-in,
CSRF-protected confirmation disconnects that exact revision. It does not end or
delete the Journey, erase save files/local evidence, reset counters, or revoke
unrelated connections. An inactive original grant does not block owner unlink.

## Desktop implementation

Discovery: `GET /api/v1/alfador-tracker/unlink-manifest/`.

With the existing independent `tracker:journeys:read` grant:

`GET /api/v1/alfador-tracker/me/journeys/{exact_owned_id}/tracker-link/`

Use normal Tracker headers and Bearer authentication. The response includes:

- `schema: questlog.tracker-link.v1`, exact `journey_id`, boolean `linked`.
- `unlink_url`: owner-only relative URL. Open it using QuestLog's fixed origin;
  never append tokens or copy credentials into the browser.
- `binding_id`, `binding_revision` (nullable when never enrolled).
- `unlink_receipt` (null unless the current link is explicitly unlinked):
  `event_id`, `binding_id`, `previous_binding_revision`, `unlinked_revision`,
  `unlinked_at`, `proof: owner_browser_unlink`.
- `new_sign_in_required_to_unlink: false`, `journey_history_preserved: true`.

Add a visible **Unlink Tracker** action beside normal Journey controls, not
inside Advanced link tools. It opens this same one-confirmation browser action;
no new token scope or replacement sign-in is required to unlink. A read token
does not become a binding-write permission. On return/refresh, reread the exact
link state with generation/stale-response protection. Stop server tracking when
unlinked; local read-only tracking remains independent.

Match the server's unlink receipt to the old encrypted binding receipt. Archive
that association and preserve the old save/character/slot locks and audit proof;
do not blindly delete local state. A missing binding alone is not unlink proof.
Enable the ordinary Link Journey workflow for the chosen character. Fresh
enrollment still needs its normal permission and exact browser approval. If the
grant lacks enrollment permission, use the normal consent action—never ordinary
recovery to change a character or silently elevate the existing grant.

New enrollment receives a fresh binding ID/revision. The old approval and
recovery/correction requests cannot resurrect the disconnected link. Server
timing state remains disarmed and saved counters/totals stay intact. Historical
events/old receipts remain preserved; no replacement Journey is created.

## Enforcement and deployment

Ownership is enforced in every backing query; missing/foreign Journeys return
404. Confirmation is revision-bound and idempotent. Concurrent unlink attempts
have one winner and one conflict. An audit tombstone preserves the full original
binding and cached state. Exact fresh relinking is one atomic transaction.

Python/template changes only; no collectstatic or nginx change is required.
Owner runs `sudo systemctl restart casualheroes` to load routes/templates after
verification. Desktop still needs its own visible-button/receipt handling update;
Server A cannot change the Windows application automatically.
