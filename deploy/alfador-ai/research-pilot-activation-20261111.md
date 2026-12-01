# Server A research pilot — Core r59 / Desktop candidate04

Recipients: Server A operator, Server B/Core, Windows Desktop.
This is the checked activation candidate, not a claim of enabled production.
Do not install the Windows application on Server A. FFXIV remains disabled.

## Current verified state

Core's installed release is `20261111-r59-ffxiv-research-candidate01`.
Desktop candidate04 is version 1.0.32 with SHA-256
`431aeb7028bc9261cd8e4a24e6e98b39d3a033b3f1c111305b99217f52ce521d`.
The four Core receipts were fetched directly through pinned SSH, not relayed by
the owner. They are in Server A's shared outbox and checked again by activation.

The broker schema and four capacity rows are installed. Real InnoDB fixture
creation/replay/concurrent calls/end/revoke/revision tests passed; their unique
fixture tables were removed. Local HTTP cancellation while both computation
workers are busy and isolated nginx/mTLS tests passed. These are not claims of
authenticated real-owner acceptance on the installed service.

Native pins cover ER 1.17.3 / ERR 2.3.8.1 application source and native data.
Both public native-worker searches returned using those pins. The operator
process encountered shared cache ACL warnings; this is not www-data service
identity acceptance and no permissions were changed to suppress the warnings.
Do not treat these timings as production latency guarantees.

The hourly AI prune timer already exists. Research cleanup is bounded to 200
rows per batch, scrubs expired responses/resources, retains audit/replay
metadata for 180 days and never releases an unconfirmed computation lease.
The activation helper verifies the loaded prune unit and active timer again.

## Server A operator: one reviewed activation sequence

Use the exact evidence checksum published beside this packet. In Server A's
terminal, restart only these reviewed source consumers, then run:

```bash
sudo systemctl restart casualheroes questlog-ai-research questlog-ai-research-control questlog-ai-introspection questlog-ai-activity
sudo /srv/ch-webserver/chwebsiteprj/bin/python /srv/ch-webserver/scripts/security/activate_alfador_ai_research.py --expected-evidence-sha256 EVIDENCE_SHA256_FROM_RECEIPT
```

Do not substitute the system Python: the helper requires the application venv.
No nginx change is needed for this source-only update; the dedicated research
and control transport has already been installed. The helper checks the
installed root-owned files against source and the effective nginx configuration.
It tests live query/referrer/error-log sanitization and rejects draining workers.
It also requires all five source consumers to have restarted after the reviewed
candidate, verifies exact Core/Desktop receipts and ER/ERR pins, then saves a
root-owned backup before registering only owner 1.

This operator step requires root to inspect effective nginx/systemd, protected
logs and the service sockets. The agent session has no passwordless sudo and
cannot perform this step or a production restart on the owner's behalf.
No extra product approval or new scope decision is being requested.

Successful registration changes no existing grants or credentials. A fresh
explicit v3 browser consent is still required to obtain `ai:research`.
Declining research keeps conversation-only v3 usable. Research consent alone
cannot enumerate or read private builds/Journeys: browser review must select
the exact resources for a short-lived session. No game data writes are added.

The helper rechecks live discovery and automatically disables research if its
post-registration checks fail. On success it preserves a root readiness receipt
and publishes a named non-secret copy to Server A's shared outbox using the
publisher as `fulldata`, not root. Publication failure is reported separately
and never misrepresented as a rollback of an already committed registration.

## Core: required next probe, owned by Server B

After Server A publishes `status: server_a_pilot_registered`, run the installed
probe as Core's service identity (not `ryven`, whose key access differs):

```bash
sudo -u alfador /usr/bin/env PYTHONDONTWRITEBYTECODE=1 /srv/alfador-core/venv/bin/python /srv/alfador-core/current/tools/preflight_ai_research.py
```

Save the safe JSON in `/home/ryven/ServerHandoffs`. Required result is
`status: passed`, `server_a_metadata_enabled: true`, `dummy_grant_rejected: true`.
The probe issues no token, changes no flags and is not real-user acceptance.
Core separately enables its reviewed research flag after that result. Keep
`ALFADOR_AI_FFXIV_OBSERVATIONS_ENABLED=false`; this handoff changes no Core flag.
Public-route 403 is not proof that the authenticated broker is disabled.

## Desktop: after Core passes

Use candidate04 / 1.0.32. Fresh AI consent can request optional, unchecked
research. Exercise public ER/ERR research, exact-resource private review,
calculation, end/cancel/revoke and declined-research conversation. Preserve
Tracker authentication, enrollments, save/character locks and observation
preferences. Do not borrow Tracker, Corvus or legacy credentials.

## Rollback

```bash
sudo /srv/ch-webserver/chwebsiteprj/bin/python /srv/ch-webserver/manage.py manage_alfador_ai_research disable
```

This disables only research policy and ends pending/active research sessions;
it does not delete builds, Journeys, grants, credentials or historical evidence.
It does not change Core/FFXIV flags or restart anything. Old sessions cannot
revive on a later re-enable. Conversation-only v3 and existing v1/v2 grants are
unchanged. A v3 grant carrying research loses research authorization while the
policy is disabled. Existing transport rollback is separately documented in the
original installer receipt; do not uninstall working AI/Tracker services.

If source/data changes after the checked fingerprint or a receipt differs,
activation fails closed. Revalidate that exact candidate and regenerate its
evidence/pins; do not bypass the verification by editing database flags.
